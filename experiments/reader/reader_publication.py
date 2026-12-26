"""R06 隔離副本的單章試閱，以及與整書共用的對照、章節排版和回讀。"""
from dataclasses import asdict
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

from lxml import etree as ET

import epub
import reader_impact
from reader_history import HistoryConflict, _json, _snapshot
from reader_output import _archive, _paragraphs, _visible
from reader_publication_resources import Resources
from series_source import MAX_SOURCE
import standard_epub as standard
from standard_epub import HTML


def _source_bytes(path):
    # 先限制讀入量，副本被替換後也沿用原書的大小限制。
    with path.open('rb') as stream:
        size = os.fstat(stream.fileno()).st_size
        if size > MAX_SOURCE:
            raise HistoryConflict('試閱原書超出大小限制，請重新核對來源。')
        data = stream.read(size+1)
    if len(data) != size:
        raise HistoryConflict('讀取期間原書資源已變更，請重新核對。')
    return data


def freeze_source(source, book, work):
    """建立副本期間呼叫一次。之後不再向舊庫讀取。"""
    if not book or Path(book).name != book or ':' in book:
        raise ValueError('書籍識別無效')
    path = Path(source) / (book + '.epub')
    if not path.is_file():
        return None
    data = _source_bytes(path)
    with (Path(work) / 'publication.epub').open('xb') as stream:
        stream.write(data)
    return epub.digest(data)


def _resources(resources):
    if resources is None:
        return None, None
    path, expected = resources
    if not path.is_file() or epub.digest(data := _source_bytes(path)) != expected:
        raise HistoryConflict('試讀副本的原書資源已變更，請重新核對。')
    return data, expected


def _alignment(doc):
    """同一原段橫跨多個譯段時合併整個對照組。空段及刪除不借用鄰段對應。"""
    index = {o.source.block: i for i, o in enumerate(doc.originals)}
    if len(index) != len(doc.originals):
        raise ValueError('原段識別碼重複，無法建立對照')
    rows = [set()]
    for piece in doc.pieces:
        if piece.kind == 'paragraph':
            rows.append(set())
        elif piece.kind in ('text', 'object'):
            for ref in piece.sources:
                i = index.get(ref.block)
                if (i is None or ref.version != doc.originals[i].source.version
                        or not 0 <= ref.start <= ref.end <= len(doc.originals[i].text)):
                    raise ValueError('原譯對照的來源或範圍已變更')
                rows[-1].add(i)
    # 依原段順序合併重疊或交錯的區間。切點不能落在同一原段內。
    spans = []
    for j, refs in enumerate(rows):
        if not refs:
            continue
        a, b, c = min(refs), max(refs)+1, j
        while spans and spans[-1][1] > a:
            left, right, c, _ = spans.pop()
            a, b = min(left, a), max(right, b)
        spans.append((a, b, c, j+1))
    groups = []
    x = y = 0
    for a, b, c, d in spans + [(len(index), len(index), len(rows), len(rows))]:
        if x < a:
            groups.append((range(x, a), range(0)))
        if y < c:
            groups.append((range(0), range(y, c)))
        if a < b:
            groups.append((range(a, b), range(c, d)))
        x, y = b, d
    return rows, groups


def _chapter(doc, label, bilingual, source):
    rows, groups = _alignment(doc)
    resources = Resources(doc, rows, source)
    return _render_chapter(doc, label, bilingual, groups, resources)


