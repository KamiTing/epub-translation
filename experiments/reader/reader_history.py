"""隔離工作稿。版本 0 是匯入的 R02 文件，每筆提交是一次復原單位。

events 保存不可變操作、回執與復原分支。content 指向一筆 edit 或版 0，
base 指向該次編輯使用的內容。復原、重做、還原只換指標，絕不反向重譯。
草稿與提交各自交易，啟動時不代送。每個 IPC 工作階段使用自己的連線。
"""
from contextlib import contextmanager
from dataclasses import asdict, replace
import json
import math
from pathlib import Path
import sqlite3
import time
import zlib

import reader_impact
from reader_revisions import edit_document
from reader_document import (Anchor, Fragment, Original, Protected, ReaderDocument,
                             Revision, SourceRange)

_APP = b'R03H'
_INTERVAL = 32
_SCHEMA = """
CREATE TABLE sources(book TEXT, chapter INTEGER, originals TEXT, PRIMARY KEY(book,chapter));
CREATE TABLE unit_chapters(book TEXT, unit TEXT, chapter INTEGER, PRIMARY KEY(book,unit,chapter));
CREATE TABLE live(
    book TEXT, chapter INTEGER, version INTEGER, position TEXT, marks TEXT,
    PRIMARY KEY(book,chapter));
CREATE TABLE events(
    book TEXT, chapter INTEGER, version INTEGER, command TEXT UNIQUE,
    request TEXT, receipt TEXT, previous TEXT,
    undo INTEGER, redo INTEGER, content INTEGER, base INTEGER, depth INTEGER, snapshot TEXT,
    PRIMARY KEY(book,chapter,version));
CREATE TABLE drafts(command TEXT PRIMARY KEY, book TEXT, chapter INTEGER, request TEXT);
CREATE INDEX staged_chapter ON drafts(book,chapter);
CREATE TABLE impacts(book TEXT, chapter INTEGER, version INTEGER, state BLOB NOT NULL,
                     PRIMARY KEY(book,chapter,version));
CREATE TABLE offers(id TEXT PRIMARY KEY, book TEXT, chapter INTEGER, actor TEXT,
                    request TEXT NOT NULL, response TEXT, created REAL, applied TEXT UNIQUE,
                    dismissed INTEGER NOT NULL DEFAULT 0);
CREATE INDEX offer_chapter ON offers(book,chapter);
CREATE TABLE authorities(book TEXT, scope TEXT, value TEXT NOT NULL, PRIMARY KEY(book,scope));
"""


class HistoryConflict(ValueError):
    """版本、選文或同一編號的內容不符，現稿未變。"""


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False,
                      sort_keys=True)


def _snapshot(doc):
    return _json(dict(pieces=[asdict(p) for p in doc.pieces],
                      protected=[asdict(mark) for mark in doc.protected]))


def _unpack(data, source, book, chapter):
    data = json.loads(data)
    source = json.loads(source)
    pieces = tuple(Fragment(**dict(p, sources=tuple(SourceRange(**s) for s in p['sources'])))
                   for p in data['pieces'])
    originals = tuple(Original(**dict(o, source=SourceRange(**o['source'])))
                      for o in source['originals'])
    return ReaderDocument(pieces, originals, tuple(Protected(**p) for p in data['protected']),
                          tuple(Revision(**r) for r in source['history']), book, chapter)


def _validate_key(book, chapter):
    if not isinstance(book, str) or type(chapter) is not int:
        raise ValueError('書籍與章節識別無效')


def _version(value):
    if type(value) is not int or value < 0:
        raise ValueError('版本必須是非負整數')
    return value


