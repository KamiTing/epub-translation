"""Synthetic wire fixtures only. No network, credentials, files or workspaces."""
import copy
import json
import pathlib
import sys
import unittest
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'core'))
import native_api as api
import output_adapter
import usage


GEMINI = dict(backend='gemini', protocol='gemini_generate_content', local_only=False,
              base_url='https://generativelanguage.googleapis.com/v1beta', model='gemini-2.5-flash')
CLAUDE = dict(backend='anthropic', protocol='anthropic_messages', local_only=False,
              base_url='https://api.anthropic.com/v1', model='claude-sonnet-4-5')
MESSAGES = [dict(role='system', content='回傳 JSON。'), dict(role='user', content='原文'),
            dict(role='assistant', content='{"need_source":[]}'), dict(role='user', content='補讀結果')]


def gemini(*parts, stop='STOP'):
    return dict(candidates=[dict(finishReason=stop, content=dict(role='model', parts=list(parts)))])


def claude(*parts, stop='end_turn'):
    return dict(type='message', role='assistant', stop_reason=stop, content=list(parts))


class NativeRequests(unittest.TestCase):
    def test_pinned_endpoint_and_model(self):
        for config in (GEMINI, CLAUDE):
            api.validate(config, require_model=True)
            api.validate(dict(config, model=''))
            with self.assertRaises(ValueError):
                api.validate(dict(config, model=''), require_model=True)
            for change in [dict(local_only=True), dict(local_only=0), dict(protocol='openai_chat'),
                           dict(base_url=config['base_url'] + '?key=bad'),
                           dict(base_url=config['base_url'].replace('https://', 'http://')),
                           dict(base_url='https://api.anthropic.com.example.invalid/v1')]:
                with self.assertRaises(ValueError):
                    api.validate(dict(config, **change))
            for model in ('../x', 'models/a/b', 'a..b', 'a%2fb', 'a:b', 'a\n', 'x?key=bad',
                          'a b', '模型', None, 2, 'm' * 129):
                with self.assertRaises(ValueError):
                    api.validate(dict(config, model=model))
        with self.assertRaises(ValueError):
            api.validate(dict(CLAUDE, model='models/claude-test'))

    def test_key_stays_in_header(self):
        key = 'example_test-only'
        self.assertEqual(api.headers('gemini', key), {'x-goog-api-key': key})
        self.assertEqual(api.headers('anthropic', key), {'x-api-key': key, 'anthropic-version': '2023-06-01'})
        for config in (GEMINI, CLAUDE):
            for bad in ('', ' ', 'aa bb', 'aa\r\nHeader', '金鑰', 'x' * 513, None, []):
                with self.assertRaises(ValueError):
                    api.headers(config['backend'], bad)
            wire = api.prepare(dict(config, api_key=key), dict(model=config['model'], messages=MESSAGES, api_key=key))
            self.assertNotIn(key, json.dumps(wire))
            self.assertNotIn(key, api.catalog(config['backend']))

    def test_multiturn_and_legacy(self):
        for config in (GEMINI, CLAUDE):
            payload = dict(model=config['model'], messages=MESSAGES, reasoning_effort='high')
            path, body = api.prepare(dict(config, output_reserve_tokens=7000), payload)
            if config == GEMINI:
                self.assertEqual(path, 'models/gemini-2.5-flash:generateContent')
                self.assertEqual(body, dict(systemInstruction={'parts': [{'text': '回傳 JSON。'}]},
                                            contents=[dict(role=role, parts=[dict(text=m['content'])])
                                                      for role, m in zip(['user', 'model', 'user'], MESSAGES[1:])],
                                            generationConfig=dict(maxOutputTokens=7000)))
                prefixed = dict(config, model='models/' + config['model'])
                self.assertEqual(api.prepare(prefixed, payload)[0], path)
            else:
                self.assertEqual(path, 'messages')
                self.assertEqual(body, dict(system='回傳 JSON。', model=config['model'],
                                            messages=MESSAGES[1:], max_tokens=7000))

    def test_schema_preserves_local_limits(self):
        for config in (GEMINI, CLAUDE):
            payload = dict(model=config['model'], messages=MESSAGES, max_tokens=2048)
            output_adapter.constrain(payload, dict(config, output_mode='structured'), dict(draft_signals_requested=True))
            original = copy.deepcopy(payload)
            _, body = api.prepare(config, payload)
            self.assertEqual(payload, original)
            schema = original['response_format']['json_schema']['schema']
            if config == GEMINI:
                self.assertEqual(body['generationConfig'], dict(maxOutputTokens=2048,
                                 responseMimeType='application/json', responseJsonSchema=schema))
            else:
                self.assertEqual(body['max_tokens'], 2048)
                for field in ('doubts', 'names'):
                    del schema['properties'][field]['maxItems']
                self.assertEqual(body['output_config'], dict(format=dict(type='json_schema', schema=schema)))

    def test_open_json_review_and_plain(self):
        for config in (GEMINI, CLAUDE):
            payload = dict(model=config['model'], messages=MESSAGES[1:2])
            _, plain = api.prepare(config, payload)
            self.assertNotIn('system', plain)
            self.assertNotIn('systemInstruction', plain)
            output_adapter.constrain(payload, dict(config, output_mode='structured'), dict(task='review_chapters'))
            _, review = api.prepare(config, payload)
            if config == GEMINI:
                self.assertEqual(review['generationConfig'], dict(maxOutputTokens=4096, responseMimeType='application/json'))
            else:
                self.assertEqual(review, plain)

    def test_invalid_requests_are_rejected(self):
        payload = dict(model=GEMINI['model'], messages=MESSAGES)
        for change in [dict(messages=[]), dict(messages=[dict(role='tool', content='x')]),
                       dict(messages=[dict(role='user', content=[])]), dict(model='other'),
                       dict(max_tokens=False), dict(response_format=dict(type='json_schema'))]:
            with self.assertRaises(ValueError):
                api.prepare(GEMINI, dict(payload, **change))


