"""Pure Gemini generateContent and Claude Messages codecs for the text adapters."""
import re
from urllib.parse import urlencode


BASES = {
    'gemini': 'https://generativelanguage.googleapis.com/v1beta',
    'anthropic': 'https://api.anthropic.com/v1',
}
PROTOCOLS = {'gemini': 'gemini_generate_content', 'anthropic': 'anthropic_messages'}
_MODEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}')
_KEY = re.compile(r'[A-Za-z0-9_+./=~-]{1,512}')
_NON_TEXT = re.compile(r'(?:^|[-_.])(image|imagen|tts|audio|live|embedding|veo|music|lyria|robotics|computer-use)(?:[-_.]|$)')


def _backend(backend):
    if not isinstance(backend, str) or backend not in BASES:
        raise ValueError('不支援的原生 API 服務。')
    return backend


def _model(backend, value):
    if not isinstance(value, str):
        return None
    if backend == 'gemini':
        value = value.removeprefix('models/')
    if _MODEL.fullmatch(value) and '..' not in value:
        return value
    return None


def validate(config, *, require_model=False):
    backend = _backend(config.get('backend') if isinstance(config, dict) else None)
    protocol = PROTOCOLS[backend]
    if config.get('protocol', protocol) != protocol or config.get('base_url') != BASES[backend]:
        raise ValueError('請使用原生 API 對應的通訊協定和官方網址。')
    if config.get('local_only') is not False:
        raise ValueError('使用原生 API 必須關閉僅本機模式。')
    model = config.get('model', '')
    if (require_model or model != '') and not _model(backend, model):
        raise ValueError('請選擇或輸入有效的原生 API 模型 ID。')


def headers(backend, key):
    _backend(backend)
    if not isinstance(key, str) or not _KEY.fullmatch(key):
        raise ValueError('請輸入有效的 API Key，不可含空白或控制字元。')
    if backend == 'gemini':
        return {'x-goog-api-key': key}
    return {'x-api-key': key, 'anthropic-version': '2023-06-01'}


def _messages(messages):
    if not isinstance(messages, list):
        raise ValueError('原生 API 需要文字訊息。')
    systems, turns = [], []
    for message in messages:
        if not isinstance(message, dict):
            raise ValueError('原生 API 訊息格式無效。')
        role, text = message.get('role'), message.get('content')
        if not isinstance(text, str) or not text.strip():
            raise ValueError('原生 API 僅支援非空文字訊息。')
        if role == 'system' and not turns:
            systems.append(text)
        elif role in ('user', 'assistant'):
            turns.append({'role': role, 'content': text})
        else:
            raise ValueError('原生 API 訊息角色或順序無效。')
    if not turns or turns[0]['role'] != 'user' or turns[-1]['role'] != 'user':
        raise ValueError('原生 API 對話須由使用者訊息開始及結束。')
    return '\n\n'.join(systems), turns


def _claude_schema(schema):
    # Claude disallows maxItems. draft_signals.parse still enforces both limits.
    result = dict(schema)
    if result.get('type') == 'array':
        result.pop('maxItems', None)
        if isinstance(result.get('items'), dict):
            result['items'] = _claude_schema(result['items'])
    if isinstance(result.get('properties'), dict):
        result['properties'] = {k: _claude_schema(v) if isinstance(v, dict) else v
                                for k, v in result['properties'].items()}
    return result


