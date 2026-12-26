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

    def cli(self, root, *args):
        return json.loads(subprocess.check_output(
            [sys.executable, '-I', '-S', root / 'core/build_identity.py', *args]))

    def test_default_identity_matches_core_hash_contract(self):
        def digest(value):
            return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
        files = {f'core/{p.name}': hashlib.sha256(p.read_bytes()).hexdigest()
                 for p in (self.root / 'core').iterdir()}
        core = digest(files)
        identity = dict(version=builds.CORE_VERSION, components={'core': core})
        expected = dict(identity, build_id=digest(identity), desktop_version=None,
                        core_version=builds.CORE_VERSION, core_build_id=core)
        self.assertEqual(builds.build(self.root), expected)
        self.assertEqual(builds.build_core(self.root), expected)
        self.assertEqual(self.cli(self.root), expected)
        self.assertEqual(self.cli(self.root, '--core-only'), expected)

    def test_desktop_and_core_changes_are_distinct(self):
        original = builds.build(self.root)
        # A leftover folder or an independently versioned host cannot select another build.
        (self.root / 'desktop').mkdir()
        (self.root / 'native.json').write_text('{"desktop_version":"1.2.3"}', encoding='utf8')
        self.assertEqual(builds.build(self.root), original)
        self.assertEqual(self.cli(self.root), original)
        (self.root / 'core/server.py').write_bytes(b'# changed')
        changed = builds.build(self.root)
        self.assertNotEqual(changed['core_build_id'], original['core_build_id'])
        self.assertNotEqual(changed['build_id'], original['build_id'])

    def test_sources_only_and_independent_export(self):
        original = builds.build(self.root)
        for name in ('data/private.sqlite', '.runtime/session.json', 'core/.env',
                     'core/__pycache__/cache.pyc', 'tests/local.py', 'desktop-wpf/Workshop.csproj'):
            path = self.root / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b'private')
        exported = self.cli(self.root, '--export-core', self.out)
        self.assertEqual({p.relative_to(self.out).as_posix() for p in self.out.rglob('*')},
                         {'core', 'core/openai_efforts.json', 'requirements.lock.txt',
                          *('core/' + name for name in builds.REQUIRED_CORE)})
        self.assertEqual(exported, self.cli(self.root, '--core-only'))
        self.assertEqual(exported, self.cli(self.out))
        self.assertEqual(exported, original)
        (self.out / 'requirements.lock.txt').unlink()
        self.assertEqual(exported, self.cli(self.out))

    def test_default_cli_refuses_a_missing_required_module(self):
        (self.root / 'core/desktop_drafts.py').unlink()
        result = subprocess.run([sys.executable, '-I', '-S', self.root / 'core/build_identity.py'],
                                capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b'')
        self.assertIn(b'FileNotFoundError', result.stderr)
        self.assertIn(b'desktop_drafts.py', result.stderr)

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
        missing = [(name, None, FileNotFoundError)
                   for name in (*builds.REQUIRED_CORE, 'openai_efforts.json')]
        damaged = [('server.py', b'   ', ValueError), ('store.py', b'if :', SyntaxError),
                   ('openai_efforts.json', b'{', ValueError), ('openai_efforts.json', b'{}', ValueError)]
        for name, bad, error in missing + damaged:
            with self.subTest(name=name, content=bad):
                path = self.root / 'core' / name
                original = path.read_bytes()
                if bad is None:
                    path.unlink()
                else:
                    path.write_bytes(bad)
                with self.assertRaises(error):
                    builds.build_core(self.root)
                with self.assertRaises(error):
                    builds.build(self.root)
                with self.assertRaises(error):
                    builds.export_core(self.root, self.out)
                self.assertFalse(self.out.exists())
                path.write_bytes(original)
