"""Isolated workshop, synthetic source, no network."""
import contextlib
import tempfile
import time
import unittest
from unittest.mock import patch
from test_model_roles import sample,JA,SIMPLE,TRAD,Store,server,book_pipeline
import tw_conversion as tw


class Conversion(unittest.TestCase):
    def test_numbered_payload_budget(self):
        calls=[]
        def echo(position,lines):
            calls.append(len('\n'.join(lines).encode()))
            return lines
        raw='\n'.join(['沿著小路前行。']*60)
        self.assertEqual(tw.convert(raw,[],False,echo),raw)
        self.assertEqual(len(calls),2)
        self.assertLessEqual(max(calls),1440)

    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.st=Store(tmp.name)
        self.addCleanup(self.st.db.close)
        book_pipeline.recover(self.st)
        server_patch=patch.object(server,'store',self.st)
        server_patch.start()
        self.addCleanup(server_patch.stop)

    def start(self,bid,config,chapter=0):
        jid=server.start_job(dict(book=bid,scope='chapter',chapter=chapter,config=config))['id']
        for _ in range(18000):
            if server.controls[jid]['finished']:
                break
            time.sleep(.01)
        j=self.st.db.execute('select state,error,done from jobs where id=?',(jid,)).fetchone()
        return tuple(j)

    def test_convert(self):
        bid=self.st.import_book(sample(SIMPLE,TRAD),'zh-Hans','source')
        cfg=dict(backend='convert',conversion_policy='breeze',task='translate')
        with patch.object(tw.local_services.pool,'hold',return_value=contextlib.nullcontext()),patch.object(
                tw,'infer',return_value=([TRAD],{})) as call:
            state,msg,n=self.start(bid,cfg)
            self.assertEqual(state,'completed',msg)
            self.assertEqual(call.call_count,1)
            unit=self.st.units(bid,0)['items'][0]['id']
            self.assertEqual(server.unit_detail(unit)['tw']['before'],SIMPLE)
            self.assertEqual(server.unit_detail(unit)['translation'],TRAD)

    def test_resume(self):
        bid=self.st.import_book(sample(JA,JA),'ja','source')
        cfg=dict(backend='chat',output_mode='sakura',base_url='http://127.0.0.1:8080/v1',
                 model='sakura-14b-v2-nvfp4-fp8attn-q8embd.gguf',local_only=True,task='translate',conversion_policy='breeze')
        with patch.object(tw.local_services.pool,'hold',return_value=contextlib.nullcontext()),patch.object(
                server,'translate_api',return_value='{"text":"她看见花。"}') as draft:
            with patch.object(tw.local_services.pool,'hold',side_effect=[contextlib.nullcontext(),tw.ProviderError('offline')]):
                state,msg,n=self.start(bid,cfg.copy())
                self.assertIn('offline',msg)
                self.assertEqual(n,0)
            with patch.object(tw,'infer',return_value=(['她看見花。'],{})):
                state,msg,n=self.start(bid,cfg.copy())
                self.assertEqual(state,'completed',msg)
                self.assertEqual(draft.call_count,1)

    def test_local_pipeline(self):
        from test_model_roles import profiles
        bid=self.st.import_book(sample(SIMPLE,TRAD),'ja','source')
        p=profiles()
        p['translation']['conversion_policy']='breeze'
        body=dict(profiles=p,scope='book',language_overrides={'0':'zh-Hans','1':'zh-Hant'})
        with patch.object(tw.local_services.pool,'hold',return_value=contextlib.nullcontext()),patch.object(
                tw,'infer',return_value=([TRAD],{})) as call,patch.object(server,'Codex',side_effect=AssertionError()):
            rid=server.pipeline_start(bid,body)['id']
            book_pipeline.RUNTIME[rid]['thread'].join(6)
            result=server.pipeline_get(bid)[0]
            self.assertEqual(result['state'],'completed',result.get('error'))
            self.assertEqual(call.call_count,1)
            self.assertEqual(server.pipeline_preview(bid,dict(body,scope='remaining'))['chapters'],[])
            self.assertEqual(self.st.db.execute('select count(*) from revisions').fetchone()[0],2)

    def test_unknown(self):
        bid=self.st.import_book(sample(SIMPLE,TRAD),'zh-Hans','source')
        cfg=dict(backend='convert',conversion_policy='breeze',task='translate')
        with patch.object(tw.local_services.pool,'hold',return_value=contextlib.nullcontext()),patch.object(
                tw,'infer',side_effect=tw.ProviderError('timeout')) as call:
            self.assertIn('未知',self.start(bid,cfg.copy())[1])
            self.assertIn('未知',self.start(bid,cfg.copy())[1])
            self.assertEqual(call.call_count,1)

    def test_boundaries(self):
        tw.validate('“我们走吧。”骑士说道。','「我們走吧。」騎士說道。')
        with self.assertRaises(ValueError):
            tw.validate('“你好。”','你好。')
        echo=lambda pos,lines:lines
        self.assertEqual(tw.convert('聂特', [dict(source='ネト',target='聶特')],False,echo),'聶特')
        self.assertEqual(tw.convert('杰', [dict(source='杰',target='傑')],True,echo),'傑')
        self.assertEqual(tw.convert('甲\n乙',[],False,lambda p,l:l[::-1]),'甲\n乙')
        x='杰聂摆佣\n[[deadbeef:0]]■23聂'
        self.assertEqual(tw.convert(x,[dict(source='杰聂',target='杰聂')],True,echo),x[:-1]+'聶')
        for bad in ['12','■2','', '■■12','[[deadbeef:0]]■12']:
            with self.assertRaises(ValueError):
                tw.validate('■12',bad)
            self.assertEqual(tw.convert('■12',[],False,lambda p,l:[bad]),'■12')
        self.assertEqual(tw.convert('地。'*400,[],False,echo),'地。'*400)
        self.assertFalse(tw.enabled(dict(backend='convert',language='zh-Hant',conversion_policy='breeze')))
        self.assertTrue(tw.enabled(dict(backend='convert',language='zh-Hant',conversion_policy='breeze_mixed')))