def prepare(config, payload):
    """Use only the configured model and text contract. Credentials are separate."""
    validate(config, require_model=True)
    backend = config['backend']
    model = _model(backend, config['model'])
    if not isinstance(payload, dict) or _model(backend, payload.get('model')) != model:
        raise ValueError('原生 API 請求與所選模型不符。')
    system, turns = _messages(payload.get('messages'))
    limit = payload.get('max_tokens', config.get('output_reserve_tokens', 4096))
    if type(limit) is not int or not 1 <= limit <= 16000000:
        raise ValueError('原生 API 輸出上限無效。')
    fmt = payload.get('response_format')
    schema = None
    if fmt is not None:
        if not isinstance(fmt, dict) or fmt.get('type') not in ('json_schema', 'json_object'):
            raise ValueError('原生 API 輸出格式無效。')
        if fmt['type'] == 'json_schema':
            spec = fmt.get('json_schema')
            if not isinstance(spec, dict) or not isinstance(spec.get('schema'), dict):
                raise ValueError('原生 API 結構化輸出缺少 JSON Schema。')
            schema = spec['schema']
    if backend == 'gemini':
        generation = {'maxOutputTokens': limit}
        if fmt is not None:
            generation['responseMimeType'] = 'application/json'
        if schema is not None:
            generation['responseJsonSchema'] = schema
        contents = [dict(role='model' if t['role'] == 'assistant' else 'user',
                         parts=[dict(text=t['content'])]) for t in turns]
        body = dict(contents=contents, generationConfig=generation)
        if system:
            body['systemInstruction'] = dict(parts=[dict(text=system)])
        return 'models/' + model + ':generateContent', body
    body = dict(model=model, max_tokens=limit, messages=turns)
    if system:
        body['system'] = system
    # Claude has no unconstrained json_object mode. Review and lookup prompts
    # already specify the expected JSON, which is parsed and checked locally.
    if schema is not None:
        body['output_config'] = dict(format=dict(type='json_schema', schema=_claude_schema(schema)))
    return 'messages', body


def _count(value):
    return value if type(value) is int and 0 <= value <= 2**53 else None


def _sum(*values):
    counts = [_count(v) for v in values]
    return _count(sum(counts)) if None not in counts else None


def _usage(backend, response):
    gemini = backend == 'gemini'
    raw = response.get('usageMetadata' if gemini else 'usage')
    if not isinstance(raw, dict):
        return None
    if gemini:
        # Gemini includes cached content in the prompt, but counts thinking separately.
        prompt = _count(raw.get('promptTokenCount'))
        cached = _count(raw.get('cachedContentTokenCount'))
        reasoning = _count(raw.get('thoughtsTokenCount'))
        output = _sum(raw.get('candidatesTokenCount'), raw.get('thoughtsTokenCount', 0))
    else:
        # Claude excludes both cache reads and writes from input_tokens.
        prompt = _sum(raw.get('input_tokens'), raw.get('cache_read_input_tokens', 0),
                      raw.get('cache_creation_input_tokens', 0))
        cached = _count(raw.get('cache_read_input_tokens'))
        reasoning = None
        output = _count(raw.get('output_tokens'))
    return dict(prompt_tokens=prompt, completion_tokens=output, total_tokens=_sum(prompt, output),
                prompt_tokens_details=dict(cached_tokens=cached),
                completion_tokens_details=dict(reasoning_tokens=reasoning))


def _blocked(obj):
    ratings = obj.get('safetyRatings', [])
    return (not isinstance(ratings, list) or
            any(not isinstance(x, dict) or x.get('blocked') for x in ratings))


def _gemini(response):
    feedback = response.get('promptFeedback', {})
    if not isinstance(feedback, dict) or feedback.get('blockReason') or _blocked(feedback):
        return 'content_filter', ''
    rows = response.get('candidates')
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        raise ValueError('Gemini 未交付單一候選。')
    row = rows[0]
    reason = row.get('finishReason')
    if _blocked(row) or reason in ('SAFETY', 'RECITATION', 'BLOCKLIST', 'PROHIBITED_CONTENT',
                                   'SPII', 'IMAGE_SAFETY', 'IMAGE_PROHIBITED_CONTENT', 'ESCALATION'):
        return 'content_filter', ''
    if reason not in ('STOP', 'MAX_TOKENS', 'CONTINUATION'):
        raise ValueError('Gemini 未完成文字回覆。')
    content = row.get('content', {})
    if not isinstance(content, dict) or content.get('role', 'model') != 'model':
        raise ValueError('Gemini 回覆格式無效。')
    return 'stop' if reason == 'STOP' else 'length', _text('gemini', content.get('parts', []))