def _render_chapter(doc, label, bilingual, groups, resources):
    """整書要先完成全書定位，才可依同一份工作稿建立兩側的連結。"""
    targets = ET.Element(HTML+'div')
    _paragraphs(doc, targets, resources.inline(doc))
    targets = list(targets)
    for i, node in enumerate(targets):
        node.set('id', f't-{i}')
        node.set('class', 'translation')
        node.attrib.update(resources.notes.get(node.get('id'), {}))
    originals = resources.originals(doc) if bilingual else []
    root, body = standard.xhtml(label, 'zh-Hant')
    for i, (left, right) in enumerate(groups):
        if not bilingual and not right:
            continue
        pair = ET.SubElement(body, HTML+'div', id=f'group-{i}')
        if bilingual:
            pair.extend(originals[j] for j in left)
        pair.extend(targets[j] for j in right)
    resources.wrap_notes(body, originals, targets)
    data = standard.xml_bytes(root)
    saved = epub.xml(data).find(HTML+'body')
    if (tuple(map(_visible, saved.findall('.//{*}p[@class="translation"]'))) != doc.paragraphs
            or list(map(_visible, saved.findall('.//{*}p[@class="source"]'))) != list(map(_visible, originals))):
        raise ValueError('輸出與原譯文文字或分段不一致')
    return data, resources, dict(output=resources.output, sha256=standard.body_hash(body),
                                 text_sha256=standard.exact_text_hash(body))


def _check(h, book, chapter, expected):
    h._live(book, chapter, expected)
    if h.recover(book, chapter):
        raise HistoryConflict('還有尚未確認的暫存，請先處理。')


def _render(h, book, chapter, expected, title, bilingual, resources):
    if type(bilingual) is not bool or type(expected) is not int:
        raise ValueError('請指定試閱版次及單雙語模式')
    with h._transaction():
        _check(h, book, chapter, expected)
        doc = h._load(book, chapter, expected)
        plan = reader_impact.plan(doc, h._impact(doc))
    warnings = ['僅供單章試閱，尚未通過正式出版檢查。']
    missing = sum(g['status'] == 'missing' for g in plan['gaps'])
    if missing:
        warnings.append(f'有 {missing} 處刪除可能缺譯，請核對原文。')
    if plan['groups']:
        warnings.append(f'有 {len(plan["groups"])} 處跨段改寫需整組核對。')
    if any(c['status'] != 'reuse' for c in plan['checks']):
        warnings.append('部分舊判定已失效，仍待核對。')
    source, digest = _resources(resources)
    mode = '雙語' if bilingual else '單語'
    label = f'{title}（{mode}單章試閱・第 {expected} 版）'
    chapter_data, assets, audit = _chapter(doc, label, bilingual, source)
    basis = [book, chapter, expected, doc.text_version, doc.layout_version, label, digest,
             [asdict(o) for o in doc.originals], _snapshot(doc), plan, epub.digest(chapter_data)]
    token = epub.digest(_json(basis).encode())
    data = _archive(label, chapter_data, audit, assets.assets, assets.placements, token)
    return dict(token=token, version=expected, bilingual=bilingual, originals=len(doc.originals),
                paragraphs=len(doc.paragraphs), warnings=warnings), data


def preview(h, book, chapter, expected, title, bilingual=False, resources=None):
    summary, _ = _render(h, book, chapter, expected, title, bilingual, resources)
    return summary


def export(h, book, chapter, expected, title, folder, token, bilingual=False, resources=None):
    """重建及複驗後才公開新檔。最後核對至發布期間阻擋其他連線提交或暫存。"""
    summary, data = _render(h, book, chapter, expected, title, bilingual, resources)
    if token != summary['token']:
        raise HistoryConflict('試閱內容或單雙語選項已變更，請重新預覽。')
    folder = Path(folder)
    folder.mkdir(exist_ok=True)
    mode = '雙語' if bilingual else '單語'
    # Never let a title become a path. Internal chapter indexes do not name files.
    unsafe = '<>:"/\\|?*'
    label = ''.join(c if c.isprintable() and c not in unsafe else ' ' for c in title)
    label = label.strip(' .')[-56:] or '未題名'
    path = folder / f'試閱-{label}-第{expected}版-{mode}-{uuid4().hex[:10]}.epub'
    stream = NamedTemporaryFile(dir=folder, suffix='.tmp', delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        with h._transaction(True):
            _check(h, book, chapter, expected)
            _resources(resources)
            os.link(temp, path)  # 同名即失敗，不覆蓋既有成品。
        return str(path)
    finally:
        temp.unlink(missing_ok=True)