class NativeResponses(unittest.TestCase):
    def test_thinking_is_private_and_usage_includes_billed_components(self):
        first, last = '{"text":"', '譯文"}'
        google = gemini(dict(text='private', thought=True), dict(text=first, thoughtSignature='private'),
                        dict(text=last))
        google['usageMetadata'] = dict(promptTokenCount=30, cachedContentTokenCount=8,
                                       candidatesTokenCount=5, thoughtsTokenCount=7, totalTokenCount=42)
        anthropic = claude(dict(type='thinking', thinking='private'), dict(type='redacted_thinking', data='private'),
                           dict(type='text', text=first), dict(type='text', text=last))
        anthropic['usage'] = dict(input_tokens=18, cache_read_input_tokens=8, cache_creation_input_tokens=4,
                                  output_tokens=12, ignored='private')
        for backend, raw in [('gemini', google), ('anthropic', anthropic)]:
            reply = api.normalize(backend, raw)
            self.assertNotIn('private', json.dumps(reply))
            self.assertEqual(reply['choices'][0]['finish_reason'], 'stop')
            self.assertEqual(output_adapter.response_text(reply, backend), first + last)
            self.assertEqual(usage.normalize(reply['usage']), dict(known=True, input_tokens=30,
                             output_tokens=12, cached_input_tokens=8,
                             reasoning_output_tokens=7 if backend == 'gemini' else None))

    def test_unknown_usage_not_free(self):
        for backend, raw in [('gemini', gemini(dict(text='x'))),
                             ('anthropic', dict(claude(dict(type='text', text='x')),
                                                usage=dict(input_tokens=True, output_tokens=1)))]:
            self.assertFalse(usage.normalize(api.normalize(backend, raw)['usage'])['known'])

    def test_truncation_is_never_stop(self):
        for backend, raw in [('gemini', gemini(dict(text='partial'), stop='MAX_TOKENS')),
                             ('gemini', gemini(stop='CONTINUATION')),
                             ('anthropic', claude(dict(type='text', text='partial'), stop='max_tokens')),
                             ('anthropic', claude(stop='model_context_window_exceeded'))]:
            reply = api.normalize(backend, raw)
            self.assertEqual(reply['choices'][0]['finish_reason'], 'length')
            with self.assertRaises(ValueError):
                output_adapter.response_text(reply, backend)

    def test_refusal_hides_text(self):
        blocked = gemini(dict(text='private'))
        blocked['candidates'][0]['safetyRatings'] = [dict(blocked=True)]
        for backend, raw in [('gemini', blocked), ('gemini', dict(promptFeedback=dict(blockReason='SAFETY'))),
                             ('gemini', gemini(dict(text='private'), stop='SAFETY')),
                             ('anthropic', claude(dict(type='text', text='private'), stop='refusal'))]:
            reply = api.normalize(backend, raw)
            self.assertNotIn('private', json.dumps(reply))
            self.assertEqual(reply['choices'][0]['finish_reason'], 'content_filter')
            self.assertTrue(reply['choices'][0]['message']['refusal'])
            with self.assertRaises(ValueError):
                output_adapter.response_text(reply, backend)

    def test_fail_closed_without_echoing_body(self):
        for backend, raw in [('gemini', gemini(dict(text='private', thought=True))),
                             ('gemini', gemini(dict(text='private'), dict(functionCall={}))),
                             ('gemini', gemini(dict(text='private'), stop='OTHER')),
                             ('gemini', dict(candidates=[{}, {}])),
                             ('gemini', dict(error={'message': 'private'})),
                             ('anthropic', claude(dict(type='thinking', thinking='private'))),
                             ('anthropic', claude(dict(type='text', text='private'), dict(type='tool_use'))),
                             ('anthropic', claude(dict(type='text', text='private'), stop='pause_turn')),
                             ('anthropic', dict(type='error', error={'message': 'private'}))]:
            with self.assertRaises(ValueError) as caught:
                api.normalize(backend, raw)
            self.assertNotIn('private', str(caught.exception))


