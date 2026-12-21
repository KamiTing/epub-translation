"""Exercise the production request boundary without a network, account or personal EPUB."""
from pathlib import Path
from unittest.mock import patch
from contextlib import contextmanager
import io
import json
import sys
import threading
import unittest
import urllib.error
import zlib

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
import model_routes
import native_api
import providers
import review_provider
import server
import test_reliable_dispatch as dispatch
from input_integrity import InputBlocked


KEY='fictional_native_credential'
IDS={'gemini':'gemini-text-test', 'anthropic':'claude-text-test'}


def profile(name,role='translation',mode='legacy'):
    conf=dict(backend=name,base_url=native_api.BASES[name],local_only=False,model=IDS[name],
              output_mode=mode,reasoning_effort='auto',api_key=KEY)
    conf.update(model_routes.describe(role,conf))
    return conf


def response(name,text,short=False):
    if name=='gemini':
        parts=[dict(thought=True,text='not_for_disk'),dict(text=text)]
        return dict(candidates=[dict(content=dict(parts=parts),finishReason='MAX_TOKENS' if short else 'STOP')],
                    usageMetadata=dict(promptTokenCount=17,candidatesTokenCount=6,thoughtsTokenCount=2))
    return dict(type='message',content=[dict(type='thinking',thinking='not_for_disk'),dict(type='text',text=text)],
                stop_reason='max_tokens' if short else 'end_turn',usage=dict(input_tokens=17,output_tokens=8))


