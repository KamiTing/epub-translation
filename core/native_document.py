"""Chapter editing on the live v9 Store.

The text of a document is always projected from selected revisions and saved
paragraph joins. Only immutable revision IDs, prior lock states, edge deltas
and history pointers go in command receipts. Undo uses the ordinary selection
path, including its checks on withdrawn grants and newer drafts.
"""
from collections import defaultdict
from dataclasses import dataclass
import json
import re

import context_positions
import desktop_snapshot
import document_edits
import epub
import hierarchy
import native_reader
import paragraph_drafts
import paragraph_joins
import progress_cache
from desktop_contract import digest, fields, _receipt, _record
from store import Conflict


@dataclass
class Frame:
    chapter: int
    version: str
    document: document_edits.Chapter
    units: dict
    cards: dict
    slots: dict
    joins: set
    illustrations: list
    joins_revision: str

    def result(self, command, status, undo, redo, origin=None):
        return dict(chapter=self.chapter, command=command, status=status, version=self.version, origin=origin,
                    can_undo=bool(undo), can_redo=bool(redo), illustrations=self.illustrations,
                    joins_revision=self.joins_revision, **self.document.surface())


_REASONS = {'working_copy':'工作區暫存', 'manual_keep':'人工保留稿', 'manual_skip':'人工保留稿',
            'finalized':'定案稿', 'stale_finalization':'待核對定案稿',
            'pipeline_active':'處理中的稿件', 'unresolved_request':'等待回覆的稿件',
            'locked_nonhuman':'鎖定稿', 'no_selection':'未選稿'}


def _protection(item, card, block, draft):
    if item['status'] != 'selected':
        return '局部稿' if item['status'] == 'partial' else '無法核對的選稿' if card['selected'] else '未選稿'
    if not draft or not block.target or block.alignment != 'block' or item['target'] != block.target:
        return '無法核對的選稿'
    if card.get('draft_items') or card['draft']:
        return '工作區暫存'
    if block.kind != 'paragraph' or not paragraph_joins.prose(block.text) or not paragraph_joins.prose(block.target):
        return '場景分隔或非正文'
    if not item['editable']:
        return _REASONS.get(card['actions']['edit']['reason'], '人工保留稿')
    return ''


def _slots(units):
    """Exact positions in each grouped revision, preserving original delimiters."""
    slots = {}
    for unit in units.values():
        parts = unit.get('parts') or [unit]
        drafts = context_positions.selected_parts(unit)
        if not all(drafts):
            drafts = [None]*len(parts)
        for part, draft in zip(parts,drafts,strict=True):
            key = paragraph_drafts.block_id(part)
            if key in slots:
                raise Conflict('原稿段落位置重複')
            slots[key] = part, draft
    return slots


def _rows(meta, blocks, cards, slots, page):
    rows = []
    placements = {(i['placement'],i['anchor']) for i in page['illustrations']}
    previous_ok = False
    for (pid,b),item in zip(blocks,page['items'],strict=True):
        if pid != item['id'] or b.unit != item['unit']:
            raise Conflict('閱讀段落與工作稿順序不符')
        part,draft = slots[b.block]
        guard = _protection(item,cards[b.unit],b,draft)
        text = item['target'] or item['source']
        wire = draft[1] if draft else None
        tail = ''
        # One physical TXT ending is represented by the native seam. Never
        # trim spaces, additional line breaks, or any bytes of the source.
        if meta.get('source_format') == 'txt' and b.text.endswith('\n') and text.endswith('\n'):
            text = text[:-1]
            if wire and wire.endswith('\n'):
                wire,tail = wire[:-1],'\n'
            elif not guard:
                guard = '無法核對的行尾'
        before = item['blank_lines_before'] + int(bool(rows))
        if item['join_previous']:
            before = 0
        row = document_edits.Paragraph(b.block, part, item, before, text, wire, tail, guard)
        try:
            row.marks()
        except ValueError:
            row.guard = '無法核對的行內格式'
        if row.guard:
            item['editable'] = False
            item['reason'] = item['reason'] or row.guard
        # Finalization protects text. An ordinary layout-only join preserves
        # the exact selected IDs, versions and human decisions on both sides.
        ok = (row.guard in ('', '定案稿', '待核對定案稿') and paragraph_joins.joinable(meta,part,b))
        if previous_ok and ok and not item['blank_lines_before']:
            prev = rows[-1]
            row.cross = not paragraph_joins.divided(prev.part,part,b,placements,prev.item['id'],pid)
        previous_ok = ok
        rows.append(row)
    return rows


