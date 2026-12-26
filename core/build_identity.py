"""Identify the Python core independently, or include the legacy desktop bundle."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile


CORE_VERSION = '0.42.8'
REQUIRED_CORE = ('server.py', 'build_identity.py', 'core_startup.py', 'library_lock.py',
                 'desktop_contract.py', 'store.py', 'migrations.py', 'openai_efforts.py',
                 'desktop_drafts.py', 'drafts.py', 'desktop_snapshot.py', 'native_review.py', 'manual_review.py')


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _component(root, paths):
    files = {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
             for p in paths}
    return _digest(files)


def _sources(root):
    folder = root / 'core'
    for name in REQUIRED_CORE:
        path = folder / name
        if not path.is_file():
            raise FileNotFoundError(path)
        source = path.read_bytes()
        if not source.strip():
            raise ValueError(f'核心檔案是空的：{name}')
        compile(source, str(path), 'exec', dont_inherit=True)
    mapping = folder / 'openai_efforts.json'
    catalog = json.loads(mapping.read_text(encoding='utf8'))
    if not isinstance(catalog, dict) or not catalog:
        raise ValueError('缺少有效的模型思考程度設定')
    return [*folder.glob('*.py'), mapping]


def _identity(components, desktop_version=None):
    # Keep the original hash input for the existing About screen and release checks.
    identity = dict(version=desktop_version or CORE_VERSION, components=components)
    return dict(identity, build_id=_digest(identity), desktop_version=desktop_version,
                core_version=CORE_VERSION, core_build_id=components['core'])


def build_core(root):
    """Read only the Python sources, even if a desktop is installed alongside."""
    return _identity({'core': _component(root, _sources(root))})


def build(root):
    """A partial or broken desktop bundle must not silently become a core build."""
    if not any(os.path.lexists(root / name) for name in ('package.json', 'desktop', 'ui')):
        return build_core(root)
    package = json.loads((root / 'package.json').read_text(encoding='utf-8-sig'))
    version = package.get('version') if isinstance(package, dict) else None
    if not isinstance(version, str) or not version.strip():
        raise ValueError('package.json 缺少有效的桌面版本')
    desktop = [p for p in (root / 'desktop').iterdir() if p.suffix in ('.cjs', '.cmd')]
    if root / 'desktop' / 'main.cjs' not in desktop:
        raise FileNotFoundError(root / 'desktop' / 'main.cjs')
    ui = [root / 'ui' / name for name in ('index.html', 'bundle.js', 'bundle.css')]
    return _identity(dict(core=_component(root, _sources(root)),
                          desktop=_component(root, desktop), ui=_component(root, ui)), version)


def export_core(root, destination):
    """Copy only Python source and the dependency lock into a new directory."""
    root = root.resolve(strict=True)
    if os.path.lexists(destination):
        raise FileExistsError(destination)
    files = _sources(root) + [root / 'requirements.lock.txt']
    for path in files:
        if path.resolve(strict=True) != path or not path.is_file():
            raise ValueError(f'核心匯出只接受一般檔案：{path.name}')
    expected = build_core(root)
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        stage = Path(temp) / 'export'
        (stage / 'core').mkdir(parents=True)
        for path in files:
            shutil.copyfile(path, stage / path.relative_to(root))
        if build_core(stage) != expected:
            raise RuntimeError('匯出的核心與來源不符，請重新匯出')
        stage.rename(destination)
    return expected


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--core-only', action='store_true', help='只核對核心來源')
    mode.add_argument('--export-core', type=Path, metavar='DIR', help='匯出核心到新目錄')
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    if args.export_core:
        identity = export_core(root, args.export_core)
    else:
        identity = build_core(root) if args.core_only else build(root)
    print(json.dumps(identity, indent=2))
