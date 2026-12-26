"""Run a GUI acceptance command on a new, non-interactive Windows desktop.

python -I -B -X utf8 private_desktop.py -- pwsh -NoProfile -File tests/preview.ps1 ...
The desktop is never made active. Child scripts must still close their own GUI.
"""
import ctypes
from ctypes import wintypes as wt
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid


class Startup(ctypes.Structure):
    _fields_ = [('size', wt.DWORD), ('reserved', wt.LPWSTR), ('desktop', wt.LPWSTR),
                ('title', wt.LPWSTR), ('fields', wt.DWORD * 8), ('show', wt.WORD),
                ('reserve', wt.WORD), ('reserved2', wt.LPVOID), ('stdin', wt.HANDLE),
                ('stdout', wt.HANDLE), ('stderr', wt.HANDLE)]


class Child(ctypes.Structure):
    _fields_ = [('process', wt.HANDLE), ('thread', wt.HANDLE), ('pid', wt.DWORD), ('tid', wt.DWORD)]


def api(dll, name, restype, *args):
    fn = getattr(ctypes.WinDLL(dll, use_last_error=True), name)
    fn.restype = restype
    fn.argtypes = args
    return fn


def require(ok):
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())
    return ok


def run(name, log, command):
    current = api('kernel32', 'GetCurrentThreadId', wt.DWORD)
    desktop = api('user32', 'GetThreadDesktop', wt.HANDLE, wt.DWORD)
    info = api('user32', 'GetUserObjectInformationW', wt.BOOL, wt.HANDLE, ctypes.c_int, wt.LPVOID,
               wt.DWORD, ctypes.POINTER(wt.DWORD))
    buffer = ctypes.create_unicode_buffer(128)
    require(info(desktop(current()), 2, buffer, ctypes.sizeof(buffer), ctypes.byref(wt.DWORD())))
    if not name.startswith('Workshop-') or buffer.value != name:
        raise RuntimeError('Not on the private desktop')
    with open(log, 'xb') as stream:
        stream.write(b'Private desktop verified.\n')
        stream.flush()
        return subprocess.run(command, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
                              creationflags=subprocess.CREATE_NO_WINDOW).returncode


def private(command):
    create = api('user32', 'CreateDesktopW', wt.HANDLE, wt.LPCWSTR, wt.LPCWSTR, wt.LPVOID, wt.DWORD,
                 wt.DWORD, wt.LPVOID)
    close = api('user32', 'CloseDesktop', wt.BOOL, wt.HANDLE)
    start = api('kernel32', 'CreateProcessW', wt.BOOL, wt.LPCWSTR, wt.LPWSTR, wt.LPVOID, wt.LPVOID,
                wt.BOOL, wt.DWORD, wt.LPVOID, wt.LPCWSTR, ctypes.POINTER(Startup), ctypes.POINTER(Child))
    release = api('kernel32', 'CloseHandle', wt.BOOL, wt.HANDLE)
    wait = api('kernel32', 'WaitForSingleObject', wt.DWORD, wt.HANDLE, wt.DWORD)
    code = api('kernel32', 'GetExitCodeProcess', wt.BOOL, wt.HANDLE, ctypes.POINTER(wt.DWORD))
    name = 'Workshop-' + uuid.uuid4().hex
    # Read/write objects and create windows/menus. No permission to switch desktops.
    handle = require(create(name, None, None, 0, 0x87, None))
    try:
        with tempfile.TemporaryDirectory(prefix='private-desktop-') as folder:
            log = Path(folder) / 'check.log'
            args = [sys.executable, '-I', '-B', '-X', 'utf8', str(Path(__file__).resolve()),
                    '--child', name, str(log), *command]
            line = ctypes.create_unicode_buffer(subprocess.list2cmdline(args))
            startup = Startup(size=ctypes.sizeof(Startup), desktop=name)
            child = Child()
            require(start(sys.executable, line, None, None, False, subprocess.CREATE_NO_WINDOW,
                          None, None, ctypes.byref(startup), ctypes.byref(child)))
            release(child.thread)
            try:
                result = wt.DWORD()
                require(wait(child.process, 0xffffffff) == 0)
                require(code(child.process, ctypes.byref(result)))
                if not log.exists():
                    raise RuntimeError('Private desktop unavailable; GUI command was not run')
                sys.stdout.buffer.write(log.read_bytes())
                return result.value
            finally:
                release(child.process)
    finally:
        close(handle)


if __name__ == '__main__':
    if sys.argv[1:2] == ['--child']:
        sys.exit(run(sys.argv[2], sys.argv[3], sys.argv[4:]))
    if sys.argv[1:2] != ['--'] or len(sys.argv) < 3:
        sys.exit(__doc__)
    sys.exit(private(sys.argv[2:]))