class Delivery(unittest.TestCase):
    @contextmanager
    def replies(self, name, answers):
        requests=[]
        def send(req,timeout):
            headers={k.lower():v for k,v in req.header_items()}
            auth='x-goog-api-key' if name=='gemini' else 'x-api-key'
            self.assertEqual(headers.get(auth),KEY)
            self.assertNotIn('authorization',headers)
            self.assertTrue(req.full_url.startswith(native_api.BASES[name]+'/'))
            self.assertNotIn(KEY,req.full_url)
            self.assertNotIn(KEY.encode(),req.data or b'')
            requests.append(req)
            result=answers[len(requests)-1]
            if isinstance(result,Exception):
                raise result
            return dispatch.transport(result)
        with patch('providers.urllib.request.build_opener') as http:
            http.return_value.open.side_effect=send
            yield requests
            self.assertEqual(len(requests),len(answers))

    def test_catalog_and_manual_model_without_draft_or_credential_in_url(self):
        for name,model in IDS.items():
            with self.subTest(name=name):
                cfg=profile(name)
                cfg['model']=''
                row=dict(name='models/'+model,supportedGenerationMethods=['generateContent'])
                pages=([dict(models=[row],nextPageToken='opaque +/'),dict(models=[row])] if name=='gemini'
                       else [dict(data=[dict(id=model)],has_more=True,last_id=model),
                             dict(data=[dict(id=model)],has_more=False)])
                with self.replies(name,pages) as reqs:
                    self.assertEqual(server.models(cfg)['models'],[dict(id=model,name=model)])
                self.assertTrue(all(r.data is None and '/models?' in r.full_url for r in reqs))
                for invalid in (dict(api_key=''),dict(local_only=True),dict(base_url='https://example.org')):
                    with self.replies(name,[]), self.assertRaises(ValueError):
                        server.models(dict(cfg,**invalid))

    def test_selection_rewrite_uses_native_routes_and_refuses_credential_echo(self):
        selection=dict(task='rewrite_selection',source_language='ja',source_text='灯台')
        for name,model in IDS.items():
            cfg=profile(name,'understanding','structured')
            with self.replies(name,[response(name,'{"text":"燈塔"}')]) as reqs:
                self.assertEqual(providers.translate_api(cfg,selection),'燈塔')
            expected='models/'+model+':generateContent' if name=='gemini' else 'messages'
            self.assertEqual(reqs[0].full_url,native_api.BASES[name]+'/'+expected)
            raw=json.loads(reqs[0].data)
            self.assertNotIn('response_format',raw)
            self.assertIn('generationConfig' if name=='gemini' else 'output_config',raw)
            with self.replies(name,[response(name,json.dumps({'text':KEY}))]), self.assertRaises(ValueError):
                providers.translate_api(cfg,selection)
            with self.replies(name,[]), self.assertRaises(ValueError):
                providers.translate_api(dict(cfg,api_key=''),selection)

    def test_review_lookup_uses_one_service_and_shares_the_same_usage_contract(self):
        snap=dict(task='review_chapters',max_lookup_calls=1,output_contract='回傳 JSON',draft_chapters=[])
        ask=json.dumps(dict(need_source=[dict(unit_id='sample',offset=0)]))
        for name in IDS:
            usage=[]
            cfg=profile(name,'audit')
            with self.replies(name,[response(name,ask),response(name,'{"done":true}')]) as reqs:
                value=review_provider.review_api(cfg,snap,lambda *_:dict(text='灯台'),usage.append,threading.Event())
            self.assertTrue(json.loads(value)['done'])
            self.assertEqual([(e['input_tokens'],e['output_tokens']) for e in usage],[(17,8),(17,8)])
            raw=json.loads(reqs[1].data)
            turns=raw['contents' if name=='gemini' else 'messages']
            self.assertEqual([t['role'] for t in turns],['user','model' if name=='gemini' else 'assistant','user'])
            self.assertIn('灯台',json.dumps(turns[-1],ensure_ascii=False))
            self.assertNotIn('not_for_disk',str(turns))
            with self.replies(name,[response(name,'{"done":true}',True)]), self.assertRaises(InputBlocked) as caught:
                review_provider.review_api(cfg,snap,None,usage.append,threading.Event())
            self.assertEqual(caught.exception.code,'OUTPUT_TRUNCATED')
            with self.replies(name,[]), self.assertRaises(InputBlocked):
                review_provider.review_api(dict(cfg,input_budget_tokens=30),snap,None,usage.append,threading.Event())

    def test_unauthorized_has_no_automatic_retry_or_secret(self):
        error=urllib.error.HTTPError('https://example.org',401,KEY,{},io.BytesIO(KEY.encode()))
        with self.replies('anthropic',[error]),self.assertRaises(providers.ProviderError) as caught:
            server.models(profile('anthropic'))
        self.assertIn('401',str(caught.exception))
        self.assertNotIn(KEY,str(caught.exception))

    def test_restart_after_native_receipt_reuses_it_without_key_or_second_send(self):
        for name in IDS:
            with self.subTest(name=name):
                worker=dispatch.Recovery()
                self.addCleanup(worker.doCleanups)
                worker.setUp()
                cfg=profile(name,mode='structured')
                reply=response(name,json.dumps(dict(translations=[dict(id=1,text='星霧之都。')],
                                                    doubts=[],names=[])))
                rid=worker.interrupt(reply,**cfg)
                self.assertIn('contents' if name=='gemini' else 'messages',worker.sent[0])
                row=worker.store.db.execute('SELECT route,answer FROM dispatch_answers WHERE request=?',(rid,)).fetchone()
                self.assertNotIn(KEY,row['route'])
                self.assertNotIn('chat/completions',row['route'])
                self.assertNotIn(b'not_for_disk',zlib.decompress(row['answer']))
                self.assertNotIn(KEY,'\n'.join(worker.store.db.iterdump()))
                self.assertEqual(worker.offline()[0]['state'],'recovered')
                self.assertEqual(worker.offline(),[])
                self.assertEqual(len(worker.store.revisions(worker.u['id'])),1)
                entries=worker.store.db.execute('SELECT data FROM model_usage WHERE request=?',(rid,)).fetchall()
                self.assertEqual(len(entries),1)
                self.assertEqual(json.loads(entries[0][0])['output_tokens'],8)


if __name__=='__main__':
    unittest.main()