def _load(store, bid, chapter):
    chapters,info,path = native_reader._book(store,bid)
    meta = next((m for m in chapters if m['id']==chapter), None)
    if not meta:
        raise ValueError('章節不屬於目前書籍')
    positions = hierarchy.blocks(store,bid,chapter)
    section,units,blocks = positions
    view = (desktop_snapshot.snapshot(store,bid,dict(chapter=chapter,include_text=True),positions=positions)
            if units else dict(paragraphs=[],units=[]))
    page = native_reader._work_page(store,bid,info,path,meta,dict(action='page'),view=view,whole=True)
    cards = {c['id']:c for c in view['units']}
    slots = _slots(units)
    rows = _rows(meta,blocks,cards,slots,page)
    document = document_edits.Chapter(rows)
    joins = {(a,b) for _,a,b in paragraph_joins.pairs(store,bid,{chapter})}
    # Include source positions, selections, draft generations and permissions.
    # An edit from any other path invalidates the old chapter history, even if
    # the user subsequently selected the same visible words again.
    basis = [(c['id'],c['source_sha256'],c['version'],c['selected'],c['selected_hash'],
              c['locked'],c['draft_version'],c.get('draft_items'),c['verification_basis'],
              c['finalization'],c['actions']['edit']) for c in cards.values()]
    version = digest(['native_document.v1',bid,chapter,section,basis,page['joins_revision'],
                      sorted(joins),page['illustrations'],document.text,
                      [(r.block,r.before,r.guard,bool(r.cross)) for r in rows],document.protected])
    return Frame(chapter,version,document,units,cards,slots,joins,page['illustrations'],page['joins_revision'])


def _history(store, bid, frame):
    row = store.db.execute("""SELECT result FROM desktop_commands_v1 WHERE book=?
        AND json_extract(result,'$.action')='document' AND json_extract(result,'$.chapter')=?
        ORDER BY rowid DESC LIMIT 1""", (bid,frame.chapter)).fetchone()
    if row:
        latest = json.loads(row[0])
        if latest['version'] == frame.version:
            return latest['undo'], latest['redo']
    return None,None


def _save_text(store, frame):
    grouped = defaultdict(list)
    for row in frame.document.rows:
        _, draft = frame.slots[row.block]
        if not draft:
            continue
        start, raw = draft
        replacement = row.wire + row.tail
        if replacement != raw:
            if row.guard or not paragraph_joins.prose(row.text):
                raise Conflict('請保留各原段的正文，無法存成空白或分隔線')
            grouped[row.item['unit']].append((start,raw,replacement))
    changes = {}
    for key,edits in grouped.items():
        unit, card = frame.units[key], frame.cards[key]
        text = unit['selected_text']
        for start,old,new in reversed(edits):
            if text[start:start+len(old)] != old:
                raise Conflict('原段與選稿不符，未更動選稿')
            text = text[:start] + new + text[start+len(old):]
        epub.validate_text(unit,text)
        rid = store.edit(key,text,card['version'],draft_version=card['draft_version'])
        changes[key] = [card['selected'],card['locked'],rid,True]
    return changes


def _prior(store, bid, chapter, command, op):
    prior = _receipt(store,bid,command) if command else None
    if (not prior or prior.get('action')!='document' or prior.get('chapter')!=chapter
            or prior.get('op')!=op or prior.get('state')!='saved'):
        raise Conflict('此章沒有可核對的編輯紀錄，請重新載入')
    return prior


def _restore(store, bid, frame, undo, redo, backwards):
    """Both stacks share immutable commit records. A branch only moves pointers."""
    pending = None if backwards else _prior(store,bid,frame.chapter,redo,'undo')
    origin = _prior(store,bid,frame.chapter,undo if backwards else pending['origin'],'commit')
    current,target = (2,0) if backwards else (0,2)
    for key, pair in origin['changes'].items():
        card = frame.cards.get(key)
        if (not card or not card['actions']['edit']['enabled'] or card.get('draft_items')
                or [card['selected'],card['locked']] != pair[current:current+2]):
            raise Conflict('原選稿已變更或受到保護，無法復原這次修改')
        store.select(key,pair[target],card['version'],pair[target+1])
    added = set(map(tuple,origin['added']))
    removed = set(map(tuple,origin['removed']))
    if backwards:
        added,removed = removed,added
    allowed = {(a.block,b.block) for a,b in zip(frame.document.rows,frame.document.rows[1:]) if b.cross}
    if not (added | removed) <= allowed or added & frame.joins or not removed <= frame.joins:
        raise Conflict('原稿段落或插圖位置已改變，無法復原這次排版')
    return origin,pending,added,removed


