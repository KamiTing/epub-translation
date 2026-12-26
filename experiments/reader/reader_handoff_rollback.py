"""只把能逐段核對的純文字修改投影到新建的舊版副本。完整歷史仍以新版備份為準。"""
from collections import Counter
from contextlib import closing
from itertools import groupby
import json

from reader_handoff_files import DB, FROZEN, STAGE, copy_checked, legacy


def _refuse(reason):
    raise ValueError(f'{reason}。已保存完整新版備份，未釋出舊版書庫。')


def _runs(doc):
    """保留段界、物件與來源範圍，僅消除同一來源內因連續編輯產生的片段界線。"""
    for key, pieces in groupby(doc.pieces, key=lambda p: (p.kind, p.sources)):
        yield key, ''.join(piece.text for piece in pieces)


def _edits(original, current, changes):
    old = list(_runs(original))
    new = list(_runs(current))
    if [k for k, _ in old] != [k for k, _ in new]:
        _refuse('段界、物件或原譯對應已變動，舊版無法安全還原')
    blocks = {o.source: o for o in original.originals}
    counts = Counter(o.unit for o in original.originals)
    for ((kind, sources), before), (_, after) in zip(old, new, strict=True):
        if before == after:
            continue
        item = blocks.get(sources[0]) if len(sources) == 1 else None
        if (kind != 'text' or not item or item.protection or not item.revision
                or item.status != 'selected' or item.raw_target != before
                or counts[item.unit] != 1 or item.unit in changes
                or json.loads(item.mapping) or not after.strip()):
            _refuse('修改無法逐字解回單一未受保護的原區塊')
        changes[item.unit] = (item, after)


def _compatible_state(session):
    db = session.h._db
    tables = {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for table, reason in (('reader_approvals', '已有新版定案'), ('reader_editions', '已有新版正式成品'),
                          ('drafts', '仍有暫存輸入'), ('offers', '已有候選紀錄'),
                          ('authorities', '已有授權或詞條紀錄')):
        if table in tables and db.execute(f'SELECT 1 FROM {table} LIMIT 1').fetchone():
            _refuse(reason)
    for request, in db.execute('SELECT request FROM events WHERE version>0'):
        edit = json.loads(request)
        if edit.get('actor', 'manual') != 'manual' or edit.get('kind') not in ('edit', 'restore', 'undo', 'redo'):
            _refuse('舊版無法表示新版決定或套用紀錄')


def compatible_copy(session, target):
    from reader_document import load_chapter
    from store import Store

    _compatible_state(session)
    target.mkdir()
    for name, expected in session.owner.frozen.items():
        if name != STAGE:
            copy_checked(session.path / name, target / (DB if name == FROZEN else name), expected)
    book = session.book
    _, files = legacy(target, book)
    changes = {}
    for index in session.toc:
        source = load_chapter(target, book, index)
        if source != session.h.read(book, index, 0):
            _refuse('原庫與工作稿的來源、判定或選稿版本不一致')
        _edits(source, session.h.read(book, index), changes)
    if not changes:
        return 0
    # 無法對照到舊版座標時，不交出一份仍指向舊選稿的續讀狀態。
    if any(path in files for path in (f'desktop-reading/work-{book}.json', f'desktop-positions/{book}.json')):
        _refuse('原庫含舊版閱讀位置或書籤，無法保證回退後的位置')
    store = Store(target)
    with closing(store.db) as db:
        for unit, (item, text) in changes.items():
            row = store.unit(unit)
            if (row['selected'] != item.revision or row['version'] != item.version
                    or db.execute('SELECT 1 FROM workspace_drafts WHERE unit=?', (unit,)).fetchone()
                    or db.execute('SELECT 1 FROM draft_copies WHERE unit=?', (unit,)).fetchone()):
                _refuse('舊選稿已有異動或仍有工作區草稿')
            revision = store.edit(unit, text, item.version)
            row = store.unit(unit)
            if row['selected'] != revision or row['version'] != item.version + 1 or not row['locked']:
                _refuse('未能核對舊版人工選稿及鎖定狀態')
    _, updated = legacy(target, book)
    if {k: v for k, v in updated.items() if k != DB} != {k: v for k, v in files.items() if k != DB}:
        _refuse('原始素材、設定或舊成品不符')
    for index in session.toc:
        result = load_chapter(target, book, index)
        current = session.h.read(book, index)
        if (list(_runs(result)) != list(_runs(current)) or not set(current.history) <= set(result.history)
                or any(a.unit not in changes and a != b
                       for a, b in zip(current.originals, result.originals, strict=True))):
            _refuse('舊版讀回的現稿、歷史或原文對應不一致')
    return len(changes)