def _request(book, chapter, command, expected, edits, kind, target, before, after, *, resolution=None):
    _validate_key(book, chapter)
    _version(expected)
    if not isinstance(command, str) or not command.strip() or len(command) > 128:
        raise ValueError('操作編號無效')
    if kind == 'coverage' and resolution is not None:
        return dict(book=book, chapter=chapter, command=command, expected=expected, edits=[],
                    kind=kind, target=None, before=None, after=None, actor='manual', resolution=resolution)
    if kind not in ('edit', 'restore', 'undo', 'redo'):
        raise ValueError('不支援這種操作')
    if kind == 'restore':
        _version(target)
    elif target is not None:
        raise ValueError('只有還原可指定目標版本')
    if edits is None:
        edits = []
    if not isinstance(edits, list) or bool(edits) != (kind == 'edit'):
        raise ValueError('修改需要編輯清單，復原、重做及還原請交給歷史紀錄處理')
    for item in edits:
        if (not isinstance(item, dict) or type(item.get('start')) is not int or
                type(item.get('end')) is not int or not isinstance(item.get('old'), str) or
                not isinstance(item.get('replacement'), str)):
            raise ValueError('每筆修改須含 UTF-16 首尾、原選文和替換文字')
    return dict(book=book, chapter=chapter, command=command, expected=expected,
                edits=edits, kind=kind, target=target, before=before, after=after)


def _pin(doc, offset, affinity='right'):
    anchor = doc.anchor(offset, affinity)
    block = next((s.block for _, _, p in doc._spans() if p.id == anchor.fragment
                  and p.offset <= anchor.offset <= p.offset + len(p.text) for s in p.sources), None)
    return dict(offset=offset, anchor=asdict(anchor), block=block)


def _position(doc, value):
    if not isinstance(value, dict) or not {'reading', 'anchor', 'active'} <= value.keys():
        raise ValueError('缺少選取首尾或閱讀位置')
    a, b = value['anchor'], value['active']
    if type(a) is not int or type(b) is not int:
        raise ValueError('選取首尾應為整數')
    points = {'reading': _pin(doc, value['reading'])}
    if (a, b) != (-1, -1):
        points.update(anchor=_pin(doc, a, 'left' if a < b else 'right'),
                      active=_pin(doc, b, 'left' if b < a else 'right'))
    view = dict(anchor=a, active=b, reading=value['reading'])
    if 'relative' in value:
        relative = value['relative']
        if type(relative) not in (float, int) or not math.isfinite(relative):
            raise ValueError('畫面相對位置無效')
        view['relative'] = relative
    return _json(dict(view=view, points=points))


def _relocate(before, after, mark):
    """歷史跳轉保留現有書籤。原錨點消失時依接縫方向找尚存的片段。"""
    origin = Anchor(**mark['anchor'])
    located = after.locate(origin)
    if located is not None:
        return located
    cp = before.to_codepoint(mark['offset'])
    right = origin.affinity == 'right'
    # 單一舊片段的中間可能整塊消失。以兩版實際共存的子區間找最近接縫，
    # 不能直接跳到下一片段，否則會漏掉同一片段保留下來的尾字。
    surviving = {}
    for start, end, p in after._spans():
        surviving.setdefault(p.id, []).append((p.offset, p.offset + end-start, start))
    spans = list(before._spans())
    for a, b, p in spans if right else reversed(spans):
        lo = p.offset + (max(a, cp) - a if right else 0)
        hi = p.offset + (b - a if right else min(b, cp) - a)
        parts = surviving.get(p.id, ())
        for x, y, pos in parts if right else reversed(parts):
            if max(lo, x) < min(hi, y):
                index = pos + (max(lo, x) if right else min(hi, y)) - x
                return after.to_utf16(after._edge(index, origin.affinity))
    return after.to_utf16(len(after.text)) if right else 0


def _apply(doc, edits, version, marks=None, reading=None, *, actor='manual', changes=None):
    """重播逐次作用於上一筆結果的範圍。只在寫入時移動續讀位置與書籤。"""
    text_version, layout_version = doc.text_version, doc.layout_version
    for i, item in enumerate(edits):
        start, end = item['start'], item['end']
        a, b = sorted((doc.to_codepoint(start), doc.to_codepoint(end)))
        if doc.text[a:b] != item['old']:
            raise HistoryConflict('選文與現稿不一致，已保留原稿')
        change = edit_document(doc, item, version if not i else f'{version}.{i}',
                               revision=actor == 'revision')
        if change.kind == 'noop':
            raise ValueError('編輯內容沒有變更')
        if marks:
            for mark in marks.values():
                mark['offset'] = change.map_offset(mark['offset'], mark['anchor']['affinity'])
        if reading is not None:
            reading = change.map_offset(reading)
        if changes is not None:
            changes(change)
        doc = change.after
    doc = _renumber(doc, version, text_version + int(doc.text_version != text_version),
                    layout_version + int(doc.layout_version != layout_version))
    return doc, change.caret, reading


