"""Transport, prompt and output are independent of the TCP port on new profiles."""
import re
from urllib.parse import urlsplit

ROLES = ('translation', 'understanding', 'audit', 'reference')
PROTOCOLS = {
    'codex': ('codex_mcp',), 'external': ('external_mcp',),
    'antigravity': ('antigravity_acp',), 'convert': ('local_text',),
    'chat': ('openai_chat', 'ollama_chat', 'ollama_generate', 'llama_completion', 'basalt_chat'),
    'responses': ('openai_responses',)
}
LOCAL = ('llama_completion', 'basalt_chat', 'ollama_chat', 'ollama_generate')
LOOPBACK = ('localhost', '127.0.0.1', '::1')
FIELDS = ('profile_role', 'protocol', 'prompt_template', 'output_contract', 'recheck_effort')
EFFORT = re.compile(r'[A-Za-z0-9_-]{1,100}')


def local_url(config):
    value = urlsplit(config.get('base_url', ''))
    if (value.scheme != 'http' or value.hostname not in LOOPBACK or not value.port
            or value.path.rstrip('/') != '/v1' or value.username is not None
            or value.password is not None or value.query or value.fragment):
        raise ValueError('本機服務需指定 http://127.0.0.1:連接埠/v1，不得包含帳密或查詢參數。')
    return value


def protocol(config):
    """Read pre-0.24 snapshots without adding fields to their saved identity."""
    if 'protocol' in config:
        return config['protocol']
    backend = config.get('backend')
    if backend != 'chat':
        return PROTOCOLS.get(backend, ('',))[0]
    base = config.get('base_url', '').rstrip('/')
    url = urlsplit(base)
    old_ollama = (url.scheme == 'http' and url.hostname in LOOPBACK
                  and url.port == 11434 and url.path.rstrip('/') == '/v1')
    if config.get('output_mode') in ('galtransl', 'sakura'):
        return 'ollama_generate' if old_ollama else 'llama_completion'
    if old_ollama and config.get('output_mode') == 'structured':
        return 'ollama_chat'
    if (base == 'http://127.0.0.1:11441/v1' and config.get('model') == 'qwen4-mtp:128k'
            and config.get('local_only') is True):
        return 'basalt_chat'
    return 'openai_chat'


def describe(role, config):
    mode = config.get('output_mode', 'legacy')
    if config.get('backend') == 'convert':
        template, contract = 'local_text', 'text'
    elif role == 'reference':
        template, contract = 'reference', 'schema'
    elif role != 'translation':
        template, contract = 'review', 'schema' if mode == 'structured' else 'json'
    else:
        template = {'galtransl': 'galtransl', 'sakura': 'sakura_v2'}.get(mode, 'draft')
        contract = {'structured': 'schema', 'legacy': 'json'}.get(mode, 'lines')
    return dict(profile_role=role, protocol=protocol(config), prompt_template=template, output_contract=contract)


def validate(role, config, *, job=False):
    if role not in ROLES:
        raise ValueError('未知的模型角色。')
    if job and (role == 'reference' or config.get('profile_role') == 'reference'):
        raise ValueError('參考譯本提取只開放本機設定與測試，不可作為翻譯工作。')
    backend = config.get('backend')
    mode = config.get('output_mode', 'legacy')
    explicit = any(k in config for k in FIELDS[:4])
    if not explicit and role != 'reference':
        return
    expected = describe(role, config)
    if any(config.get(k) != v for k, v in expected.items()):
        raise ValueError('角色、協定、提示模板與輸出契約不符，請重新確認模型設定。')
    transport = expected['protocol']
    if transport not in PROTOCOLS.get(backend, ()):
        raise ValueError('通訊協定與後端不相容。')
    if transport in LOCAL:
        local_url(config)
        if config.get('local_only') is not True:
            raise ValueError('本機專用轉接必須啟用僅本機端點。')
    if backend in ('chat', 'responses'):
        from session_schema import endpoint
        endpoint(config.get('base_url'))
        url = urlsplit(config['base_url'])
        if not url.hostname or url.query or (url.hostname not in LOOPBACK and
                                             (config.get('local_only') or url.scheme != 'https')):
            raise ValueError('請確認服務網址與本機限制，遠端必須使用 HTTPS。')
    elif backend != 'convert' and config.get('local_only'):
        raise ValueError('僅本機模式禁止遠端模型。')
    if (mode in ('sakura', 'galtransl')) != (transport in ('llama_completion', 'ollama_generate')):
        raise ValueError('日文專用模板必須明確選擇 llama.cpp 或 Ollama Generate。')
    if transport in ('basalt_chat', 'ollama_chat') and mode != 'structured':
        raise ValueError('此本機協定需使用結構化 JSON。')
    if role not in ('translation', 'reference') and (mode not in ('legacy','structured')
            or transport in LOCAL or backend == 'convert'):
        raise ValueError('請為長篇或審核選擇支援 JSON 的服務。')
    if role == 'reference' and (transport != 'basalt_chat' or config.get('model') != 'qwen4-mtp:128k'
            or config.get('api_key') or config.get('reasoning_effort', 'auto') not in ('auto','off','on')):
        raise ValueError('參考譯本提取僅支援本機 Basalt Qwen4 結構化輸出。')
    if role != 'understanding' and 'recheck_effort' in config:
        raise ValueError('複查推理設定僅屬於長篇理解。')
    for k in ('reasoning_effort','recheck_effort'):
        if k in config and (not isinstance(config[k], str) or not EFFORT.fullmatch(config[k])):
            raise ValueError('思考程度設定格式無效。')
        if role != 'reference' and backend not in ('codex','antigravity') and config.get(k, 'auto') != 'auto':
            raise ValueError('目前服務沒有可驗證的推理強度，請改用自動。')


def validate_job(config):
    role = config.get('profile_role', 'translation')
    validate(role, config, job=True)
    if config.get('task') == 'extract_reference':
        raise ValueError('參考譯本提取尚未開放。')


def ollama_schema(config):
    return (config.get('backend') == 'chat' and config.get('output_mode') == 'structured'
            and protocol(config) == 'ollama_chat')
