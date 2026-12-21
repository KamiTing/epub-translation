"""R02 只讀取已關閉、含來源檔的隔離副本。沒有初始化、遷移或寫回入口。"""
from collections import defaultdict
from contextlib import closing
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
from threading import RLock

import context_positions
import epub
import hierarchy
import manuscript
import manual_review
import paragraph_drafts
import paragraph_joins
import reader
from reader_document import (LINE, OBJECT, Original, Protected, ReaderDocument, Revision,
                             SourceRange, fragments, normalize)
from store import Store


class _Snapshot:
    # 僅沿用定位、定案查核需要的查詢，不呼叫 Store.__init__。
    rows = Store.rows
    terms = Store.terms

    def __init__(self, db, path):
        self.db = db
        self.path = path
        self.lock = RLock()


def _closed(path):
    for ext in ('-wal', '-journal'):
        sidecar = path.with_name(path.name + ext)
        if sidecar.exists() and sidecar.stat().st_size:
            raise ValueError('隔離副本仍有交易日誌，請先關閉來源程式並取得完整副本')


def read_snapshot(db_path, book_id, chapter):
    path = Path(db_path).resolve(strict=True)
    if path.is_dir():
        path = (path / 'library.sqlite').resolve(strict=True)
    if not book_id or Path(book_id).name != book_id or ':' in book_id:
        raise ValueError('書籍識別無效')
    _closed(path)
    uri = path.as_uri() + '?mode=ro&immutable=1'
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA query_only=ON')
        store = _Snapshot(db, path.parent)
        info = manuscript.current(store, book_id)
        if info:
            if info[0]['source_format'] not in ('epub', 'txt'):
                raise ValueError('無法確認來源檔類型')
            original = manuscript.original_path(store, book_id, info[0])
            _closed(manuscript.filename(original))
            if manuscript.checksum(original) != info[0]['original_sha256']:
                raise ValueError('隔離副本的原稿與書庫版本不符')
        meta, units, blocks = context_positions.load(store, book_id, chapter)
        history = tuple(Revision(*r) for r in db.execute("""
            SELECT r.id,r.unit,r.text,r.author,r.created,r.request
              FROM revisions r JOIN units u ON u.id=r.unit
             WHERE u.book=? AND u.chapter=? ORDER BY u.ordinal,r.created,r.rowid
        """, (book_id, chapter)))
        return _document(store, book_id, meta, units, blocks, info, history)


def _render(part, raw):
    """重建底字，格式細節保留在原稿 mapping。注音讀音不占正文座標。"""
    root = epub.fragment_tree(part, raw, False)
    marks, chunks = [], []
    pos = 0

    def add(text):
        nonlocal pos
        if text:
            chunks.append(text)
            pos += len(text)

    def visit(node):
        add(normalize(node.text or '').replace('\n', LINE))
        for child in node:
            tag = epub.local(child)
            start = pos
            if tag == 'br':
                add(LINE)
            elif tag not in ('rt', 'rp'):
                if tag in ('img', 'image') or tag in reader.HIDDEN or not tag:
                    add(OBJECT)
                else:
                    visit(child)
                    if start == pos:
                        add(OBJECT)
                if tag == 'a':
                    kind = ('註腳' if 'noteref' in child.get('{http://www.idpf.org/2007/ops}type', '')
                            or child.get('role') == 'doc-noteref' else '連結')
                else:
                    kind = {'ruby': '注音', 'img': '插圖', 'image': '插圖'}.get(tag, '行內格式')
                marks.append(Protected(start, pos, kind, tag))
            add(normalize(child.tail or '').replace('\n', LINE))

    visit(root)
    return ''.join(chunks), marks


def _project(units):
    for unit in units:
        selected = context_positions.selected_parts(unit)
        if unit['selected'] and not all(selected):
            raise ValueError('選稿與原段結構無法核對，已停止載入')
        for part, draft in zip(unit.get('parts') or [unit], selected, strict=True):
            yield paragraph_drafts.block_id(part), (unit, part, draft)


