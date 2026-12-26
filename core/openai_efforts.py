"""Official text requests only. The same catalog is embedded in the WPF application."""
import json
import re
from pathlib import Path

_CATALOG = json.loads(Path(__file__).with_suffix('.json').read_text(encoding='utf-8'))
_PATHS = {'chat': 'chat/completions', 'responses': 'responses'}


def official(config):
    return (isinstance(config.get('backend'), str) and config['backend'] in _PATHS and not config.get('local_only')
            and config.get('base_url') == 'https://api.openai.com/v1')


def levels(config):
    if not isinstance(config.get('model'), str):
        return ()
    model = re.sub(r'-[0-9]{4}-[0-9]{2}-[0-9]{2}\Z', '', config.get('model') or '')
    return _CATALOG.get(model, {}).get(config.get('backend'), ())


def validate(config):
    if not official(config):
        return
    allowed = levels(config)
    for field in ('reasoning_effort', 'recheck_effort'):
        effort = config.get(field, 'auto')
        if effort != 'auto' and effort not in allowed:
            raise ValueError('目前的 OpenAI 模型與 API 不支援所選思考程度，請重新選擇或改用自動。')


def apply(config, path, payload):
    if not official(config):
        return payload
    validate(config)
    if path != _PATHS[config['backend']] or payload.get('model') != config.get('model'):
        raise ValueError('OpenAI 請求與選擇的模型或 API 不符。')
    effort = config.get('reasoning_effort', 'auto')
    if effort == 'auto' and not config.get('output_reserve_tokens') and 'max_tokens' not in payload:
        return payload
    body = dict(payload)
    chat = path == 'chat/completions'
    if effort != 'auto':
        if chat:
            body['reasoning_effort'] = effort
        else:
            body['reasoning'] = dict(body.get('reasoning') or {}, effort=effort)
        for name in ('temperature', 'top_p', 'logprobs', 'top_logprobs'):
            body.pop(name, None)
    limit = body.pop('max_tokens', None) or config.get('output_reserve_tokens')
    if limit:
        body.setdefault('max_completion_tokens' if chat else 'max_output_tokens', limit)
    return body
