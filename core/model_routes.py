"""Transport, prompt and output are independent of the TCP port on new profiles."""
import re
from urllib.parse import urlsplit

import native_api
import openai_efforts

ROLES = ('translation', 'understanding', 'audit', 'reference')
PROTOCOLS = {
    'codex': ('codex_mcp',), 'external': ('external_mcp',),
    'antigravity': ('antigravity_acp',), 'convert': ('local_text',),
    'chat': ('openai_chat', 'ollama_chat', 'ollama_generate', 'llama_completion', 'basalt_chat'),
    'responses': ('openai_responses',),
    **{backend: (name,) for backend, name in native_api.PROTOCOLS.items()}
}
NATIVE_BACKENDS = tuple(native_api.BASES)
API_BACKENDS = ('chat', 'responses', *NATIVE_BACKENDS)
MODEL_BACKENDS = ('codex', 'external', 'antigravity', *API_BACKENDS)
LOCAL = ('llama_completion', 'basalt_chat', 'ollama_chat', 'ollama_generate')
LOOPBACK = ('localhost', '127.0.0.1', '::1')
FIELDS = ('profile_role', 'protocol', 'prompt_template', 'output_contract', 'recheck_effort', 'service_kind')
EFFORT = re.compile(r'[A-Za-z0-9_-]{1,100}')


def local_url(config):
    value = urlsplit(config.get('base_url', ''))
    if (value.scheme != 'http' or value.hostname not in LOOPBACK or not value.port
            or value.path.rstrip('/') != '/v1' or value.username is not None
            or value.password is not None or value.query or value.fragment):
        raise ValueError('本機服務需指定 http://127.0.0.1:連接埠/v1，不得包含帳密或查詢參數。')
    return value


def protocol(config, role=None):
    """Read pre-0.24 snapshots without adding fields to their saved identity."""
    if 'protocol' in config:
        return config['protocol']
    backend = config.get('backend')
    # Untagged long/review jobs always used the compatible HTTP endpoint,
    # even if a local draft adapter was available on that same port.
    role = role or config.get('profile_role')
    if backend == 'chat' and (role in ('understanding','audit') or
            config.get('task') in ('review_chapters','understand_chapters')):
        return 'openai_chat'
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


def service_kind(config, role=None):
    # A queue/ownership identity is not an output format. Old immutable
    # snapshots infer it only from their actual historical transport.
    if 'service_kind' in config:
        return config['service_kind']
    return {'basalt_chat':'basalt','llama_completion':'llama_cpp'}.get(protocol(config,role))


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
    return dict(profile_role=role, protocol=protocol(config,role), prompt_template=template, output_contract=contract)


def attach_api_key(config, secret):
    """Attach a transient credential only after selecting the effective profile."""
    backend = config.get('backend')
    if backend not in API_BACKENDS or not isinstance(secret, str) or not secret:
        raise ValueError('只有本次使用的 API 角色可帶入暫用金鑰')
    if backend in NATIVE_BACKENDS:
        native_api.validate(config, require_model=True)
        native_api.headers(backend, secret)
    config['api_key'] = secret


def validate(role, config, *, job=False):
    if role not in ROLES:
        raise ValueError('未知的模型角色。')
    if job and (role == 'reference' or config.get('profile_role') == 'reference'):
        raise ValueError('參考譯本提取須從系列的「來源與對照」啟動，不可作為翻譯工作。')
    backend = config.get('backend')
    mode = config.get('output_mode', 'legacy')
    explicit = any(k in config for k in FIELDS[:4]) or 'service_kind' in config
    # Older profiles may not carry protocol metadata. Validate official
    # settings on these too, before creating a job or accepting a resume.
    official = openai_efforts.official(config)
    if official:
        openai_efforts.validate(config)
    if (official or explicit) and role != 'understanding' and 'recheck_effort' in config:
        raise ValueError('複查推理設定僅屬於長篇理解。')
    # Native APIs have no untagged historical snapshots. Always verify the
    # role and wire contract, including before a key is available.
    if not explicit and role != 'reference' and backend not in NATIVE_BACKENDS:
        return
    expected = describe(role, config)
    if any(config.get(k) != v for k, v in expected.items()):
        raise ValueError('角色、協定、提示模板與輸出契約不符，請重新確認模型設定。')
    transport = expected['protocol']
    if transport not in PROTOCOLS.get(backend, ()):
        raise ValueError('通訊協定與後端不相容。')
    service=service_kind(config,role)
    if 'service_kind' in config and (
            service not in ('basalt','llama_cpp') or
            service=='basalt' and transport!='basalt_chat' or
            service=='llama_cpp' and transport not in ('llama_completion','openai_chat')):
        raise ValueError('服務身分與通訊協定不符，請重新選擇服務。')
    if transport in LOCAL or service:
        local_url(config)
        if config.get('local_only') is not True:
            raise ValueError('本機專用轉接必須啟用僅本機端點。')
    if backend in NATIVE_BACKENDS:
        native_api.validate(config, require_model=job)
        if mode not in ('legacy', 'structured', 'plain'):
            raise ValueError('原生 API 僅支援一般 JSON、結構化 JSON 或初譯純文字。')
    elif backend in ('chat', 'responses'):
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
    if transport=='basalt_chat' and mode not in ('legacy','plain','structured'):
        raise ValueError('Basalt 初譯僅支援一般 JSON、結構化 JSON 或純文字。')
    if (transport=='ollama_chat' or role=='reference') and mode != 'structured':
        raise ValueError('此本機協定需使用結構化 JSON。')
    if role not in ('translation', 'reference') and (mode not in ('legacy','structured')
            or transport in LOCAL or service or backend == 'convert'):
        raise ValueError('請為長篇或審核選擇支援 JSON 的服務。')
    if role == 'reference' and (transport != 'basalt_chat' or config.get('model') != 'qwen4-mtp:128k'
            or config.get('api_key') or config.get('reasoning_effort', 'auto') not in ('auto','off','on')):
        raise ValueError('參考譯本提取僅支援本機 Basalt Qwen4 結構化輸出。')
    for k in ('reasoning_effort','recheck_effort'):
        if k in config and (not isinstance(config[k], str) or not EFFORT.fullmatch(config[k])):
            raise ValueError('思考程度設定格式無效。')
        if not official and role != 'reference' and backend not in ('codex','antigravity') and config.get(k, 'auto') != 'auto':
            raise ValueError('目前服務沒有可驗證的推理強度，請改用自動。')


def validate_job(config):
    role = config.get('profile_role', 'translation')
    validate(role, config, job=True)
    if config.get('task') == 'extract_reference':
        raise ValueError('請從系列的「來源與對照」開始參考提取。')


def ollama_schema(config):
    return (config.get('backend') == 'chat' and config.get('output_mode') == 'structured'
            and protocol(config) == 'ollama_chat')
