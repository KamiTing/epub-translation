"""Install or replace a local WPF program. Never replace an existing library."""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))

import library_handoff as handoff
import native_package as package
from native_package import BASELINE, EXE, MANIFEST, MARKER, PUBLISHED, TOOL, require


# The original 0.45.1 distribution predates native.json. Pin the actual archived
# desktop and its --core-only file set independently of the receiving sources.
PREVIOUS_CORE = '75936275420119303ffeeba759d108c5841d159fda41e79bca4ce44a56e498aa'
PREVIOUS_FILES = {
    EXE: '594bb0795300dbebdfdd56d47ac868dad93943a7d7ec8fa0be8de4d7898d14c8',
    package.DLL: '8c1dda83674c330a4dff6d6aea2995b8caadce4c7da66699177a31cb5de6bb84',
    '譯本工房.deps.json': 'a2e7df053a23cf0ddc537f2a3cb079a6f3a4f85982ea007f2cf557259bae0bf9',
    '譯本工房.runtimeconfig.json': '96bc2946dff8790400d652ec7f8de7bb043e954980d59470c112788b68a1fbd3',
    'engine/requirements.lock.txt': 'f3c8a7d6735d445def6430f70726985516465150b83431f92d1261ddd1ef016c',
}


def validate(root, home, version, rollback):
    if rollback:
        require(version == BASELINE and package.regular(root / MARKER).read_text().strip() == BASELINE,
                '回退限使用已封存的 0.45.1 原生程式。')
        files = package.payload(root, installed=True, include_tool=False)
        core = {key.removeprefix('engine/'): value for key, value in files.items()
                if key.startswith('engine/core/')}
        fingerprint = hashlib.sha256(json.dumps(core, sort_keys=True).encode()).hexdigest()
        require(fingerprint == PREVIOUS_CORE and PREVIOUS_FILES.items() <= files.items(),
                '回退程式或核心與封存版不符。')
        require(package.identity(root / 'engine') == ('0.42.8', PREVIOUS_CORE))
        return files
    require(version != BASELINE, '0.45.1 僅限透過 -Rollback 使用原生封存版。')
    manifest = package.verify(root, version, installed=False)
    require(manifest['files'][TOOL] == package.digest(Path(package.__file__)), '請使用對應的安裝工具。')
    require((manifest['core_version'], manifest['core_build_id']) == package.identity(home),
            '原始碼與發行包的核心不符。')
    return manifest['files']


def prepare(root, stage, files, version, rollback):
    stage.mkdir()
    for name, expected in files.items():
        source = root / (PUBLISHED if name == EXE and not rollback else name)
        dest = stage / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
        require(package.digest(dest) == expected)
    if rollback:
        shutil.copyfile(package.__file__, stage / TOOL)
        package.seal(stage, version, installed=True)
    else:
        shutil.copyfile(root / MANIFEST, stage / MANIFEST)
    (stage / MARKER).write_text(version, encoding='ascii')
    return package.verify(stage, version, installed=True)


def activate(stage, active):
    """A failed rename restores the previous program. A hard stop leaves it intact beside wpf."""
    previous = None
    if os.path.lexists(active):
        handoff._directory(active)
        handoff._tree(active)
        require(not any((active / name).exists() for name in ('data', 'library', 'sample', handoff.DB)),
                '安裝位置含書庫，已停止切換。')
        previous = active.with_name('wpf-saved-' + uuid.uuid4().hex)
        active.rename(previous)
    try:
        stage.rename(active)
    except BaseException:
        if previous and not os.path.lexists(active):
            previous.rename(active)
        raise
    return str(previous) if previous else None


def initialize(core, empty):
    # Only a new private staging directory can be initialized. Never call Store
    # on the intended data path, even when an installation has lost its files.
    code = ('import sys;sys.path.insert(0,sys.argv[1]);from store import Store;'
            'Store(sys.argv[2]).db.close()')
    subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', '-c', code, str(core), str(empty)],
                   check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def install(root, home, backup, version, *, rollback=False, new_library=False):
    home = handoff._directory(home.absolute())
    root = handoff._directory(root.absolute())
    backup = handoff._directory(backup.absolute().parent) / backup.name
    runtime = home / '.runtime'
    active = runtime / 'wpf'
    data = home / 'data'
    core = root / 'engine' / 'core'
    require(not any(backup.is_relative_to(p) for p in (data, runtime, root))
            and not os.path.lexists(backup), '備份須為程式與書庫外的新目錄。')
    require(not root.is_relative_to(active) and not root.is_relative_to(data), '請使用獨立發行包。')
    require(not any(p.name.lower() == 'data' for p in (home, *home.parents)), '請使用書庫以外的安裝目錄。')
    entry = package.regular(home / '啟動譯本工房.cmd').read_bytes().lower()
    require(b'native_package.py' in entry and b'electron' not in entry, '請先更新同版的原生啟動檔。')
    if os.path.lexists(runtime):
        handoff._directory(runtime)
    files = validate(root, home, version, rollback)
    if new_library:
        require(not rollback and not os.path.lexists(data) and not os.path.lexists(active)
                and not any(runtime.glob('wpf-saved-*')), '只有全新安裝能明確指定建立空書庫。')
        runtime.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=runtime, prefix='wpf-staging-') as folder:
            empty = Path(folder) / 'empty'
            initialize(core, empty)
            report = handoff.transfer(core, empty, backup, stage=True)
            stage = Path(folder) / 'program'
            manifest = prepare(root, stage, files, version, rollback)
            require(not os.path.lexists(data) and not os.path.lexists(active))
            empty.rename(data)
            stage.rename(active)
            previous = None
    else:
        require(data.is_dir() and (data / handoff.DB).is_file(), '找不到原書庫，請先核對 data 位置。')
        package.check_library(data)
        if not (data / '.library.lock').exists() and not (data / (handoff.DB + '-wal')).exists():
            # Refuse an incompatible cold copy before even creating a lock file.
            uri = (data / handoff.DB).as_uri() + '?mode=ro&immutable=1'
            with closing(sqlite3.connect(uri, uri=True)) as db:
                prior = db.execute('SELECT max(version) FROM library_migrations').fetchone()[0]
                handoff._check(db, prior, stage=True)
        with handoff.locked_transfer(core, data, backup, stage=True) as report:
            runtime.mkdir(exist_ok=True)
            with tempfile.TemporaryDirectory(dir=runtime, prefix='wpf-staging-') as folder:
                stage = Path(folder) / 'program'
                manifest = prepare(root, stage, files, version, rollback)
                previous = activate(stage, active)
    return dict(desktop_version=version, desktop_sha256=manifest['desktop_sha256'],
                core_build_id=manifest['core_build_id'], backup=str(backup), previous=previous, handoff=report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('root', 'home', 'backup'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--version', required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--rollback', action='store_true')
    mode.add_argument('--new-library', action='store_true')
    args = parser.parse_args()
    try:
        print(json.dumps(install(**vars(args))))
    except ValueError as error:
        parser.exit(1, f'安裝已停止。{error}\n')
    except (OSError, sqlite3.Error, KeyError, TypeError, subprocess.SubprocessError):
        parser.exit(1, '安裝已停止。請核對發行包、書庫、執行環境與備份位置，關閉程式後再試。\n')


if __name__ == '__main__':
    main()