def _document(store, book, meta, units, blocks, info, history):
    chapter = meta['id']
    lookup = dict(_project(units))
    if list(lookup) != [b.block for b in blocks]:
        raise ValueError('原稿順序或定位不一致')
    partial = {u['id']: paragraph_drafts.current(store, u) for u in units}
    held = {u['id'] for u in units if manual_review.decision(store, u)}
    anchors = [dict(lookup[b.block][1], id=b.block) for b in blocks]
    images = (manuscript.illustrations(info, meta, anchors) if info else
              reader.standalone_images((store.path / (book+'.epub')).read_bytes(), meta['path'], anchors))
    placements = defaultdict(list)
    for image in images:
        if image['anchor'] not in lookup or image['placement'] not in ('before', 'after'):
            raise ValueError('無法核對獨立插圖位置')
        placements[image['placement'], image['anchor']].append(image)
    joins = {(a, b) for _, a, b in paragraph_joins.pairs(store, book, {chapter})}
    pieces, originals, protected = [], [], []
    pos = 0

    def add(key, value, refs=(), offset=0):
        nonlocal pos
        pieces.extend(fragments(key, value, refs, offset))
        pos += len(value)

    def illustrate(side, key):
        for i, image in enumerate(placements.get((side, key), ())):
            protected.append(Protected(pos, pos+1, '插圖', json.dumps(image, ensure_ascii=False)))
            add(f'{side}:{key}:{i}', OBJECT)

    previous = None
    for block in blocks:
        key = block.block
        unit, part, draft = lookup[key]
        ref = SourceRange(key, 0, len(block.text), block.source_version)
        if draft:
            if not block.target:
                raise ValueError('選稿無法對應到正文')
            status, raw, revision = 'selected', draft[1], unit['selected']
        elif key in partial[unit['id']]:
            status = 'partial'
            raw, revision = partial[unit['id']][key]
        else:
            status, raw, revision = 'missing', None, None
        guarded = {'finalized': '定案稿', 'stale': '待核對定案稿', 'draft': '工作區草稿',
                   'locked': '鎖定稿'}.get(block.protection)
        if not guarded and unit['id'] in held:
            guarded = '人工保留稿'
        if status != 'selected':
            guarded = '局部稿' if raw else '缺稿'
        elif block.kind != 'paragraph' or not all(map(paragraph_joins.prose, (block.text, block.target))):
            guarded = '場景分隔或非正文'
        if previous:
            blocked = (block.hard_break or ('before', key) in placements
                       or ('after', previous.block) in placements)
            blanks = part.get('blank_lines_before', int(block.gap))
            edge = (previous.block, key)
            joined = (edge in joins and not blocked and not blanks and previous.target
                      and block.target and paragraph_joins.prose(previous.target)
                      and paragraph_joins.prose(block.target))
            if not joined:
                if blocked or guarded or originals[-1].protection:
                    # A plain seam next to a confirmed paragraph can be joined
                    # without unlocking the text. Hard breaks remain immutable.
                    guards = {guarded or '', originals[-1].protection}
                    soft = not blocked and not blanks and guards <= {'', '定案稿', '待核對定案稿'}
                    protected.append(Protected(pos, pos+1+blanks, '定案接縫' if soft else '排版分隔'))
                add('break:' + key, '\n' * (1+blanks), (originals[-1].source, ref))
        elif part.get('blank_lines_before'):
            add('break:' + key, '\n' * part['blank_lines_before'], (ref,))
        illustrate('before', key)
        pid = hierarchy.paragraph_id(book, block.section if info else 'chapter:'+str(chapter), key)
        origin = dict(block.origin, resource=part['resource'], xpath=part['xpath'],
                      origin_start=block.origin_start, section=block.section, position=block.key)
        originals.append(Original(ref, block.text, pid, unit['id'], status, revision, unit['version'],
                                  guarded or '', json.dumps(origin, ensure_ascii=False),
                                  json.dumps(part['mapping'], ensure_ascii=False),
                                  part['source_text'], raw))
        # TXT 的實體 CRLF／CR 在來源帳本中是單一 LF，已由相鄰原段的段界表示。
        # 只在顯示層移除這一個行尾，保留選稿、原文、位元位置和其他軟換行。
        visible = raw
        if raw and meta.get('source_format') == 'txt' and block.text.endswith('\n'):
            visible = normalize(raw).removesuffix('\n')
        text, marks = _render(manuscript.reading_unit(info, part), visible) if raw else (OBJECT, [])
        if guarded:
            protected.append(Protected(pos, pos+len(text), guarded, whole=True))
        for mark in marks:
            protected.append(replace(mark, start=pos+mark.start, end=pos+mark.end))
        identity = f'{block.key}:{revision}'
        # 只有已驗證的句對可細分，絕不以字數估算。
        if block.anchors and text == block.target:
            for (a, x), (b, y) in zip(block.anchors, block.anchors[1:]):
                add(identity, text[x:y], (replace(ref, start=a, end=b),), x)
        else:
            add(identity, text, (ref,))
        illustrate('after', key)
        previous = block
    return ReaderDocument(tuple(pieces), tuple(originals), tuple(protected), history, book, chapter)
