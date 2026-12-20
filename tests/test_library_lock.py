"""PRE-04 ownership checks. No Store import, server, or real library."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

CORE = Path(__file__).resolve().parents[1] / 'core'
sys.path.insert(0, str(CORE))
import library_lock


class LibraryLockTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=CORE.parent, prefix='.epub-lock-test-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.library = self.root / '書庫 A'

    def test_alias_conflicts_but_other_directory_is_independent(self):
        other = self.root / 'other'
        with library_lock.acquire(self.library) as owner, library_lock.acquire(other):
            self.assertFalse(os.get_inheritable(owner._stream.fileno()))
            alias = other / '..' / self.library.name
            with self.assertRaises(library_lock.LibraryBusy):
                library_lock.acquire(alias)
            with self.assertRaises(library_lock.LibraryBusy):
                library_lock.acquire(self.library)
        with library_lock.acquire(self.library):
            owner.close()  # A repeated close must not release the next owner.
            with self.assertRaises(library_lock.LibraryBusy):
                library_lock.acquire(self.library)

    def test_physical_alias_uses_the_same_lock(self):
        with library_lock.acquire(self.library):
            if os.name == 'nt':
                alias = self.root / self.library.name.lower()
                if not alias.exists():
                    self.skipTest('case-sensitive directory')
            else:
                alias = self.root / 'link'
                alias.symlink_to(self.library, target_is_directory=True)
            self.assertTrue(alias.samefile(self.library))
            with self.assertRaises(library_lock.LibraryBusy):
                library_lock.acquire(alias)

    def test_no_data_or_credentials_written_and_marker_is_reused(self):
        with library_lock.acquire(self.library):
            marker, = self.library.iterdir()
            before = marker.stat()
            self.assertEqual(before.st_size, 0)
        marker.write_bytes(b'old marker')
        database = self.library / 'library.sqlite'
        database.write_bytes(b'untouched')
        with self.assertRaisesRegex(RuntimeError, 'failed startup'):
            with library_lock.acquire(self.library):
                raise RuntimeError('failed startup')
        with library_lock.acquire(self.library):
            self.assertEqual(before.st_ino, marker.stat().st_ino)
        self.assertEqual(marker.read_bytes(), b'old marker')
        self.assertEqual(database.read_bytes(), b'untouched')

    def test_another_process_is_denied_and_abrupt_exit_releases(self):
        probe = """
import os, sys, library_lock
try:
    owner = library_lock.acquire(sys.argv[1])
except library_lock.LibraryBusy:
    sys.exit(20)
os._exit(21)
"""
        def run_child():
            return subprocess.run(
                [sys.executable, '-B', '-c', probe, str(self.library)],
                cwd=CORE, timeout=10,
            ).returncode

        with library_lock.acquire(self.library):
            marker, = self.library.iterdir()
            before = marker.stat()
            self.assertEqual(run_child(), 20)
            self.assertEqual(before.st_mtime_ns, marker.stat().st_mtime_ns)
            self.assertEqual(list(self.library.iterdir()), [marker])
        self.assertEqual(run_child(), 21)
        with library_lock.acquire(self.library):
            self.assertEqual(run_child(), 20)

    def test_open_error_and_lock_error_are_not_contention(self):
        self.library.touch()
        with self.assertRaises(library_lock.LibraryLockError) as error:
            library_lock.acquire(self.library)
        self.assertNotIsInstance(error.exception, library_lock.LibraryBusy)
        with patch.object(library_lock, '_try_lock', side_effect=PermissionError('denied')):
            with self.assertRaises(library_lock.LibraryLockError) as error:
                library_lock.acquire(self.root)
            self.assertNotIsInstance(error.exception, library_lock.LibraryBusy)
            self.assertIsInstance(error.exception.__cause__, PermissionError)
        with library_lock.acquire(self.root):
            pass

    @unittest.skipUnless(os.name == 'nt', 'requires Windows LockFile')
    def test_windows_access_denied_is_not_a_lock_conflict(self):
        import ctypes

        def denied(*args):
            ctypes.set_last_error(5)  # ERROR_ACCESS_DENIED
            return False

        with patch.object(library_lock, '_lock_file', denied):
            with self.assertRaises(library_lock.LibraryLockError) as error:
                library_lock.acquire(self.library)
        self.assertNotIsInstance(error.exception, library_lock.LibraryBusy)
        self.assertEqual(error.exception.__cause__.winerror, 5)

    @unittest.skipUnless(hasattr(os, 'fork'), 'requires fork')
    def test_fork_child_drops_descriptor_without_unlocking_parent(self):
        with library_lock.acquire(self.library) as owner:
            pid = os.fork()
            if not pid:
                os._exit(0 if owner._stream.closed else 1)
            self.assertEqual(os.waitpid(pid, 0)[1], 0)
            with self.assertRaises(library_lock.LibraryBusy):
                library_lock.acquire(self.library)


if __name__ == '__main__':
    unittest.main()
