"""Manage the local llama-server instances selected by the translation presets."""
import json
import subprocess
import threading
import time
import urllib.error
import urllib.request

PROFILES = {
    'galtransl': (18081, 'galtransl', 'galtransl-4b-q6.gguf', 8192),
    'sakura': (8080, 'sakura-14b-v2-nvfp4-fp8attn-q8embd.gguf', 'sakura-14b-nvfp4.gguf', 4096),
}
_lock = threading.Lock()
_children = {}


def migrate_profile(config):
    """Keep saved GalTransl work resumable with the exact existing Q6 weights."""
    if (config.get('backend')=='chat' and config.get('output_mode')=='galtransl' and
            config.get('model')=='epub-galtransl-test:q6' and
            config.get('base_url','').rstrip('/') in (
                'http://127.0.0.1:11434/v1', 'http://localhost:11434/v1')):
        return dict(config, model='galtransl', base_url='http://127.0.0.1:18081/v1', local_only=True)
    return config


def ensure(root, config):
    from providers import NoRedirect, ProviderError
    mode = config.get('output_mode')
    if mode not in PROFILES or not config.get('local_only') or config.get('backend') != 'chat':
        return
    port, model, filename, context = PROFILES[mode]
    address = f'http://127.0.0.1:{port}'
    if config.get('base_url', '').rstrip('/') != address+'/v1' or config.get('model') != model:
        return
    opener = urllib.request.build_opener(NoRedirect(), urllib.request.ProxyHandler({}))

    def ready():
        try:
            with opener.open(address+'/health', timeout=1) as response:
                loaded = json.load(response).get('status') == 'ok'
            if not loaded:
                return False
            with opener.open(address+'/v1/models', timeout=1) as response:
                if model not in {row['id'] for row in json.load(response)['data']}:
                    raise ProviderError(f'{port} 的服務模型與 {model} 不相符')
            return True
        except urllib.error.HTTPError as error:
            if error.code != 503:
                raise ProviderError(f'無法驗證 {port} 的 llama-server') from None
            return False
        except urllib.error.URLError:
            return None

    with _lock:
        state = ready()
        if state is True:
            return
        process = _children.get(mode)
        if state is None and (process is None or process.poll() is not None):
            model_path = root.parent/'local-inference/models'/filename
            engine = root.parent/'sakura-nvfp4-work/llama-cpp/llama-server.exe'
            if not model_path.is_file() or not engine.is_file():
                raise ProviderError(f'找不到 {model} 的現有權重或 llama-server')
            log = root/'.runtime'/f'llama-{mode}.log'
            args = [str(engine), '-m', str(model_path), '--alias', model, '--host', '127.0.0.1',
                    '--port', str(port), '-ngl', 'auto', '-c', str(context), '--parallel', '1']
            if mode == 'sakura':
                args.extend(['--flash-attn', 'on', '--cache-type-k', 'q8_0', '--cache-type-v', 'q8_0'])
            with log.open('wb') as file:
                process = _children[mode] = subprocess.Popen(args, cwd=engine.parent, stdout=file,
                    stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        deadline = time.monotonic()+90
        while time.monotonic() < deadline and (process is None or process.poll() is None):
            if ready():
                return
            time.sleep(.3)
        raise ProviderError(f'{model} 尚未載入，請查看 .runtime/llama-{mode}.log')


def stop():
    with _lock:
        for child in _children.values():
            if child.poll() is None:
                child.terminate()
