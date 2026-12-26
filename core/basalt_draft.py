"""Fixed Windows Basalt install. Only local_services owns process lifetimes."""
import json
from pathlib import Path
from model_runtime import runtime_dir
import subprocess

BASE = 'http://127.0.0.1:11441/v1'
MODEL = 'qwen4-mtp:128k'
CONTEXT = 32768
OUTPUT_LIMIT = 2048


def selected(config):
    from model_routes import service_kind
    return (config.get('backend') == 'chat' and service_kind(config) == 'basalt'
            and config.get('profile_role') != 'reference' and config.get('local_only') is True)


def apply_policy(config, payload):
    if selected(config):
        payload.update(max_tokens=min(config.get('output_reserve_tokens',OUTPUT_LIMIT),OUTPUT_LIMIT),
                       enable_thinking=False,temperature=0.2)


def installation():
    from providers import ProviderError
    # Keep the original install when present. The second supported layout uses
    # the data drive. Validate the same loopback config and model on both.
    install = Path('C:/Qwen/work/basalt')
    if not install.is_dir():
        install = Path('D:/Qwen/work/basalt')
    release = install / 'v0.7.1/basalt-v0.7.1-windows-x64'
    python = install / '.venv312/Scripts/python.exe'
    engine = release / 'bin/basalt.exe'
    config = install / 'basalt_128k_mtp.json'
    if not all(path.is_file() for path in (python, engine, config)):
        raise ProviderError('找不到既有 Basalt 0.7.1、Python 環境或設定。未下載模型。')
    data = json.loads(config.read_text(encoding='utf-8-sig'))
    server, models = data['server'], data['models']
    if (server.get('host') != '127.0.0.1' or server.get('port') != 11441 or
            len(models) != 1 or models[0].get('alias') != MODEL or
            not Path(models[0]['model']).is_file()):
        raise ProviderError('Basalt 設定或權重與本機 Qwen4 預設不符，未啟動。')
    return release, python, engine, config


def launch(root, env):
    release, python, engine, config = installation()
    runtime = runtime_dir(root) / 'basalt-draft'
    runtime.mkdir(parents=True, exist_ok=True)
    args = [str(python), '-m', 'serve.server', '--engine-bin', str(engine),
            '--config', str(config), '--totals-file', str((runtime / 'usage.totals.json').resolve())]
    with (runtime / 'server.log').open('wb') as log:
        return subprocess.Popen(args, cwd=release,
            env=dict(env, USERPROFILE=str(runtime), PYTHONUNBUFFERED='1'),
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
