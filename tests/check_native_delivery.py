"""Create/check native source manifests and optionally validate an isolated WPF build."""
import argparse
import hashlib
import json
from pathlib import Path
import stat
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
INDEX = 'DELIVERY-MANIFEST.json'
DETAILS = 'SHA256-MANIFEST.json'
EXCLUDE = {INDEX, DETAILS, '施工追蹤.md'}
FORBIDDEN = {
    'node_modules', 'package.json', 'package-lock.json', 'npm-shrinkwrap.json', 'yarn.lock',
    'pnpm-lock.yaml', '.npmrc', 'node.exe', 'npm.cmd', 'npx.cmd', 'electron.exe', 'esbuild.exe',
    'libnode.dll', 'chrome.dll', 'libcef.dll', 'webview2loader.dll', '啟動demo.cmd',
}
EXTENSIONS = {'.js', '.cjs', '.mjs', '.jsx', '.ts', '.tsx', '.asar', '.node',
              '.html', '.htm', '.css', '.vue', '.svelte', '.bundle', '.zip', '.7z'}


def check(condition, detail):
    if not condition:
        raise ValueError(detail)


def check_name(name):
    path = Path(name)
    check(not path.is_absolute() and not path.drive and '..' not in path.parts, name)
    check(path.suffix.lower() not in EXTENSIONS and not FORBIDDEN.intersection(name.lower().split('/')), name)
    check(not name.lower().startswith(('ui/', 'desktop/')), name)


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def source_files():
    raw = subprocess.check_output(['git', 'ls-files', '-z'], cwd=ROOT)
    names = raw.decode('utf-8').rstrip('\0').split('\0')
    for name in sorted(names):
        check_name(name)
        if name in EXCLUDE or name.startswith(('docs/', 'experiments/')):
            continue
        path = ROOT / name
        check(path.is_file() and not path.is_symlink() and path.resolve() == path, name)
        yield dict(path=name, bytes=path.stat().st_size, sha256=digest(path))


def verify_package(package):
    # Check the actual output tree, not just the payload covered by native.json.
    check(package.is_dir(), 'Missing package')
    for item in package.rglob('*'):
        name = item.relative_to(package).as_posix()
        check(not item.is_symlink() and not getattr(item.lstat(), 'st_file_attributes', 0)
              & stat.FILE_ATTRIBUTE_REPARSE_POINT, name)
        check_name(name)
    # native_package.verify invokes the exported identity script. Check it against this checkout first.
    for item in (package / 'engine' / 'core').glob('*.py'):
        check(digest(item) == digest(ROOT / 'core' / item.name), 'Mismatched Python source: ' + item.name)
    check((package / 'engine/core/build_identity.py').is_file(), 'Missing core identity')
    sys.path.insert(0, str(ROOT / 'desktop-wpf' / 'tools'))
    import native_package
    info = json.loads((ROOT / 'NATIVE-RELEASE.json').read_bytes())
    seal = json.loads((package / 'native.json').read_bytes())
    for key in ('desktop_version', 'core_version', 'api_version', 'library_version', 'core_build_id'):
        check(seal[key] == info[key], 'Unexpected package ' + key)
    # Different build roots and SDKs can produce different DLL hashes.
    native_package.verify(package, info['desktop_version'], installed=False)
    print('Native package checked:', info['desktop_version'], seal['desktop_sha256'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true', help='Regenerate from tracked files in the release worktree')
    parser.add_argument('--package', type=Path, help='Optional local WPF build from this checkout')
    args = parser.parse_args()
    details = list(source_files())
    index = {row['path']: row['sha256'] for row in details}
    check({'啟動譯本工房.cmd', 'desktop-wpf/Workshop.csproj', 'core/server.py',
           'requirements.lock.txt', 'THIRD_PARTY.json', 'LICENSE', 'NATIVE-RELEASE.json'} <= index.keys(),
          'Incomplete source')
    pinned = dict(line.split('==') for line in (ROOT / 'requirements.lock.txt').read_text('utf8').splitlines()
                  if line.strip() and not line.startswith('#'))
    notices = json.loads((ROOT / 'THIRD_PARTY.json').read_bytes())
    check({row['name']: row['version'] for row in notices if row.get('license')} == pinned,
          'Third-party inventory disagrees with Python lock')
    if args.package:
        verify_package(args.package.resolve())
    for name, expected in ((INDEX, index), (DETAILS, details)):
        manifest = ROOT / name
        if args.write:
            manifest.write_text(json.dumps(expected, ensure_ascii=False, indent=2) + '\n',
                                encoding='utf8', newline='\n')
        check(json.loads(manifest.read_bytes()) == expected, name + ' out of date')
    print('Native source checked:', len(index), 'files,', len(pinned), 'pinned Python dependencies')


if __name__ == '__main__':
    main()