def _claude(response):
    if response.get('type', 'message') != 'message' or response.get('role', 'assistant') != 'assistant':
        raise ValueError('Claude 回覆格式無效。')
    reason = response.get('stop_reason')
    if reason == 'refusal':
        return 'content_filter', ''
    if reason not in ('end_turn', 'max_tokens', 'model_context_window_exceeded'):
        raise ValueError('Claude 未完成文字回覆。')
    return 'stop' if reason == 'end_turn' else 'length', _text('anthropic', response.get('content', []))


def _text(backend, parts):
    if not isinstance(parts, list):
        raise ValueError('原生 API 回覆格式無效。')
    visible = []
    for part in parts:
        if not isinstance(part, dict):
            raise ValueError('原生 API 回覆區塊無效。')
        if backend == 'gemini':
            if part.get('thought') is True:
                continue
            if part.get('thought', False) is not False or set(part) - {'text', 'thought', 'thoughtSignature', 'partMetadata'}:
                raise ValueError('Gemini 回覆包含非文字內容。')
        elif part.get('type') in ('thinking', 'redacted_thinking'):
            continue
        elif part.get('type') != 'text':
            raise ValueError('Claude 回覆包含非文字內容。')
        if not isinstance(part.get('text'), str):
            raise ValueError('原生 API 回覆文字無效。')
        visible.append(part['text'])
    return ''.join(visible)


def normalize(backend, response):
    """Project only visible text and numeric usage into the journal's Chat shape."""
    _backend(backend)
    if not isinstance(response, dict) or 'error' in response:
        raise ValueError('原生 API 請求失敗，請檢查模型與權限。')
    if response.get('input_truncated') or response.get('truncated'):
        raise ValueError('原生 API 回報輸入遭截斷。')
    reason, text = _gemini(response) if backend == 'gemini' else _claude(response)
    if reason == 'stop' and not text.strip():
        raise ValueError('原生 API 沒有回傳正文。')
    message = dict(content=text, refusal=reason == 'content_filter')
    return dict(choices=[dict(finish_reason=reason, message=message)], usage=_usage(backend, response))


def _cursor(page):
    if page is not None and (not isinstance(page, str) or not 1 <= len(page) <= 4096
                             or not page.isascii() or not page.isprintable()):
        raise ValueError('原生 API 模型清單分頁無效。')
    return page


def catalog(backend, page=None):
    gemini = _backend(backend) == 'gemini'
    query = {'pageSize' if gemini else 'limit': 100}
    if page is not None:
        query['pageToken' if gemini else 'after_id'] = _cursor(page)
    return 'models?' + urlencode(query)


def parse_catalog(backend, response):
    gemini = _backend(backend) == 'gemini'
    if not isinstance(response, dict) or 'error' in response:
        raise ValueError('無法取得原生 API 模型清單。')
    rows = response.get('models' if gemini else 'data')
    if not isinstance(rows, list):
        raise ValueError('原生 API 模型清單格式無效。')
    if gemini:
        page = response.get('nextPageToken')
        if page == '':
            page = None
    else:
        more = response.get('has_more', False)
        page = response.get('last_id') if more else None
        if type(more) is not bool or (more and page is None):
            raise ValueError('Claude 模型清單分頁無效。')
    models = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        model = _model(backend, row.get('name' if gemini else 'id'))
        if not model:
            continue
        if gemini:
            methods = row.get('supportedGenerationMethods')
            if (not isinstance(methods, list) or 'generateContent' not in methods
                    or _NON_TEXT.search(model.lower())):
                continue
        elif (not model.startswith('claude-') or row.get('type', 'model') != 'model'
              or row.get('lifecycle') == 'retired'):
            continue
        models.append(model)
    return list(dict.fromkeys(models)), _cursor(page)
