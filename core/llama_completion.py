"""Adapt llama-server's raw completion for the line-based translation models."""


def generate(base, body, key, call, timeout):
    payload = {
        'prompt': body['prompt'],
        'n_predict': body['options']['num_predict'],
        'temperature': body['options']['temperature'],
        'stop': ['<|im_end|>', '<|im_start|>'],
        'cache_prompt': False,
    }
    reply = call(base.rstrip('/')[:-3], 'completion', payload, key, True, timeout=timeout)
    timings = reply.get('timings') or {}
    stop = reply.get('stop_type')
    if reply.get('stopped_limit') or stop in ('limit', 'length'):
        reason = 'length'
    elif stop in ('eos', 'word') or reply.get('stopped_eos') or reply.get('stopped_word') or (
            stop is None and reply.get('stop') is True):
        reason = 'stop'
    else:
        reason = None
    return {
        'response': reply.get('content', ''),
        'done': reason is not None,
        'input_truncated': reply.get('truncated') is True,
        'done_reason': reason,
        'prompt_eval_count': reply.get('tokens_evaluated', timings.get('prompt_n')),
        'eval_count': reply.get('tokens_predicted', timings.get('predicted_n')),
    }