def _write(store, bid, body, frame, undo, redo, intent):
    command, op, chapter = body['command'], body['op'], frame.chapter
    receipt = dict(action='document',state='saved',chapter=chapter,op=op,undo=undo,redo=redo)
    if op == 'commit':
        for edit in body['edits']:
            frame.document.patch(edit)
        added,removed = frame.document.changed_edges(frame.joins)
        changes = _save_text(store,frame)
        if changes or added or removed:
            receipt.update(changes=changes,added=sorted(added),removed=sorted(removed),
                           parent=undo,undo=command,redo=None)
    else:
        origin,pending,added,removed = _restore(store,bid,frame,undo,redo,op=='undo')
        # Unit versions must advance on history travel. The original command
        # lets the window restore its own directional selection and viewport.
        receipt['origin'] = origin['command_id']
        if op == 'undo':
            receipt.update(undo=origin['parent'],redo=command,next_redo=redo)
        else:
            receipt.update(undo=origin['command_id'],redo=pending['next_redo'])
    paragraph_joins.save_edges(store,bid,chapter,command,added=added,removed=removed)
    # Re-project from the just-written authoritative rows before releasing the
    # transaction. Never acknowledge a partial edit or a shifted markup anchor.
    now = _load(store,bid,chapter)
    if op == 'commit' and (now.document.text != frame.document.text or
            [(r.block,r.text,r.before) for r in now.document.rows] !=
            [(r.block,r.text,r.before) for r in frame.document.rows]):
        raise Conflict('存入後的正文與選取位置不一致，已保留原稿')
    if now.joins != (frame.joins-removed) | added:
        raise Conflict('存入後的段落排版不符，已保留原稿')
    receipt['version'] = now.version
    store.event('desktop.document',dict(book=bid,chapter=chapter,command_id=command,op=op))
    _record(store,bid,command,intent,receipt)
    return now.result(command,'saved',receipt['undo'],receipt['redo'],receipt.get('origin'))


def handle(store, bid, body):
    if not isinstance(bid,str) or not isinstance(body,dict) or body.get('action')!='document':
        raise ValueError('閱讀文件請求無效')
    op = body.get('op')
    if op not in ('open','receipt','commit','undo','redo'):
        raise ValueError('不支援此正文編輯操作')
    write = op in ('commit','undo','redo')
    required = ['action','op','chapter']
    if op != 'open':
        required.append('command')
    if write:
        required.append('expected')
    if op == 'commit':
        required.append('edits')
    fields(body,required)
    chapter,command = body['chapter'],body.get('command')
    if type(chapter) is not int or not 0 <= chapter < 2**63:
        raise ValueError('章節位置無效')
    if op != 'open' and (not isinstance(command,str) or not re.fullmatch('[0-9a-f]{32}',command)):
        raise ValueError('正文編輯識別碼無效')
    if write and (not isinstance(body['expected'],str) or not body['expected']):
        raise ValueError('缺少正文編輯的基準版本')
    if op == 'commit':
        document_edits.check_edits(body['edits'])
    intent = digest(['document',bid,body]) if write else None
    with store.atomic_write() if write else progress_cache.snapshot(store):
        saved = _receipt(store,bid,command,intent) if command else None
        if saved and (saved.get('action')!='document' or saved.get('chapter')!=chapter):
            raise Conflict('操作回執不屬於這一章')
        frame = _load(store,bid,chapter)
        undo,redo = _history(store,bid,frame)
        if saved:
            status = 'saved' if saved['version']==frame.version else 'superseded'
            return frame.result(command,status,undo,redo,saved.get('origin'))
        if not write:
            return frame.result(command,'missing' if command else 'open',undo,redo)
        if body['expected'] != frame.version:
            raise Conflict('本章選稿、排版或保護狀態已變更，請保留輸入並重新核對')
        return _write(store,bid,body,frame,undo,redo,intent)
