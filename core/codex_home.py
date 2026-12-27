"""Process-local Codex profiles. A book may select an identity, never a path."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import threading
import uuid


LEGACY = 'desktop-v0'
_lock = threading.Lock()
_missing = '找不到原本的工房 Codex 環境。請還原原環境再查回，未重新派送。'


def _redirected(path):
    if path.is_symlink():
        return True
    return os.name == 'nt' and path.exists() and bool(
        path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _directory():
    if os.name == 'nt':
        parent = Path(os.environ.get('LOCALAPPDATA', ''))
    else:
        parent = Path(os.environ.get('XDG_STATE_HOME') or Path.home()/'.local/state')
    if not parent.is_absolute():
        raise ValueError('找不到本機使用者資料夾，無法啟動獨立的 Codex。')
    home = parent/'譯本工房'/'Codex'
    paths = [home.parent, home, home/'sessions', home/'archived_sessions', home/'auth.json']
    shared = {Path.home()/'.codex'}
    shared.update(Path(os.environ[k]) for k in ('CODEX_HOME','CODEX_SQLITE_HOME') if os.environ.get(k))
    if (any(_redirected(p) for p in paths)
            or any(home.resolve().is_relative_to(p.resolve()) for p in shared)):
        raise ValueError('工房 Codex 目錄與其他環境衝突，已停止連線。')
    return home


def _identity(home, recovering):
    # Create once per installation profile, outside the application and all books.
    marker = home/'workshop-id'
    with _lock:
        if not recovering:
            home.mkdir(mode=0o700, parents=True, exist_ok=True)
            if not marker.exists():
                if any(home.iterdir()):
                    raise ValueError(_missing)
                try:
                    with marker.open('x', encoding='ascii') as file:
                        file.write(uuid.uuid4().hex)
                except FileExistsError:
                    pass
        if not marker.is_file() or _redirected(marker):
            raise ValueError(_missing)
        value = marker.read_text(encoding='ascii')
        if not re.fullmatch('[0-9a-f]{32}', value):
            raise ValueError(_missing)
        return 'workshop-v1-' + value


def environment(expected=None):
    env = {k:v for k,v in os.environ.items()
           if not k.upper().startswith(('OPENAI_', 'CODEX_', 'EPUB_'))}
    env['PYTHONIOENCODING'] = 'utf-8'
    if expected == LEGACY:
        for key in ('CODEX_HOME','CODEX_SQLITE_HOME'):
            if os.environ.get(key):
                env[key] = os.environ[key]
        return env, {}, LEGACY
    home = _directory()
    identity = _identity(home, expected is not None)
    if expected is not None and expected != identity:
        raise ValueError(_missing)
    # sqlite_home takes precedence over the environment, including project config.
    env.update(CODEX_HOME=str(home), CODEX_SQLITE_HOME=str(home))
    return env, {'sqlite_home': str(home), 'forced_login_method': 'chatgpt',
                 'cli_auth_credentials_store': 'file'}, identity


def verify_home(response, expected):
    actual = response.get('codexHome')
    if not isinstance(actual, str) or not Path(actual).is_absolute() or not Path(expected).samefile(actual):
        raise ValueError('Codex 未確認使用工房專用環境，已停止連線。請確認 CLI 版本。')


def subscription(response):
    return (response.get('account') or {}).get('type') == 'chatgpt'


def principal(response):
    account = response.get('account') or {}
    user = response.get('userId') or account.get('email')
    if not user or not subscription(response):
        raise ValueError('請在模型設定登入工房專用的 Codex 訂閱。')
    value = json.dumps([user,account.get('workspaceName')], ensure_ascii=False)
    return hashlib.sha256(value.encode()).hexdigest()
