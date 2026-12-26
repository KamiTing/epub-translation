"""Seal a local WPF build and verify the installed payload before launching it."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import sys


DLL = '譯本工房.dll'
EXE = 'Workshop.exe'
PUBLISHED = '譯本工房.exe'
MANIFEST = 'native.json'
MARKER = 'installed.version'
TOOL = 'native_package.py'
DESKTOP = (DLL, '譯本工房.deps.json', '譯本工房.runtimeconfig.json', 'python.path')
OPTIONAL = ('engine/inference.path', 'engine/.runtime/agy/agy.exe')
BASELINE = '0.45.1'


def require(condition, message='原生程式檔案或版本不符。'):
    if not condition:
        raise ValueError(message)


def regular(path, *, directory=False):
    info = path.lstat()
    require(not (info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT) and
            (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1))
    return path


def digest(path):
    with regular(path).open('rb') as data:
        return hashlib.file_digest(data, 'sha256').hexdigest()


def payload(root, *, installed, include_tool=True):
    # Canonical paths use the installed executable name, even in a preview build.
    # Never import a preview, a library, browser files or arbitrary subdirectories.
    paths = {name: root / name for name in DESKTOP}
    paths[EXE] = root / (EXE if installed else PUBLISHED)
    if include_tool:
        paths[TOOL] = root / TOOL
    engine = regular(root / 'engine', directory=True)
    core = regular(engine / 'core', directory=True)
    for item in engine.rglob('*'):
        name = item.relative_to(root).as_posix()
        if item.is_dir():
            regular(item, directory=True)
            require(name in ('engine/core', 'engine/.runtime', 'engine/.runtime/agy'))
        else:
            require(name in OPTIONAL or name == 'engine/requirements.lock.txt' or
                    item.parent == core and (item.suffix == '.py' or item.name == 'openai_efforts.json'))
            paths[name] = item
    require({'engine/requirements.lock.txt', 'engine/core/server.py', 'engine/core/build_identity.py',
             'engine/core/library_lock.py', 'engine/core/desktop_contract.py'} <= paths.keys())
    return {name: digest(path) for name, path in paths.items()}


def identity(root):
    output = subprocess.check_output([sys.executable, '-I', '-B', '-X', 'utf8',
                                      str(root / 'core' / 'build_identity.py'), '--core-only'],
                                     stderr=subprocess.DEVNULL, timeout=30)
    info = json.loads(output)
    require(re.fullmatch('[0-9a-f]{64}', info['core_build_id']))
    return info['core_version'], info['core_build_id']


def describe(root, version, files):
    require(re.fullmatch(r'\d+\.\d+\.\d+(?:[-+][a-zA-Z0-9.-]+)?', version))
    core_version, build = identity(root / 'engine')
    return dict(desktop_version=version, desktop_sha256=files[DLL], core_version=core_version,
                core_build_id=build, api_version=1, library_version=9, files=files)


def seal(root, version, *, installed=False):
    result = describe(root, version, payload(root, installed=installed))
    with (root / MANIFEST).open('x', encoding='ascii') as output:
        json.dump(result, output, sort_keys=True, indent=2)
    return result


def verify(root, version, *, installed):
    files = payload(root, installed=installed)
    expected = json.loads(regular(root / MANIFEST).read_bytes())
    require(files == expected['files'])
    require(describe(root, version, files) == expected)
    require(Path((root / 'python.path').read_text(encoding='utf-8').strip()) == Path(sys.executable),
            '請核對本機 Python 執行環境。')
    if installed:
        require({p.name for p in root.iterdir()} == {*DESKTOP, EXE, TOOL, 'engine', MANIFEST, MARKER})
    return expected


def check_library(folder):
    """Reject absent, empty, preview and foreign databases without running Store."""
    regular(folder, directory=True)
    require(not os.path.lexists(folder / '.wpf-preview'), '不可將預覽副本當成正式書庫。')
    database = regular(folder / 'library.sqlite')
    for name in ('.library.lock', 'library.sqlite-wal', 'library.sqlite-shm', 'library.sqlite-journal'):
        if os.path.lexists(folder / name):
            regular(folder / name)
    # This read cannot create WAL sidecars or perform recovery. The owning core
    # checks the latest committed schema again (including WAL) under its lock.
    with closing(sqlite3.connect(database.as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        require(db.execute('SELECT max(version) FROM library_migrations').fetchone()[0] in (8, 9),
                '僅支援第 8 或 9 版書庫。')
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        require({'books', 'units', 'revisions', 'requests', 'workspace_drafts'} <= tables, '書庫不完整。')


def launch():
    root = Path(__file__).absolute().parent
    home = root.parent.parent
    require(root == home / '.runtime' / 'wpf' and home == Path.cwd())
    for directory in (*home.parents, home, root.parent, root):
        regular(directory, directory=True)
    version = regular(root / MARKER).read_text(encoding='ascii').strip()
    verify(root, version, installed=True)
    check_library(home / 'data')
    child = subprocess.Popen([str(root / EXE), '--installed'], cwd=home, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(f'Workshop.exe --installed PID={child.pid}')


if __name__ == '__main__':
    try:
        if sys.argv[1:] == ['launch']:
            launch()
        elif len(sys.argv) == 3 and sys.argv[1] == 'seal':
            seal(Path(__file__).resolve().parent, sys.argv[2])
        else:
            raise ValueError()
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        sys.exit('無法確認原生程式或書庫。請核對本機建置及 data 位置，再執行 install.ps1。')
