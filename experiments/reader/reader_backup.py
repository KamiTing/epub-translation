"""R06 只處理已關閉的隔離副本。prepare、backup、restore 均須指定新目錄。"""
import argparse
from contextlib import closing, contextmanager, nullcontext
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import tempfile

from reader_session import Session, _write, prepare
from reader_document_sqlite import _closed
import hierarchy


@contextmanager
def _destination(source, target):
    """先在同一磁碟完成並驗證，成功才提供整份副本。"""
    source = Path(source).resolve(strict=True)
    target = Path(target)
    target = target.parent.resolve(strict=True) / target.name
    if (os.path.lexists(target) or source in target.parents or
            any((p / name).exists() for p in target.parents
                for name in ('library.sqlite', 'reader.sqlite', 'backup.json'))):
        raise ValueError('請在書庫、試讀本及備份之外指定尚未存在的目錄。')
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        work = Path(tmp) / 'work'
        yield source, work
        work.rename(target)


def _plain(path):
    meta = path.lstat()
    if (stat.S_ISLNK(meta.st_mode) or (stat.S_ISREG(meta.st_mode) and meta.st_nlink > 1) or
            getattr(meta, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError('請先取得獨立的普通檔案，副本內不可使用連結。')


@contextmanager
def _offline(db):
    _plain(db)
    _closed(db)
    if os.name != 'nt':
        yield
        _closed(db)
        return
    # Windows 只允許其他唯讀開啟，連閒置中的讀寫連線也必須先關閉。
    from ctypes import WinDLL, WinError, get_last_error, wintypes as w
    kernel = WinDLL('kernel32', use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE)
    create.restype = w.HANDLE
    handle = create(str(db), 0x80000000, 1, None, 3, 0, None)  # GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING
    if handle == w.HANDLE(-1).value:
        error = get_last_error()
        if error == 32:
            raise ValueError('請先關閉使用這份副本的程式，再重試。')
        raise WinError(error)
    try:
        _closed(db)
        yield
    finally:
        kernel.CloseHandle(w.HANDLE(handle))


def _location(db, doc, mark):
    """舊 WPF 譯文座標以原段計算。只將可逐字核對的範圍換算為整章 UTF-16。"""
    matches = [o for o in doc.originals if o.paragraph_id == mark['id']]
    if mark['source'] is not False or len(matches) != 1:
        raise ValueError('舊閱讀位置沒有唯一的譯文段落，已保留舊副本。')
    original, = matches
    section = json.loads(original.origin)['section']
    if hierarchy.paragraph_id(doc.book, section, original.source.block) != original.paragraph_id:
        section = f'chapter:{doc.chapter}'  # 尚未使用原稿檔的舊書庫。
    draft, = db.execute('''SELECT COALESCE((SELECT version FROM workspace_drafts WHERE unit=?),
                          (SELECT version FROM draft_watermarks WHERE unit=?),0)''',
                        (original.unit, original.unit)).fetchone()
    if (original.status != 'selected' or mark['chapter_id'] != hierarchy.chapter_id(doc.book, section)
            or type(mark['version']) is not int or type(mark['draft_version']) is not int
            or (mark['selected'], mark['version'], mark['draft_version']) !=
            (original.revision, original.version, draft)):
        raise ValueError('舊閱讀位置與選稿版本不符，未轉換書籤。')
    spans = doc.targets_for(original.source.block)
    if not spans:
        raise ValueError('舊段沒有可定位的譯文。')
    base, limit = spans[0][0], spans[-1][1]
    if doc.text[doc.to_codepoint(base):doc.to_codepoint(limit)] != original.raw_target:
        raise ValueError('舊段內有無法精確換算的格式，未轉換書籤。')
    start, length = mark['start'], mark['length']
    if (type(start) is not int or type(length) is not int or min(start, length) < 0
            or base + start + length > limit):
        raise ValueError('舊閱讀位置已超出原段。')
    a, b = base + start, base + start + length
    doc.to_codepoint(a)
    doc.to_codepoint(b)
    return a, b


def prepare_copy(source, target, book):
    """唯讀匯入一整本舊工作稿和 desktop-reading 的工作稿書籤。"""
    with _destination(source, target) as (old, work), _offline(old / 'library.sqlite'):
        if (old / 'reader.sqlite').exists():
            raise ValueError('目錄同時有舊書庫與試讀存檔，請先確認來源，未匯入可能過期的選稿。')
        if not book or Path(book).name != book or ':' in book:
            raise ValueError('書籍識別無效。')
        for file in (old / (book + '.epub'), old / (book + '.txt'), old / (book + '.twbook'),
                     old / 'desktop-reading'):
            if file.exists():
                _plain(file)
        prepare(work, old, book)
        file = old / 'desktop-reading' / f'work-{book}.json'
        if not file.exists():
            return
        _plain(file)
        state = json.loads(file.read_bytes())
        if not isinstance(state, dict) or not isinstance(state.get('marks', []), list):
            raise ValueError('舊閱讀紀錄格式無效，未轉換書籤。')
        uri = (old / 'library.sqlite').as_uri() + '?mode=ro&immutable=1'
        with closing(sqlite3.connect(uri, uri=True)) as db, closing(Session(work)) as session:
            for i, mark in enumerate(state.get('marks', []), 1):
                chapter = mark['chapter']
                a, _ = _location(db, session.h.read(book, chapter), mark)
                session.h.bookmark(book, chapter, 0, f'舊書籤 {i}', a)
            if (mark := state.get('position')) is not None:
                chapter = mark['chapter']
                a, b = _location(db, session.h.read(book, chapter), mark)
                session.request('position', chapter=chapter, expected=0, vertical=state.get('vertical', False),
                                size=state.get('size', 21), position=dict(reading=a, anchor=a, active=b))


def _files(folder, restoring):
    from reader_handoff import handoff_files
    if (files := handoff_files(folder, restoring)) is not None:
        return files
    files = {}
    for path in folder.iterdir():
        _plain(path)
        if restoring and path.name == 'backup.json':
            continue
        if path.name == 'editions' and path.is_dir():
            for entry in path.iterdir():
                _plain(entry)
                if not entry.is_file() or entry.suffix.lower() != '.epub':
                    raise ValueError('試閱成品目錄內有未確認的檔案。')
                files['editions/' + entry.name] = entry
        elif path.is_file() and path.name in ('reader.sqlite', 'last.json', 'publication.epub',
                                                'book.json.bak' if restoring else 'book.json'):
            files['book.json' if path.name == 'book.json.bak' else path.name] = path
        else:
            raise ValueError('試讀目錄中有其他檔案或未結清的交易，請確認使用已關閉的獨立副本。')
    if not {'reader.sqlite', 'book.json'} <= files.keys():
        raise ValueError('試讀本缺少書目或存檔。')
    return files


def _verify_editions(session, digests, restoring):
    db = session.h._db
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reader_editions'").fetchone():
        return
    import publication_gate
    for row in db.execute('SELECT token,book,filename,sha256,manifest,payload FROM reader_editions'):
        token, book, name, expected, raw, data = row
        manifest = json.loads(raw)
        report = manifest['approval']
        if (session.owner is None or book != session.book or report['token'] != token or not report['formal']
                or not manifest['publication'] or manifest['publication']['draft']
                or hashlib.sha256(data).hexdigest() != expected
                or Path(name).name != name or ':' in name or not name.endswith('.epub')):
            raise ValueError('正式成品的書目、登錄與內容不符。')
        publication_gate.finish(manifest, data, expected)
        key = 'editions/' + name
        if key not in digests and not restoring:
            # 登錄已完成、另存檔案前中斷。只在新備份補出已核對的原始位元組。
            from reader_release import _materialize
            _materialize(session.path / 'editions', name, data)
            digests[key] = expected
        if digests.get(key) != expected:
            raise ValueError('正式成品檔案與登錄內容不符，未覆寫。')


def _verify(work, digests, restoring):
    with closing(Session(work)) as session:
        db = session.h._db
        actual = set(map(tuple, db.execute('SELECT book, chapter FROM live')))
        expected = {(session.book, i) for i in session.toc}
        if (db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok' or not expected
                or expected != actual or len(expected) != len(session.info['chapters'])):
            raise ValueError('試讀書目與存檔無法核對。')
        if session.info.get('publicationSource') != digests.get('publication.epub'):
            raise ValueError('試讀本的原書資源不符。')
        _verify_editions(session, digests, restoring)
        for i in session.toc:
            session.h.page(session.book, i)
        session.request('start')


def _transfer(source, target, restoring, *, owner=None):
    from reader_handoff import claim
    # 先取得與桌面相同的書庫使用權，再排除不走桌面啟動流程的存檔連線。
    if not restoring and owner is None:
        folder = Path(source).resolve(strict=True)
        if (folder / 'book.json').is_file():
            owner = claim(folder, json.loads((folder / 'book.json').read_bytes()))
        lease = closing(owner) if owner else nullcontext()
    else:
        lease = nullcontext()
    with lease, _destination(source, target) as (folder, work), _offline(folder / 'reader.sqlite'):
        files = _files(folder, restoring)
        work.mkdir()
        digests = {}
        for name, src in files.items():
            dest = work / name
            dest.parent.mkdir(exist_ok=True)
            digest = hashlib.sha256()
            with src.open('rb') as data, dest.open('xb') as out:
                while chunk := data.read(1024 * 1024):
                    digest.update(chunk)
                    out.write(chunk)
                out.flush()
                os.fsync(out.fileno())
            digests[name] = digest.hexdigest()
            with dest.open('rb') as saved:
                if hashlib.file_digest(saved, 'sha256').hexdigest() != digests[name]:
                    raise ValueError('副本與來源檔案不符，請檢查磁碟。')
        manifest = dict(format='reader-backup-1', sha256=digests)
        if restoring and json.loads((folder / 'backup.json').read_bytes()) != manifest:
            raise ValueError('備份檔案不齊或內容有變，未還原。')
        _verify(work, digests, restoring)
        if not restoring:
            # 防止試讀器直接把備份當成可修改的工作稿。
            (work / 'book.json').rename(work / 'book.json.bak')
            _write(work / 'backup.json', json.dumps(manifest, ensure_ascii=False).encode())


def backup(project, target):
    _transfer(project, target, False)


def restore(snapshot, target):
    _transfer(snapshot, target, True)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('action', choices=['prepare', 'backup', 'restore'])
    cli.add_argument('source', type=Path)
    cli.add_argument('target', type=Path)
    cli.add_argument('--book', help='prepare 時的舊工作稿識別碼')
    args = cli.parse_args()
    if (args.action == 'prepare') != bool(args.book):
        cli.error('只有 prepare 需要 --book。')
    try:
        if args.action == 'prepare':
            prepare_copy(args.source, args.target, args.book)
        elif args.action == 'backup':
            backup(args.source, args.target)
        else:
            restore(args.source, args.target)
    except (ValueError, OSError, sqlite3.Error, KeyError, TypeError) as exc:
        cli.error(str(exc))
