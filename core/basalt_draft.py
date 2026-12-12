"""Dedicated local Basalt service for the EPUB initial-translation preset."""
import json
import os
from pathlib import Path
import subprocess
import threading
import time
import urllib.error
import urllib.request

BASE = 'http://127.0.0.1:11441/v1'
MODEL = 'qwen4-mtp:128k'
CONTEXT = 32768
OUTPUT_LIMIT = 2048
_lock = threading.Lock()
_process = None


def selected(config):
    return (config.get('backend') == 'chat' and
            config.get('base_url', '').rstrip('/') == BASE and
            config.get('model') == MODEL and config.get('local_only') is True)


def ensure(root):
    from providers import ProviderError
    global _process
    with _lock:
        health = _health()
        if health is not None and (health.get('service') != 'basalt' or health.get('model') not in (None, MODEL)):
            raise ProviderError('11441 的現有服務與 Basalt Qwen4 初譯設定不相符')
        if health is not None and health.get('loaded') is True:
            return
        if health is not None:
            return _wait_ready()
        if _process is None or _process.poll() is not None:
            install = Path('C:/Qwen/work/basalt')
            release = install / 'v0.7.1/basalt-v0.7.1-windows-x64'
            python = install / '.venv312/Scripts/python.exe'
            engine = release / 'bin/basalt.exe'
            config = install / 'basalt_128k_mtp.json'
            if not all(path.is_file() for path in (python, engine, config)):
                raise ProviderError('找不到既有的 Basalt 0.7.1、Python 環境或 Qwen4 模型')
            runtime = root / '.runtime/basalt-draft'
            runtime.mkdir(parents=True, exist_ok=True)
            # Basalt writes counters before returning the HTTP result. Its
            # installation/config directory need not be writable by this app.
            args = [str(python), '-m', 'serve.server', '--engine-bin', str(engine),
                    '--config', str(config), '--totals-file', str((runtime / 'usage.totals.json').resolve())]
            env = dict(os.environ, USERPROFILE=str(runtime), PYTHONUNBUFFERED='1')
            with (runtime / 'server.log').open('wb') as log:
                _process = subprocess.Popen(args, cwd=release, env=env, stdin=subprocess.DEVNULL,
                                            stdout=log, stderr=subprocess.STDOUT,
                                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return _wait_ready()


def _health():
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(BASE[:-3]+'/health',timeout=1) as response:
            value=json.load(response)
            return value if isinstance(value,dict) else {}
    except urllib.error.HTTPError as error:
        return {'service':'basalt'} if error.code==503 else {}
    except OSError:
        return None
    except ValueError:
        return {}


def _wait_ready():
    from providers import ProviderError
    deadline=time.monotonic()+90
    while time.monotonic()<deadline and (_process is None or _process.poll() is None):
        health=_health() or {}
        if health.get('service')=='basalt' and health.get('model')==MODEL and health.get('loaded') is True:
            return
        time.sleep(.25)
    raise ProviderError('Basalt Qwen4 尚未載入。若由譯本工房啟動，可查看 .runtime/basalt-draft/server.log')


def stop():
    with _lock:
        if _process is not None and _process.poll() is None:
            _process.terminate()  # Basalt's engine lifeline cleans up its own child.
