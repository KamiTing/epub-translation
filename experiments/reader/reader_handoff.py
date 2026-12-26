"""R06 離線交接。stage 只讀取關閉的單書副本，upgrade 絕不直接接手原書庫。

舊庫保留為 library.sqlite.bak，不在舊程式可辨識的入口暴露舊選稿。根目錄的
library.sqlite 僅保存交接證明。備份與還原包含完整新舊資料，回退一律另建目錄。
"""
import argparse
from contextlib import ExitStack, closing, contextmanager
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import uuid

from reader_handoff_files import (DB, FORMAT, FROZEN, GUARD, LOCK, RETIRED, STAGE,
                                  copy_checked, digest, directory, install_guard,
                                  inventory, legacy, readonly, seal, write_json)


def _windows():
    if os.name != 'nt':
        raise ValueError('隔離書庫交接只支援可排除閒置書庫連線的本機 Windows 磁碟。')


@contextmanager
def _locked(root):
    from reader_backup import _plain
    import library_lock
    if os.path.lexists(root / LOCK):
        _plain(root / LOCK)
    try:
        lock = library_lock.acquire(root)
    except library_lock.LibraryLockError as exc:
        raise ValueError(str(exc)) from None
    with lock:
        yield


def _target(path):
    path = Path(path)
    parent = directory(path.parent)
    result = parent / path.name
    if (not path.name or path.name.endswith(('.', ' ')) or ':' in path.name or os.path.lexists(result)
            or any((p / name).exists() for p in result.parents
                   for name in (DB, 'reader.sqlite', 'backup.json', STAGE))):
        raise ValueError('請在書庫及備份之外指定尚不存在的新目錄。')
    return result


def stage(source, target):
    """為交接另建單書庫。絕不在來源建立鎖檔、開啟可寫 Store 或執行復原。"""
    from reader_backup import _destination, _offline
    _windows()
    source, target = directory(source), _target(target)
    with ExitStack() as locks:
        if (source / LOCK).exists():
            locks.enter_context(_locked(source))
        locks.enter_context(_offline(source / DB))
        book, files = legacy(source)
        with _destination(source, target) as (_, work):
            work.mkdir()
            for name, expected in files.items():
                copy_checked(source / name, work / name, expected)
            if legacy(source) != (book, files):
                raise ValueError('建立交接副本時來源已改變。')
            write_json(work / STAGE, dict(format=FORMAT, book=book, id=uuid.uuid4().hex))
            (work / LOCK).touch(exist_ok=False)
    return book


def _assemble(root, work, book, files, identity):
    from reader_backup import prepare_copy
    from reader_session import _write
    prepare_copy(root, work, book)
    info = json.loads((work / 'book.json').read_bytes())
    info.update(format=FORMAT, handoffId=identity)
    _write(work / 'book.json', json.dumps(info, ensure_ascii=False).encode())
    frozen = {}
    for name, expected in files.items():
        destination = FROZEN if name == DB else name
        (work / destination).parent.mkdir(exist_ok=True)
        (root / name).rename(work / destination)
        frozen[destination] = expected
    with closing(sqlite3.connect(work / 'reader.sqlite')) as db, db:
        db.execute('CREATE TABLE reader_handoff (id TEXT PRIMARY KEY, book TEXT NOT NULL)')
        db.execute('INSERT INTO reader_handoff VALUES(?,?)', (identity, book))
    with closing(sqlite3.connect(work / DB)) as guard, guard:
        guard.execute('CREATE TABLE library_migrations(version INTEGER PRIMARY KEY)')
        guard.execute('INSERT INTO library_migrations VALUES(?)', (GUARD,))
        guard.execute('CREATE TABLE reader_handoff(id TEXT PRIMARY KEY, book TEXT, header TEXT, frozen TEXT)')
        guard.execute('INSERT INTO reader_handoff VALUES(?,?,?,?)',
                      (identity, book, digest(work / 'book.json'), json.dumps(frozen)))


