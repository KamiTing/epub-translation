"""Windows llama.cpp presets. Never accept a model file or executable from the UI."""
import subprocess

PROFILES = {
    'breeze': (18082, 'breeze2-8b-q4', 'Llama-Breeze2-8B-Instruct-Text.i1-Q4_K_M.gguf', 4096),
    'galtransl': (18081, 'galtransl', 'galtransl-4b-q6.gguf', 8192),
    'sakura': (8080, 'sakura-14b-v2-nvfp4-fp8attn-q8embd.gguf', 'sakura-14b-nvfp4.gguf', 4096),
}


def migrate_profile(config):
    """Preserve the pre-0.24 migration only for the original, untagged Q6 profile."""
    if ('protocol' not in config and config.get('backend')=='chat' and config.get('output_mode')=='galtransl' and
            config.get('model')=='epub-galtransl-test:q6' and
            config.get('base_url','').rstrip('/') in (
                'http://127.0.0.1:11434/v1', 'http://localhost:11434/v1')):
        return dict(config, model='galtransl', base_url='http://127.0.0.1:18081/v1', local_only=True)
    return config


def launch(root, mode, env):
    from providers import ProviderError
    port, model, filename, context = PROFILES[mode]
    model_path = root.parent/'local-inference/models'/filename
    if mode=='breeze' and not model_path.is_file():
        model_path=root.parent/'sakura-nvfp4-work/s2tw_bench/models'/filename
    engine = root.parent/'sakura-nvfp4-work/llama-cpp/llama-server.exe'
    if not model_path.is_file() or not engine.is_file():
        raise ProviderError(f'找不到 {model} 的現有權重或 llama-server，未下載模型。')
    log = root/'.runtime'/f'llama-{mode}.log'
    args = [str(engine), '-m', str(model_path), '--alias', model, '--host', '127.0.0.1',
            '--port', str(port), '-ngl', 'auto', '-c', str(context), '--parallel', '1']
    if mode == 'sakura':
        args.extend(['--flash-attn', 'on', '--cache-type-k', 'q8_0', '--cache-type-v', 'q8_0'])
    with log.open('wb') as file:
        return subprocess.Popen(args, cwd=engine.parent, stdout=file, env=env,
            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
