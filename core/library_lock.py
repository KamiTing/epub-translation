"""Exclusive ownership of a local library directory, before Store startup."""
import os
from pathlib import Path


class LibraryLockError(RuntimeError):
    """The library could not be locked safely."""


class LibraryBusy(LibraryLockError):
    """Another owner holds the lock."""


if os.name == 'nt':
    import ctypes
    from ctypes import wintypes
    import msvcrt

    # LockFile is nonblocking and permits locking beyond EOF. Keep even a new
    # lock file empty. The CRT maps several unrelated failures to EACCES, so
    # use the native error to distinguish contention from configuration errors.
    _lock_file = ctypes.WinDLL('kernel32', use_last_error=True).LockFile
    _lock_file.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                           wintypes.DWORD, wintypes.DWORD]
    _lock_file.restype = wintypes.BOOL
    _ERROR_LOCK_VIOLATION = 33

    def _try_lock(fd):
        if _lock_file(msvcrt.get_osfhandle(fd), 0, 0, 1, 0):
            return True
        error = ctypes.get_last_error()
        if error == _ERROR_LOCK_VIOLATION:
            return False
        raise ctypes.WinError(error)

else:
    import fcntl
    import weakref

    def _try_lock(fd):
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True

    # Python opens non-inheritable descriptors, but a fork without exec would
    # still share the open file description and prolong ownership.
    _owners = weakref.WeakSet()

    def _after_fork():
        for owner in list(_owners):
            owner.close()

    os.register_at_fork(after_in_child=_after_fork)


class LibraryLock:
    def __init__(self, stream):
        self._stream = stream
        if os.name != 'nt':
            _owners.add(self)

    def close(self):
        # Closing releases the OS lock even on process death. Never unlink:
        # competing opens must always refer to the same file.
        self._stream.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def acquire(path: str | os.PathLike) -> LibraryLock:
    """Claim the library without opening its database or waiting on a peer."""
    directory = Path(path)
    try:
        if not directory.is_dir():
            directory.mkdir(parents=True, exist_ok=True)
        stream = (directory / '.library.lock').open('a+b', buffering=0)
        try:
            owner = LibraryLock(stream)
            if not _try_lock(stream.fileno()):
                raise LibraryBusy('書庫正在使用中，請先關閉使用這個書庫的譯本工房。')
            return owner
        except BaseException:
            stream.close()
            raise
    except (OSError, ValueError) as exc:
        raise LibraryLockError('無法鎖定書庫，請檢查書庫路徑和存取權限。') from exc
