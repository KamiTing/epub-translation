"""R06 僅接手新建的本機 Windows 單書副本。沿用 D 版的身分、媒體與派送核對。"""
from contextlib import closing, contextmanager
from hashlib import file_digest
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat


DB = 'library.sqlite'
FROZEN = 'library.sqlite.bak'
STAGE = '.reader-stage'
LOCK = '.library.lock'
FORMAT = 'reader-r06-handoff'
RETIRED = '.reader-retired'
GUARD = int.from_bytes(b'R06H', 'big')  # 非工房 schema 序號，舊 migrations.prepare 必須拒絕。


def digest(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def readonly(path):
    db = sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True)
    db.execute('PRAGMA trusted_schema=OFF')
    db.execute('PRAGMA query_only=ON')
    return closing(db)


def directory(path):
    from reader_backup import _plain
    path = Path(path).absolute()
    if '..' in path.parts or str(path).startswith('\\\\'):
        raise ValueError('交接只接受本機目錄。')
    for p in [*reversed(path.parents), path]:
        _plain(p)
        if not p.is_dir():
            raise ValueError('請使用本機書庫目錄。')
    return path.resolve(strict=True)


def inventory(folder):
    """不可依備份內的索引拼接路徑。只用已檢查過的實際目錄項目。"""
    from reader_backup import _plain
    files = {}
    stack = [folder]
    while stack:
        for path in stack.pop().iterdir():
            _plain(path)
            rel = path.relative_to(folder).as_posix()
            if path.is_dir() and rel in ('editions', 'desktop-reading', 'desktop-positions',
                                         '.imports', '.series-imports'):
                stack.append(path)
            elif not stat.S_ISREG(path.lstat().st_mode):
                raise ValueError('交接目錄有不支援的資料夾或非常規檔案。')
            elif rel != LOCK:
                files[rel] = path
    return files


def validator():
    # 打包的閱讀器可直接開啟、備份及還原，只有離線交接工具需要 D 版檢查器。
    script = Path(__file__).resolve().parents[2] / 'desktop-wpf/tools/library_handoff.py'
    spec = importlib.util.spec_from_file_location('_r06_library_handoff', script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def legacy(folder, book=None, *, sealed=None):
    """僅接受可完整保存的單書庫。遇未知、未完成或混用的檔案均停止。"""
    checks = validator()
    files = inventory(folder)
    if sealed is not None:
        files[DB] = sealed
    with readonly(files[DB]) as db:
        counts = checks._check(db, 9)
        if counts['books'] != 1 or counts['series'] != 0:
            raise ValueError('隔離交接僅支援一份獨立單書書庫。')
        actual, = db.execute('SELECT id FROM books').fetchone()
        if book is not None and actual != book:
            raise ValueError('指定書籍與交接副本不符。')
        expected = {DB: None}
        if sealed is not None:
            expected[STAGE] = None
        for rel, checksum in checks._media(db):
            expected[rel.as_posix()] = checksum
        for rel, fields in checks._settings(db):
            if rel.as_posix() in files:
                checks._validate_settings(files[rel.as_posix()], fields)
                expected[rel.as_posix()] = None
    if files.keys() != expected.keys():
        raise ValueError('書庫缺檔或混有其他資料，未交接。')
    result = {name: digest(path) for name, path in files.items()}
    if any(value and result[name] != value for name, value in expected.items()):
        raise ValueError('書庫的原書、結構稿或舊成品內容不符。')
    return actual, result


def copy_checked(src, dest, expected):
    dest.parent.mkdir(exist_ok=True)
    with src.open('rb') as stream, dest.open('xb') as out:
        shutil.copyfileobj(stream, out, 1024 * 1024)
        out.flush()
        os.fsync(out.fileno())
    if digest(dest) != expected:
        raise ValueError('交接期間檔案發生變動。')


def write_json(path, value):
    with path.open('xb') as stream:
        stream.write(json.dumps(value, ensure_ascii=False).encode())
        stream.flush()
        os.fsync(stream.fileno())


@contextmanager
def seal(source, copy):
    """讀取唯一的資料庫控制代碼。連 SQLite 的唯讀降級開啟也會建立 WAL，故一併禁止。"""
    from ctypes import WinDLL, WinError, get_last_error, wintypes as w
    import msvcrt
    from reader_backup import _plain
    from reader_document_sqlite import _closed
    _plain(source)
    _closed(source)
    kernel = WinDLL('kernel32', use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE)
    create.restype = w.HANDLE
    handle = create(str(source), 0x80000000, 4, None, 3, 0, None)  # GENERIC_READ, FILE_SHARE_DELETE
    if handle == w.HANDLE(-1).value:
        error = get_last_error()
        if error == 32:
            raise ValueError('請先關閉使用這份書庫的程式。')
        raise WinError(error)
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        kernel.CloseHandle(w.HANDLE(handle))
        raise
    with os.fdopen(fd, 'rb') as stream:
        _closed(source)
        with copy.open('xb') as out:
            shutil.copyfileobj(stream, out, 1024 * 1024)
            out.flush()
            os.fsync(out.fileno())
        stream.seek(0)
        if file_digest(stream, 'sha256').hexdigest() != digest(copy):
            raise ValueError('交接副本與原書庫內容不符。')
        yield


def install_guard(guard, target):
    """在持有舊檔的唯讀控制代碼時原子取代。普通 os.replace 須先放開該檔。

    此處必須保留讀鎖，避免不經 library_lock 的 Store 在最後檢查後搶開舊檔。
    只支援 Windows FileRenameInfoEx，不支援時中止，不以解鎖、刪除或搬走舊檔替代。
    """
    from ctypes import (Structure, WinDLL, WinError, byref, c_wchar, get_last_error,
                        sizeof, wintypes as w)
    kernel = WinDLL('kernel32', use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE)
    create.restype = w.HANDLE
    rename = kernel.SetFileInformationByHandle
    rename.argtypes = (w.HANDLE, w.UINT, w.LPVOID, w.DWORD)
    rename.restype = w.BOOL
    path = str(target)
    length = len(path.encode('utf-16le'))

    class Rename(Structure):
        _fields_ = [('flags', w.DWORD), ('root', w.HANDLE), ('length', w.DWORD),
                    ('name', c_wchar * (length // 2 + 1))]

    handle = create(str(guard), 0x10000, 5, None, 3, 0, None)  # DELETE, SHARE_READ | SHARE_DELETE
    if handle == w.HANDLE(-1).value:
        raise WinError(get_last_error())
    try:
        info = Rename(3, None, length, path)  # REPLACE_IF_EXISTS | POSIX_SEMANTICS
        if not rename(handle, 22, byref(info), sizeof(info)):  # FileRenameInfoEx
            raise WinError(get_last_error())
    finally:
        kernel.CloseHandle(w.HANDLE(handle))
