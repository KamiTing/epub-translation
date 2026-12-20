"""Own one library for a core process, before creating any Store or recovery job."""
import json
import os
import re
import socket
import sys
import threading

import build_identity
import library_lock


class StartupError(RuntimeError):
    def __init__(self, code, message, next_action):
        super().__init__(message)
        self.code = code
        self.next_action = next_action


def _incompatible():
    return StartupError('incompatible_api', '桌面與核心的通訊或書庫版本不符，請核對版本。', 'check_version')


def report_failure(exc):
    # The parent must not display stderr, a data path or arbitrary exception text.
    if isinstance(exc, library_lock.LibraryBusy):
        reason = StartupError('library_busy', '書庫使用中。請先關閉使用此書庫的程式。', 'close_other')
    elif isinstance(exc, library_lock.LibraryLockError):
        reason = StartupError('library_unavailable', '無法取得書庫使用權，請檢查資料夾與權限。', 'check_library')
    elif isinstance(exc, StartupError):
        reason = exc
    else:
        reason = StartupError('startup_failed', '核心無法啟動，請檢查程式檔案及書庫版本。', 'check_installation')
    print(json.dumps(dict(status='error', error_code=reason.code, error=str(reason),
                          next_action=reason.next_action, resend=False)), flush=True)


def _identity(root, env, api_version, library_version):
    host = env.get('EPUB_DESKTOP_HOST', 'standalone')
    version = env.get('EPUB_DESKTOP_VERSION')
    if host not in ('standalone', 'electron', 'native'):
        raise _incompatible()
    if host != 'standalone':
        if not version or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+(?:[-+][a-zA-Z0-9.-]+)?',version):
            raise _incompatible()
        if not all(key in env for key in ('EPUB_DESKTOP_API','EPUB_DESKTOP_LIBRARY')):
            raise _incompatible()
    elif version is not None:
        raise _incompatible()
    if (env.get('EPUB_DESKTOP_API', str(api_version)) != str(api_version)
            or env.get('EPUB_DESKTOP_LIBRARY', str(library_version)) != str(library_version)):
        raise _incompatible()
    if env.get('EPUB_DESKTOP_WATCH') not in (None, 'stdin'):
        raise _incompatible()
    build = build_identity.build_core(root) if host == 'native' else build_identity.build(root)
    if host == 'electron' and (version != build['desktop_version'] or version != build['core_version']):
        raise _incompatible()
    return build, host, version


class Session:
    def __init__(self, root, data, *, api_version, library_version, serve, env=None):
        env = os.environ if env is None else env
        self.build, self.host, self.version = _identity(root, env, api_version, library_version)
        self.watch_parent = serve and env.get('EPUB_DESKTOP_WATCH') == 'stdin'
        if self.watch_parent and (sys.stdin is None or sys.stdin.isatty()):
            raise _incompatible()
        self.listener = None
        self.lock = None
        try:
            # Reserve a loopback port before attempting migrations. No listener
            # or recovery worker is started by a second, unsuccessful host.
            if serve:
                self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                self.listener.bind(('127.0.0.1',0))
            self.lock = library_lock.acquire(data)
        except BaseException:
            self.close()
            raise

    def close(self):
        try:
            if self.listener is not None:
                self.listener.close()
        finally:
            if self.lock is not None:
                self.lock.close()

    def ready(self, runner, description, token):
        # Called only once uvicorn has both initialized the app and started listening.
        if self.watch_parent:
            def watch(fd):
                try:
                    while os.read(fd, 1024):
                        pass
                except OSError:
                    pass
                runner.should_exit = True
            threading.Thread(target=watch, args=(sys.stdin.fileno(),),
                             name='desktop-lifetime', daemon=True).start()
        print(json.dumps(dict(description, status='ready', port=self.listener.getsockname()[1],
                              token=token)), flush=True)