def upgrade(root, book, backup_dir):
    """持有正式核心同一把鎖，從複驗、備份到最後一個原子替換都不放開。"""
    from reader_backup import _offline, _plain, backup
    _windows()
    root, backup_dir = directory(root), _target(backup_dir)
    if not (root / STAGE).is_file():
        raise ValueError('只接受由 stage 新建的隔離副本，未接手原書庫。')
    _plain(root / STAGE)
    with _locked(root), tempfile.TemporaryDirectory(dir=root.parent) as tmp:
        stamp = json.loads((root / STAGE).read_bytes())
        if (not isinstance(stamp, dict) or not isinstance(stamp.get('id'), str)
                or stamp != dict(format=FORMAT, book=book, id=stamp['id']) or not stamp['id']):
            raise ValueError('交接副本識別不符。')
        seed, work = Path(tmp) / 'old', Path(tmp) / 'reader'
        seed.mkdir()
        with seal(root / DB, seed / DB), ExitStack() as held:
            _, files = legacy(root, book, sealed=seed / DB)
            for name, expected in files.items():
                if name != DB:
                    held.enter_context(_offline(root / name))
                    copy_checked(root / name, seed / name, expected)
            _assemble(seed, work, book, files, stamp['id'])
            # 升級前就取得可獨立還原的完整備份，包括仍未編輯的新稿與原庫所有資料。
            backup(work, backup_dir)
            if legacy(root, book, sealed=work / FROZEN)[1] != files:
                raise ValueError('交接期間舊庫有變動，未交接。')
            # 先安置新檔。最後一步完成前，任何新入口都因缺少交接證明而不能開啟。
            # 中斷時原庫仍在原路徑，亦可從完整備份還原到全新目錄。
            with ExitStack() as pending:
                for name in ('reader.sqlite', FROZEN, 'publication.epub', 'last.json', 'book.json'):
                    if (work / name).exists():
                        (work / name).rename(root / name)
                        pending.callback((root / name).rename, work / name)
                install_guard(work / DB, root / DB)
                pending.pop_all()


def _proof(root, files):
    with readonly(root / DB) as guard:
        if guard.execute('SELECT version FROM library_migrations').fetchall() != [(GUARD,)]:
            raise ValueError('缺少新版書庫交接證明，已停止操作。')
        row, = guard.execute('SELECT id,book,header,frozen FROM reader_handoff').fetchall()
    identity, book, header, frozen = row
    frozen = json.loads(frozen)
    if (not {FROZEN, STAGE} <= frozen.keys() or not frozen.keys() <= files.keys()
            or digest(files['book.json']) != header):
        raise ValueError('書庫交接證明與存檔不符。')
    info = json.loads(files['book.json'].read_bytes())
    if ((info.get('format'), info.get('handoffId'), info.get('book')) != (FORMAT, identity, book)
            or json.loads(files[STAGE].read_bytes()) != dict(format=FORMAT, book=book, id=identity)):
        raise ValueError('書目、交接識別或書庫不符。')
    return info, frozen


def handoff_files(folder, restoring):
    """供 reader_backup 使用。舊目錄另有嚴格清單，不能因交接而放寬。"""
    if not any(os.path.lexists(folder / name) for name in (STAGE, FROZEN)):
        return None
    files = inventory(folder)
    if restoring:
        files.pop('backup.json')
        if 'book.json' in files:
            raise ValueError('備份內含可寫書目。')
        files['book.json'] = files.pop('book.json.bak')
    _, frozen = _proof(folder, files)
    for name in files.keys() - frozen.keys() - {DB, 'reader.sqlite', 'book.json', 'last.json', 'publication.epub'}:
        if not name.startswith('editions/') or not name.lower().endswith('.epub'):
            raise ValueError('交接書庫有未確認檔案或尚未結清的交易。')
    return files


