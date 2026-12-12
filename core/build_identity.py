"""Identify the runtime files used by a desktop build, independently of its location."""
import hashlib
import json
from pathlib import Path


def build(root):
    groups = {
        'core': sorted((root / 'core').glob('*.py')),
        'desktop': sorted(p for p in (root / 'desktop').iterdir() if p.suffix in ('.cjs', '.cmd')),
        'ui': [root / 'ui' / name for name in ('index.html','bundle.js','bundle.css')],
    }
    def checksum(value):
        return hashlib.sha256(value).hexdigest()
    hashes = {}
    for group, paths in groups.items():
        files = {p.relative_to(root).as_posix(): checksum(p.read_bytes()) for p in paths}
        hashes[group] = checksum(json.dumps(files, sort_keys=True).encode())
    version = json.loads((root / 'package.json').read_text(encoding='utf-8-sig'))['version']
    identity = {'version': version, 'components': hashes}
    return dict(identity, build_id=checksum(json.dumps(identity,sort_keys=True).encode()))


if __name__ == '__main__':
    print(json.dumps(build(Path(__file__).resolve().parents[1]), indent=2))