class NativeCatalog(unittest.TestCase):
    def test_generate_content_only_and_opaque_cursor(self):
        names = ['gemini-flash', 'gemini-flash', 'gemini-preview-tts', 'gemini-flash-image', 'bad?id=1']
        rows = [dict(name='models/' + name, supportedGenerationMethods=['generateContent']) for name in names]
        rows.append(dict(name='models/embedding', supportedGenerationMethods=['embedContent']))
        token = 'x+/=&other#?'
        ids, page = api.parse_catalog('gemini', dict(models=rows, nextPageToken=token))
        self.assertEqual(ids, ['gemini-flash'])
        url = urlsplit(api.catalog('gemini', page))
        self.assertEqual(url.path, 'models')
        self.assertEqual(parse_qs(url.query), {'pageSize': ['100'], 'pageToken': [token]})

    def test_claude_cursor(self):
        rows = [dict(id='claude-test'), dict(id='claude-other', type='tool'), dict(id='claude-older', lifecycle='retired')]
        ids, page = api.parse_catalog('anthropic', dict(data=rows, last_id='claude-older', has_more=True))
        self.assertEqual(ids, ['claude-test'])
        self.assertEqual(api.catalog('anthropic', page), 'models?limit=100&after_id=claude-older')
        self.assertEqual(api.parse_catalog('anthropic', dict(data=[], has_more=False)), ([], None))
        with self.assertRaises(ValueError):
            api.parse_catalog('anthropic', dict(data=rows, has_more=True))
        for backend in api.BASES:
            with self.assertRaises(ValueError):
                api.parse_catalog(backend, dict(error=dict(message='private')))
            with self.assertRaises(ValueError):
                api.catalog(backend, 'invalid\ncursor')


if __name__ == '__main__':
    unittest.main()