class Owner:
    """持有桌面核心鎖，並在整個 Session 禁止改寫凍結的舊庫、原書與舊成品。"""

    def __init__(self, root, info):
        from reader_backup import _offline
        self.source = root
        self.database = root / FROZEN
        self._leases = ExitStack()
        with ExitStack() as stack:
            stack.enter_context(_locked(root))
            if (root / RETIRED).exists():
                raise ValueError('已另存回退書庫，這份原稿已停用。可將備份還原至新目錄。')
            files = inventory(root)
            for name in (DB, 'book.json'):
                stack.enter_context(_offline(files[name]))
            current, self.frozen = _proof(root, files)
            if current != info:
                raise ValueError('交接書目剛剛變動，請重新開啟。')
            fixed = dict(self.frozen)
            if info.get('publicationSource'):
                fixed['publication.epub'] = info['publicationSource']
            for name, expected in fixed.items():
                stack.enter_context(_offline(files[name]))
                if digest(files[name]) != expected:
                    raise ValueError('交接時保存的舊庫、原書或成品已變動，未開啟工作稿。')
            with readonly(root / 'reader.sqlite') as db:
                if db.execute('SELECT id,book FROM reader_handoff').fetchall() != [(info['handoffId'], info['book'])]:
                    raise ValueError('交接紀錄與工作稿不符。')
            self._identity = {name: (root / name).stat().st_ino for name in (DB, LOCK, 'reader.sqlite')}
            self._leases = stack.pop_all()

    def check(self):
        if (self._leases is None or (self.source / RETIRED).exists()
                or any((self.source / name).stat().st_ino != ino for name, ino in self._identity.items())):
            raise ValueError('書庫交接權限已改變，請重新開啟。')

    def close(self):
        if self._leases is not None:
            self._leases.close()
            self._leases = None


def claim(root, info):
    root = Path(root)
    if info.get('format') != FORMAT:
        if any(os.path.lexists(root / name) for name in (STAGE, FROZEN, DB, RETIRED)):
            raise ValueError('此目錄同時含有舊庫或交接紀錄，不能以普通試讀本開啟。')
        return None
    _windows()
    return Owner(directory(root), info)


def rollback(root, archive_dir, legacy_target):
    """先保存所有新舊資料。能無損表示現稿時才交出另一個舊版目錄。"""
    from reader_backup import _offline, _transfer, restore
    from reader_handoff_rollback import compatible_copy
    from reader_session import Session
    _windows()
    root, archive_dir, legacy_target = directory(root), _target(archive_dir), _target(legacy_target)
    if archive_dir == legacy_target:
        raise ValueError('備份與回退須使用兩個不同的新目錄。')
    info = json.loads((root / 'book.json').read_bytes())
    if info.get('format') != FORMAT:
        raise ValueError('請指定已完成交接的獨立書庫。')
    with closing(claim(root, info)) as owner, _offline(root / 'reader.sqlite'):
        _transfer(root, archive_dir, False, owner=owner)
        with tempfile.TemporaryDirectory(dir=legacy_target.parent) as tmp:
            # 從剛建立的備份實際還原並讀回，無法確認時仍保留原稿及這份備份。
            restored, old = Path(tmp) / 'restored', Path(tmp) / 'old'
            restore(archive_dir, restored)
            with closing(Session(restored)) as saved:
                changes = compatible_copy(saved, old)
            owner.check()
            # 舊版可用目錄公布之前先讓原目錄退出使用，避免產生兩個可寫入口。
            write_json(root / RETIRED, dict(id=info['handoffId']))
            try:
                old.rename(legacy_target)
            except OSError:
                (root / RETIRED).unlink()
                raise
    return changes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest='action', required=True)
    for operation, fields in ((stage, ('source', 'target')), (upgrade, ('root', 'book', 'backup_dir')),
                              (rollback, ('root', 'archive_dir', 'legacy_target'))):
        command = actions.add_parser(operation.__name__, help=operation.__doc__)
        for key in fields:
            command.add_argument(key, type=str if key == 'book' else Path)
        command.set_defaults(run=operation)
    args = vars(parser.parse_args())
    args.pop('action')
    run = args.pop('run')
    try:
        result = run(**args)
        if run is rollback:
            print(f'另存舊版可讀的工作稿，更新 {result} 個選稿。完整歷史及閱讀位置保存在新版備份。')
        elif run is stage:
            print('已建立單書隔離副本。')
        else:
            print('已備份並接手隔離副本，舊版無法再開啟此目錄。')
    except (ValueError, OSError, sqlite3.Error, KeyError, TypeError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