def _renumber(doc, version, text_version, layout_version):
    if (doc.version, doc.text_version, doc.layout_version) == (version, text_version, layout_version):
        return doc
    new = replace(doc, version=version, text_version=text_version, layout_version=layout_version)
    # 只改版號時沿用同一份不可變字元索引。
    for name in ('text', '_edges', '_utf16'):
        if name in doc.__dict__:
            new.__dict__[name] = doc.__dict__[name]
    return new


class ReaderHistory:
    def __init__(self, path):
        path = Path(path).resolve()
        if path.name.casefold() == 'library.sqlite':
            raise ValueError('不可將書庫當成閱讀器存檔')
        # 連 sqlite3.connect 的熱日誌復原也不能在非本程式的資料庫上執行。
        fresh = not path.exists()
        if fresh:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch(exist_ok=False)
        else:
            with path.open('rb') as f:
                header = f.read(72)
            if header[:16] != b'SQLite format 3\x00' or header[68:72] != _APP:
                raise ValueError('僅能開啟獨立的閱讀器存檔')
        self._db = sqlite3.connect(path.as_uri() + '?mode=rw', uri=True, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._cache = None
        try:
            self._db.execute('PRAGMA synchronous=FULL')
            if fresh:
                self._db.executescript('BEGIN IMMEDIATE;\n' + _SCHEMA +
                                       f'PRAGMA application_id={int.from_bytes(_APP, "big")};'
                                       'PRAGMA user_version=2; COMMIT;')
            if self._db.execute('PRAGMA user_version').fetchone()[0] != 2:
                raise ValueError('請用對應版本開啟原試讀本，本次未升級原存檔。')
        except BaseException:
            self.close()
            raise

    def close(self):
        self._db.close()
        self._cache = None

    @contextmanager
    def _transaction(self, write=False):
        with self._db:
            self._db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield

    def _live(self, book, chapter, expected=None):
        _validate_key(book, chapter)
        row = self._db.execute('SELECT version,position,marks FROM live WHERE book=? AND chapter=?',
                               (book, chapter)).fetchone()
        if not row:
            raise ValueError('章節尚未建立')
        if expected is not None and _version(expected) != row['version']:
            raise HistoryConflict('已有新版，未覆蓋現稿')
        return row

    def _event(self, book, chapter, version):
        row = self._db.execute('SELECT * FROM events WHERE book=? AND chapter=? AND version=?',
                               (book, chapter, _version(version))).fetchone()
        if not row:
            raise ValueError('找不到指定的歷史版本')
        return row

    def _load(self, book, chapter, version):
        cached = self._cache
        if cached and (cached.book, cached.chapter, cached.version) == (book, chapter, version):
            return cached
        event = self._event(book, chapter, version)
        node = self._event(book, chapter, event['content']) if event['content'] != version else event
        tail = []
        while node['snapshot'] is None:
            tail.append(node)
            node = self._event(book, chapter, node['base'])
        source = self._db.execute('SELECT originals FROM sources WHERE book=? AND chapter=?',
                                  (book, chapter)).fetchone()[0]
        doc = _unpack(node['snapshot'], source, book, chapter)
        for item in reversed(tail):
            op = json.loads(item['request'])
            doc, _, _ = _apply(doc, op['edits'], item['version'], actor=op.get('actor', 'manual'))
        receipt = json.loads(event['receipt'])
        return _renumber(doc, version, receipt['textVersion'], receipt['layoutVersion'])

    def _impact(self, doc):
        row = self._db.execute('SELECT state FROM impacts WHERE book=? AND chapter=? AND version=?',
                               (doc.book, doc.chapter, doc.version)).fetchone()
        if row is None:
            raise HistoryConflict('找不到這一版的審核依據，已停止寫入。')
        return json.loads(zlib.decompress(row[0]))

    def _remember(self, doc, state):
        self._db.execute('INSERT INTO impacts VALUES(?,?,?,?)',
                         (doc.book, doc.chapter, doc.version, zlib.compress(_json(state).encode(), 1)))

    def init(self, doc, evidence=None):
        book, chapter = doc.book, doc.chapter
        _validate_key(book, chapter)
        if doc.version != 0:
            raise ValueError('只能由第 0 版建立現稿')
        with self._transaction(True):
            live = self._db.execute('SELECT version FROM live WHERE book=? AND chapter=?',
                                    (book, chapter)).fetchone()
            if live:
                if doc != self._load(book, chapter, 0):
                    raise HistoryConflict('同一章已有不同來源，未覆蓋現稿')
                doc = self._load(book, chapter, live['version'])
            else:
                position = dict(anchor=-1, active=-1, reading=0)
                source = _json(dict(originals=[asdict(o) for o in doc.originals],
                                    history=[asdict(r) for r in doc.history]))
                self._db.execute('INSERT INTO sources VALUES(?,?,?)', (book, chapter, source))
                self._db.executemany('INSERT INTO unit_chapters VALUES(?,?,?)',
                    ((book, unit, chapter) for unit in {o.unit for o in doc.originals if o.unit}))
                self._db.execute("INSERT INTO live VALUES(?,?,0,?,'{}')",
                                 (book, chapter, _position(doc, position)))
                receipt = dict(book=book, chapter=chapter, version=0, command=None, kind='init',
                               target=None, textVersion=doc.text_version, layoutVersion=doc.layout_version,
                               canUndo=False, canRedo=False, position=position, created=time.time())
                self._db.execute("""INSERT INTO events
                    (book,chapter,version,receipt,content,depth,snapshot) VALUES(?,?,0,?,0,0,?)""",
                                 (book, chapter, _json(receipt), _snapshot(doc)))
                self._remember(doc, reader_impact.seed(doc, evidence))
        self._cache = doc
        return doc

    def read(self, book, chapter, version=None):
        with self._transaction():
            live = self._live(book, chapter)
            doc = self._load(book, chapter, live['version'] if version is None else _version(version))
        if version is None:
            self._cache = doc
        return doc

    def state(self, book, chapter):
        with self._transaction():
            return self._state(book, chapter, self._live(book, chapter))

    def _state(self, book, chapter, row):
        event = self._event(book, chapter, row['version'])
        return dict(version=row['version'], canUndo=event['undo'] is not None,
                    canRedo=event['redo'] is not None, position=json.loads(row['position'])['view'])

    def page(self, book, chapter):
        """同一讀取交易內取得畫面需要的全部資料，避免跨連線混用不同版。"""
        with self._transaction():
            live = self._live(book, chapter)
            doc = self._load(book, chapter, live['version'])
            state = self._state(book, chapter, live)
            marks = self._marks(live)
            pending = self.recover(book, chapter)
        self._cache = doc
        return doc, state, marks, pending

    def history(self, book, chapter):
        return [json.loads(row[0]) for row in self._db.execute(
            'SELECT receipt FROM events WHERE book=? AND chapter=? ORDER BY version DESC',
            (book, chapter))]

    def get_receipt(self, command):
        row = self._db.execute('SELECT receipt FROM events WHERE command=?', (command,)).fetchone()
        return json.loads(row[0]) if row else None

    def position(self, book, chapter):
        return json.loads(self._live(book, chapter)['position'])['view']

    def save_position(self, book, chapter, expected, position):
        with self._transaction(True):
            self._live(book, chapter, _version(expected))
            encoded = _position(self._load(book, chapter, expected), position)
            self._db.execute('UPDATE live SET position=? WHERE book=? AND chapter=?',
                             (encoded, book, chapter))
            return json.loads(encoded)['view']

    def bookmarks(self, book, chapter):
        return self._marks(self._live(book, chapter))

    @staticmethod
    def _marks(live):
        marks = json.loads(live['marks'])
        return {k: v['offset'] for k, v in marks.items()}

    def bookmark(self, book, chapter, expected, name, offset, affinity='right'):
        if not isinstance(name, str) or not name.strip():
            raise ValueError('書籤名稱不可空白')
        with self._transaction(True):
            marks = json.loads(self._live(book, chapter, _version(expected))['marks'])
            if offset is None:
                marks.pop(name, None)
            else:
                marks[name] = _pin(self._load(book, chapter, expected), offset, affinity)
            self._db.execute('UPDATE live SET marks=? WHERE book=? AND chapter=?',
                             (_json(marks), book, chapter))

    def _duplicate(self, request):
        row = self._db.execute('SELECT request,receipt FROM events WHERE command=?',
                               (request['command'],)).fetchone()
        if not row:
            return None
        if row['request'] != _json(request):
            raise HistoryConflict('操作編號已用於其他內容')
        return json.loads(row['receipt'])

    def stage(self, book, chapter, command, expected, edits=None, *, kind='edit', target=None,
              before=None, after=None):
        """同編號只能延長尚未提交的一組輸入。衝突草稿仍可查回，不能藉此改稿。"""
        request = _request(book, chapter, command, expected, edits, kind, target, before, after)
        with self._transaction(True):
            if self._duplicate(request):
                return
            self._live(book, chapter)
            row = self._db.execute('SELECT request FROM drafts WHERE command=?', (command,)).fetchone()
            if row:
                old = json.loads(row[0])
                if (old != dict(request, edits=old['edits'], after=old['after']) or
                        request['edits'][:len(old['edits'])] != old['edits']):
                    raise HistoryConflict('暫存內容不相符，未覆蓋原先輸入')
            self._db.execute("""INSERT INTO drafts VALUES(?,?,?,?)
                ON CONFLICT(command) DO UPDATE SET request=excluded.request""",
                             (command, book, chapter, _json(request)))

    def recover(self, book, chapter):
        return [json.loads(r[0]) for r in self._db.execute(
            'SELECT request FROM drafts WHERE book=? AND chapter=? ORDER BY rowid', (book, chapter))]

    def discard(self, command):
        self._db.execute('DELETE FROM drafts WHERE command=?', (command,))

    def discard_seen(self, book, chapter, command, expected, edits=None, *, kind='edit', target=None,
                     before=None, after=None):
        """只捨棄畫面看到的完整暫存。即使其基準已過期，仍可明確捨棄。"""
        request = _request(book, chapter, command, expected, edits, kind, target, before, after)
        with self._transaction(True):
            deleted = self._db.execute("""DELETE FROM drafts
                WHERE command=? AND book=? AND chapter=? AND request=?
                  AND NOT EXISTS (SELECT 1 FROM events WHERE command=?)""",
                                       (command, book, chapter, _json(request), command))
            if deleted.rowcount != 1:
                raise HistoryConflict('暫存已變動或已結清，請重新查回')

    def _jump(self, doc, head, kind, target, marks):
        """undo 指向一組可撤銷的輸入／還原，redo 指向上一次撤銷事件。"""
        def event(version):
            return self._event(doc.book, doc.chapter, version)

        version = doc.version + 1
        if kind == 'undo':
            if head['undo'] is None:
                raise ValueError('沒有可復原的修改')
            changed = event(head['undo'])
            target = changed['version'] - 1
            undo, redo = event(target)['undo'], version
            view = json.loads(changed['previous'])
        elif kind == 'redo':
            if head['redo'] is None:
                raise ValueError('沒有可重做的修改')
            reverted = event(head['redo'] - 1)
            target = reverted['undo']
            undo, redo = target, reverted['redo']
            view = json.loads(event(target)['receipt'])['position']
        else:
            if target >= doc.version:
                raise ValueError('須指定先前版本')
            undo, redo = version, None
            view = json.loads(event(target)['receipt'])['position']

        source = event(target)
        new = self._load(doc.book, doc.chapter, target)
        for mark in marks.values():
            mark['offset'] = _relocate(doc, new, mark)
        if kind == 'restore':
            text = doc.text.translate(_NO_BREAK) != new.text.translate(_NO_BREAK)
            layout = _breaks(doc.text) != _breaks(new.text)
        else:
            # 復原或重做依該筆原始改動判別，不讓中間其他版本影響計數。
            changed_version = head['undo'] if kind == 'undo' else target
            prior = json.loads(event(changed_version-1)['receipt'])
            changed = json.loads(event(changed_version)['receipt'])
            text = changed['textVersion'] != prior['textVersion']
            layout = changed['layoutVersion'] != prior['layoutVersion']
        new = _renumber(new, version, doc.text_version + int(text), doc.layout_version + int(layout))
        return new, undo, redo, source['content'], source['depth'], target, view

    def commit(self, book, chapter, command, expected, edits=None, *, kind='edit', target=None,
               before=None, after=None):
        request = _request(book, chapter, command, expected, edits, kind, target, before, after)
        with self._transaction(True):
            receipt, new = self._commit(request)
        if new is not None:
            self._cache = new
        return receipt

    def _commit(self, request):
        """所有文字異動的唯一入口。呼叫端須持有同一 BEGIN IMMEDIATE 交易。"""
        if not self._db.in_transaction:
            raise RuntimeError('修改現稿需要寫入交易')
        book, chapter, command = request['book'], request['chapter'], request['command']
        expected, kind, target = request['expected'], request['kind'], request['target']
        edits, before, after = request['edits'], request['before'], request['after']
        actor = request.get('actor', 'manual')
        duplicate = self._duplicate(request)
        if duplicate:
            return duplicate, None
        staged = self._db.execute('SELECT request FROM drafts WHERE command=?', (command,)).fetchone()
        if staged and staged[0] != _json(request):
            raise HistoryConflict('操作與暫存不符，已保留原先輸入')
        live = self._live(book, chapter, expected)
        head = self._event(book, chapter, expected)
        doc = self._load(book, chapter, expected)
        marks = json.loads(live['marks'])
        if before is None:
            before = json.loads(live['position'])['view']
            if kind == 'edit':
                before.update(anchor=edits[0]['start'], active=edits[0]['end'])
        previous = json.loads(_position(doc, before))['view']
        version = expected + 1
        snapshot = None
        if kind == 'edit':
            state = self._impact(doc)
            def advance(change):
                nonlocal state
                state = reader_impact.advance(state, change, actor=actor)
            new, caret, reading = _apply(doc, edits, version, marks, previous['reading'],
                                         actor=actor, changes=advance)
            if after is None:
                after = dict(previous, anchor=caret, active=caret, reading=reading)
            undo, redo, content = version, None, version
            depth = (head['depth'] + 1) % _INTERVAL
            if not depth:
                snapshot = _snapshot(new)
        elif kind == 'coverage':
            state = reader_impact.resolve_gap(doc, self._impact(doc), **request['resolution'])
            new = _renumber(doc, version, doc.text_version, doc.layout_version)
            undo, redo = version, None
            content, depth, after = head['content'], head['depth'], previous
        else:
            new, undo, redo, content, depth, target, after = self._jump(
                doc, head, kind, target, marks)
            # The destination's evidence travels with its exact historical text.
            state = self._impact(self._load(book, chapter, target))
        position = _position(new, after)
        receipt = dict(book=book, chapter=chapter, version=version, command=command, kind=kind,
                       actor=actor, offer=request.get('offer'),
                       target=target, textVersion=new.text_version, layoutVersion=new.layout_version,
                       canUndo=undo is not None, canRedo=redo is not None,
                       position=json.loads(position)['view'], created=time.time())
        self._db.execute("""INSERT INTO events
            (book,chapter,version,command,request,receipt,previous,undo,redo,content,base,depth,snapshot)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                         (book, chapter, version, command, _json(request), _json(receipt),
                          _json(previous), undo, redo, content, head['content'], depth, snapshot))
        self._db.execute('UPDATE live SET version=?,position=?,marks=? WHERE book=? AND chapter=?',
                         (version, position, _json(marks), book, chapter))
        self._remember(new, state)
        self.discard(command)
        return receipt, new


_NO_BREAK = str.maketrans('', '', '\n\u2028')


def _breaks(text):
    return [(i, c) for i, c in enumerate(text) if c in '\n\u2028']
