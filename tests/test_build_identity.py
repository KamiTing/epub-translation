"""PRE-04 build and export checks without starting a server or opening a library."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'core'))
import build_identity as builds


class Identity(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'source'
        self.out = Path(temp.name) / '獨立核心'
        (self.root / 'core').mkdir(parents=True)
        shutil.copyfile(ROOT / 'core/build_identity.py', self.root / 'core/build_identity.py')
        for name in builds.REQUIRED_CORE:
            if name != 'build_identity.py':
                (self.root / 'core' / name).write_bytes(b'# fixture')
        (self.root / 'core/openai_efforts.json').write_bytes(b'{"fixture":{"chat":["low"]}}')
        (self.root / 'requirements.lock.txt').write_bytes(b'# lock')

    def desktop(self):
        (self.root / 'package.json').write_text('{"version":"1.2.3"}', encoding='utf-8-sig')
        (self.root / 'desktop').mkdir()
        (self.root / 'desktop/main.cjs').write_bytes(b'// main')
        (self.root / 'ui').mkdir()
        for name in ('index.html', 'bundle.js', 'bundle.css'):
            (self.root / 'ui' / name).write_bytes(name.encode())

    def cli(self, root, *args):
        return json.loads(subprocess.check_output(
            [sys.executable, '-I', '-S', root / 'core/build_identity.py', *args]))

    def test_desktop_version_and_legacy_hash(self):
        self.desktop()
        full = builds.build(self.root)
        self.assertEqual(full['version'], '1.2.3')
        self.assertEqual(full['desktop_version'], '1.2.3')
        self.assertEqual(full['core_version'], builds.CORE_VERSION)
        self.assertEqual(set(full['components']), {'core', 'desktop', 'ui'})
        legacy = dict(version='1.2.3', components=full['components'])
        expected = hashlib.sha256(json.dumps(legacy, sort_keys=True).encode()).hexdigest()
        self.assertEqual(full['build_id'], expected)

    def test_desktop_and_core_changes_are_distinct(self):
        self.desktop()
        original = builds.build(self.root)
        (self.root / 'ui/bundle.js').write_bytes(b'// changed')
        updated = builds.build(self.root)
        self.assertNotEqual(updated['build_id'], original['build_id'])
        self.assertEqual(updated['core_build_id'], original['core_build_id'])
        (self.root / 'core/server.py').write_bytes(b'# changed')
        changed = builds.build(self.root)
        self.assertNotEqual(changed['core_build_id'], original['core_build_id'])
        self.assertNotEqual(changed['build_id'], updated['build_id'])

    def test_sources_only_and_independent_export(self):
        self.desktop()
        full = builds.build(self.root)
        for name in ('data/private.sqlite', '.runtime/session.json', 'core/.env',
                     'core/__pycache__/cache.pyc', 'tests/local.py', 'node_modules/local.js'):
            path = self.root / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b'private')
        exported = self.cli(self.root, '--export-core', self.out)
        self.assertEqual({p.relative_to(self.out).as_posix() for p in self.out.rglob('*')},
                         {'core', 'core/openai_efforts.json', 'requirements.lock.txt',
                          *('core/' + name for name in builds.REQUIRED_CORE)})
        self.assertEqual(exported, self.cli(self.root, '--core-only'))
        self.assertEqual(exported, self.cli(self.out))
        self.assertIsNone(exported['desktop_version'])
        self.assertEqual(exported['version'], full['core_version'])
        self.assertEqual(exported['components'], {'core': full['core_build_id']})
        self.assertEqual(exported['core_build_id'], full['core_build_id'])
        self.assertNotEqual(exported['build_id'], full['build_id'])
        (self.out / 'requirements.lock.txt').unlink()
        self.assertEqual(exported, self.cli(self.out))

    def test_broken_desktop_is_not_auto_downgraded(self):
        self.desktop()
        expected = builds.build_core(self.root)
        for package in ('{', '{}', '{"version":null}', '{"version":" "}'):
            with self.subTest(package=package):
                (self.root / 'package.json').write_text(package, encoding='utf-8')
                with self.assertRaises(ValueError):
                    builds.build(self.root)
                self.assertEqual(expected, builds.build_core(self.root))
        (self.root / 'package.json').write_text('{"version":"1.2.3"}', encoding='utf-8')
        (self.root / 'ui/index.html').unlink()
        with self.assertRaises(FileNotFoundError):
            builds.build(self.root)
        (self.root / 'package.json').unlink()
        with self.assertRaises(FileNotFoundError):
            builds.build(self.root)

    def test_missing_entry_or_dependency_lock_stops_export(self):
        (self.root / 'requirements.lock.txt').unlink()
        with self.assertRaises(FileNotFoundError):
            builds.export_core(self.root, self.out)
        self.assertFalse(self.out.exists())
        (self.root / 'core/server.py').unlink()
        with self.assertRaises(FileNotFoundError):
            builds.build(self.root)

    def test_export_never_merges_into_existing_directory(self):
        self.out.mkdir()
        with self.assertRaises(FileExistsError):
            builds.export_core(self.root, self.out)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_bad_core_is_never_a_valid_native_build(self):
        for name, bad, error in (('core_startup.py', None, FileNotFoundError),
                                 ('desktop_drafts.py', None, FileNotFoundError),
                                 ('server.py', b'   ', ValueError),
                                 ('store.py', b'if :', SyntaxError),
                                 ('openai_efforts.json', b'{', ValueError)):
            with self.subTest(name=name):
                path = self.root / 'core' / name
                original = path.read_bytes()
                if bad is None:
                    path.unlink()
                else:
                    path.write_bytes(bad)
                with self.assertRaises(error):
                    builds.build_core(self.root)
                with self.assertRaises(error):
                    builds.export_core(self.root, self.out)
                self.assertFalse(self.out.exists())
                path.write_bytes(original)
