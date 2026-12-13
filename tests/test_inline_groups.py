"""B01 host-only layout, repair, checkpoint, selection and export tests (no inference)."""
from pathlib import Path
import json
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
import context_positions as positions
import context_preview
import epub
import inline_draft
import inline_groups as groups
from input_integrity import InputBlocked
import provider_projection
import providers
import reader
import segmentation
import series_source
from store import Store, Conflict
from test_formatter import volume

DIALOGUE=('<p>「<ruby>王都<rp>（</rp><rt>ルミナ</rt><rp>）</rp></ruby>へ帰ろう？」</p>'
          '<p>「はい。」</p><p>と<ruby>春人<rt>はると</rt></ruby>は言った。</p>')
VISIBLE='「王都へ帰ろう？」\n「はい。」\nと春人は言った。'
CHINESE='「回王都吧？」\n「好。」\n春人說。'


def paragraph(body,n=1):
    key=('%08x'%n)*4
    source,mapping=epub.tokenize(epub.xml(('<p>'+body+'</p>').encode()),key)
    return dict(id=key,ordinal=n,chapter=0,resource='body.xhtml',tag='p',mapping=mapping,
                source_text=source,source_sha256=epub.digest(source.encode()))


def config(mode='sakura',port=8089):
    return dict(base_url=f'http://127.0.0.1:{port}/v1',model='test',local_only=True,
                backend='chat',output_mode=mode,language='ja',task='translate')


def request(u,**kw):
    return dict(source_language='ja',source_text=u['source_text'],source_sha256=u['source_sha256'],
                unit_id=u['id'],source_revision=u.get('book'),
                segmentation=dict(boundary_tokens=u.get('boundaries',[])),**kw)


def body(prompt):
    for split in ('正文：\n','将下面的日文文本根据对应关系和备注翻译成中文：','将下面的日文文本翻译成中文：'):
        if split in prompt:
            return prompt.split(split,1)[1].split('<|im_end|>',1)[0]
    raise AssertionError('unexpected prompt')


def response(text,route='completion',limit=False):
    if route=='completion':
        return dict(content=text,stop=True,stopped_limit=limit,tokens_evaluated=6,tokens_predicted=3)
    return dict(response=text,done=True,done_reason='length' if limit else 'stop',
                prompt_eval_count=6,eval_count=3)


class InlineDrafts(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store=Store(Path(tmp.name)/'books')
        self.addCleanup(self.store.db.close)
        self.bid=self.store.import_book(volume(DIALOGUE),'ja')
        self.u=self.store.unit(self.store.units(self.bid)['items'][0]['id'])

    def run_local(self,u,answers,mode='sakura',port=8089,**opts):
        self.calls=[]
        self.traces=[]
        self.usage=[]
        def fake(base,route,payload,*args,**kwargs):
            self.assertEqual(route,'generate' if port==11434 else 'completion')
            self.calls.append(payload['prompt'])
            self.assertNotRegex(payload['prompt'],segmentation.MARKER)
            return response(answers[body(payload['prompt'])],route)
        cfg=dict(config(mode,port),_usage_callback=self.usage.append,
                 _artifact_callback=lambda kind,value:self.traces.append((kind,value)))
        cfg=inline_draft.bind(self.store,u,cfg) if u.get('book') else dict(cfg,_format_unit=u)
        with patch.object(providers,'api_call',new=fake):
            result=providers.translate_api(cfg,request(u,**opts))
        self.record=dict(self.traces)['aligned_output']
        return result

    def test_local_wires_keep_the_exchange_and_shift_name_to_front(self):
        for mode in ('sakura','galtransl'):
            for port in (8089,11434):
                with self.subTest(mode=mode,port=port):
                    output=self.run_local(self.u,{VISIBLE:CHINESE},mode,port,draft_signals_requested=True)
                    value=json.loads(output)['text']
                    self.assertEqual(len(self.calls),1)
                    self.assertNotRegex(self.calls[0],r'ルミナ|はると|<ruby|<rt|<rp')
                    self.assertEqual(body(self.calls[0]),VISIBLE)
                    self.assertEqual(self.usage[0]['total_tokens'],9)
                    self.assertEqual(self.record['inline']['local_retries'],[])
                    first,second=self.record['inline']['annotations']
                    self.assertEqual((first['cp'],first['draft_cp'],first['check']),([1,3],[2,4],True))
                    self.assertEqual((second['cp'],second['draft_cp'],second['check']),([1,3],[0,2],False))
                    self.assertEqual(segmentation.MARKER.findall(value),segmentation.MARKER.findall(self.u['source_text']))
                    preview=json.dumps(reader.fragment(self.u,value,True),ensure_ascii=False)
                    self.assertNotRegex(preview,r'ルミナ|はると|（|）|\[\[')
                    self.assertIn('春人',preview)

    def test_approved_form_moves_while_alias_and_reading_never_become_a_mapping(self):
        term=dict(kind='人物',source='ルナ・レイ',target='露娜・雷',aliases=['レイ'],
                  name_forms=[dict(source='ルナ',target='露娜')])
        self.assertNotIn('レイ',groups.approved_targets([term]))
        u=paragraph('と<ruby>ルナ<rt>月</rt></ruby>は言った。')
        for mode in ('sakura','galtransl'):
            self.run_local(u,{'とルナは言った。':'露娜說。'},mode,terms=[term])
            self.assertEqual(len(self.calls),1)
            self.assertEqual(self.record['inline']['annotations'][0]['draft_cp'],[0,2])
            self.assertNotIn('月',self.calls[0])
        line=groups.plan(u).lines[0]
        self.assertIsNone(line.restore('露娜說。',{'ルナ':{'露娜','露那'}}))
        self.assertIsNone(line.restore('露娜說露娜。',{'ルナ':{'露娜'}}))

    def test_repeated_names_retry_only_that_line_and_account_for_both_attempts(self):
        a=paragraph('「<ruby>ルナ<rt>月</rt></ruby>とルナ。」')
        b=paragraph('「はい。」',2)
        u=segmentation.group_units([a,b])[0]
        for mode in ('sakura','galtransl'):
            result=self.run_local(u,{'「ルナとルナ。」\n「はい。」':'「露娜和露娜。」\n「好。」',
                                     'ルナ\nとルナ。」':'露娜\n和露娜。」'},mode)
            self.assertEqual(len(self.calls),2)
            self.assertNotIn('はい',self.calls[-1])
            self.assertEqual(self.usage[0]['calls'],2)
            self.assertEqual(self.usage[0]['total_tokens'],18)
            self.assertEqual(len(self.record['inline']['local_retries']),1)
            self.assertEqual(self.record['inline']['annotations'][0]['draft_cp'],[1,3])
            self.assertEqual([positions.inline_text(s,p['mapping'])[0]
                              for p,s in zip(u['parts'],segmentation.split_parts(u,result))],
                             ['「露娜和露娜。」','「好。」'])

    def test_nested_link_emphasis_image_and_line_break_remain_in_place(self):
        u=paragraph('首<em><a href="#n"><ruby><rb>星</rb><rt>ほし</rt></ruby></a></em>。'
                    '<img src="i.png" alt="図"/>後ろ<br/>終。')
        result=self.run_local(u,{'首星。\n後ろ\n終。':'第一顆星。\n後面\n結束。'})
        self.assertEqual(len(self.calls),1)
        self.assertNotRegex(self.calls[0],r'ほし|i\.png|#n|<em')
        root=epub.fragment_tree(u,result,True)
        self.assertEqual([epub.local(c) for c in root],['em','img','br'])
        self.assertEqual((root.text,root[0][0].get('href'),root[0][0][0][0].text),('第一顆','#n','星'))
        self.assertEqual((root[1].tail,root[2].tail),('後面','結束。'))
        self.assertEqual(root[1].get('src'),'i.png')
        self.assertNotIn('ほし',series_source.text(root))

    def test_unpaired_artifacts_and_wrong_shape_never_save_alignment(self):
        u=paragraph('「<ruby>星<rt>ほし</rt></ruby>だ。」')
        for value in ('星[[abcdef12:1]]','星［［aabb1111：0］］','星<rt>ほし</rt>','星<|im_end|>'):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    self.run_local(u,{'「星だ。」':value})
                self.assertNotIn('aligned_output',dict(self.traces))
        with self.assertRaises(InputBlocked):
            self.run_local(u,{},book_guidance='[[abcde123:5]]')
        self.assertEqual(self.calls,[])
        with self.assertRaises(ValueError):
            self.run_local(u,{'「星だ。」':'一\n二'})
        self.assertNotIn('converted_output',dict(self.traces))

    def test_selected_positions_expire_and_source_bilingual_and_chinese_exports(self):
        result=self.run_local(self.u,{VISIBLE:CHINESE})
        with self.store.db:
            provider_projection.save(self.store,'rid','aligned_output',self.record)
        self.store.revision(self.u,result,'機器','rid',select=True,expected=0)
        def preview(stage):
            return context_preview.preview(self.store,self.bid,dict(stage=stage,unit=self.u['id'],chapter=0))['targets']
        drafts=preview('understand')
        self.assertEqual(drafts[0]['ruby'][0]['selected'],'王都')
        self.assertEqual(drafts[2]['ruby'][0]['selected_cp'],[0,2])
        self.assertNotIn('selected',preview('translate')[0]['ruby'][0])
        block=positions.load(self.store,self.bid,0)[2][2]
        ref=block.aligned(1,3)
        self.assertEqual(block.draft_at(ref),'春人')
        self.assertIsNone(block.aligned(1,4))
        for bilingual in (True,False):
            data,missing=self.store.export(self.bid,bilingual,False)
            self.assertFalse(missing)
            files=epub.container(data)
            spine=series_source.package(files)[3]
            _,root=series_source.content(files,spine[0]['path'])
            rt=[series_source.text(n) for n in root.iter() if epub.local(n)=='rt']
            self.assertEqual(rt,['ルミナ','はると'] if bilingual else [])
            self.assertEqual(sum(epub.local(n)=='rp' for n in root.iter()),2 if bilingual else 0)
            for line in CHINESE.splitlines():
                self.assertIn(line,series_source.text(root))
            self.assertNotRegex(series_source.text(root),segmentation.MARKER)
        self.store.edit(self.u['id'],result.replace('春人','春斗'),1)
        edited=positions.load(self.store,self.bid,0)[2][2]
        self.assertIsNone(edited.aligned(1,3))
        self.assertNotIn('selected',preview('understand')[2]['ruby'][0])
        with self.assertRaises(Conflict):
            edited.draft_at(ref)
        with self.assertRaises(InputBlocked):
            inline_draft.bind(self.store,self.u,config())

    def test_ruby_emphasis_survives_alongside_a_phonetic_reading_and_tail(self):
        u=paragraph('あの<ruby>約束<rp>(</rp><rt>・・</rt><rp>)</rp></ruby>を'
                    '<ruby>森<rt>もり</rt></ruby>で。')
        plan=groups.plan(u)
        self.assertEqual([note['emphasis'] for note in plan.annotations],[True,False])
        self.assertEqual(plan.lines[0].text,'あの約束を森で。')
        raw=u['source_text'].replace('あの','那個').replace('約束','約定').replace('を','在').replace('で。','裡。')
        node=epub.fragment_tree(u,raw,True)
        self.assertEqual(series_source.text(node),'那個約定在森裡。')
        self.assertEqual([n.text for n in node.iter() if epub.local(n)=='rt'],['・・'])
        self.assertFalse(any(epub.local(n)=='rp' for n in node.iter()))
        rendered=json.dumps(reader.fragment(u,raw,True),ensure_ascii=False)
        self.assertIn('・・',rendered)
        self.assertNotIn('もり',rendered)
        self.assertFalse(epub.ruby_emphasis('ル・ナ'))
        self.assertFalse(epub.ruby_emphasis('...'))
        self.assertTrue(epub.ruby_emphasis('・'))

    def test_version_lock_and_store_authorization(self):
        for key,val in [('locked',1),('has_draft',True),('protection','finalized')]:
            with self.assertRaises(InputBlocked):
                groups.plan(dict(self.u,**{key:val}))
        for mode in ('plain','structured'):
            original=config(mode)
            bound=inline_draft.bind(self.store,self.u,original)
            self.assertEqual(bound['_format_unit']['id'],self.u['id'])
            self.assertNotIn('_format_unit',original)
            for other in (dict(original,backend='codex'),dict(original,task='repair_review')):
                self.assertIs(inline_draft.bind(self.store,self.u,other),other)
        cfg=inline_draft.bind(self.store,self.u,config())
        with patch.object(providers,'api_call') as api:
            with self.assertRaises(InputBlocked):
                providers.translate_api(cfg,dict(request(self.u),source_revision='different'))
            with self.assertRaises(InputBlocked):
                providers.translate_api(cfg,dict(request(self.u),segmentation={}))
            api.assert_not_called()
        with self.assertRaises(InputBlocked):
            groups.plan(dict(self.u,mapping={}))
        with self.assertRaises(InputBlocked):
            groups.plan(dict(self.u,parts=[dict(self.u['parts'][0],chapter=9),*self.u['parts'][1:]]))

    def test_scene_breaks_reveal_fences_and_long_ruby(self):
        u=paragraph('「<ruby>王都<rt>ルミナ</rt></ruby>へ。」次の話。')
        cp=u['source_text'].index('次')
        plan=groups.plan(u,rules=[dict(eligible_mentions=[dict(unit_id=u['id'],minimum_cp=cp)])])
        self.assertEqual([[line.text for line in group] for group in plan.groups],[['「王都へ。」'],['次の話。']])
        with self.assertRaises(InputBlocked):
            groups.plan(u,limit=4)
        scene=paragraph('<em>◆◆◆</em>')
        self.assertEqual(self.run_local(scene,{}),scene['source_text'])
        self.assertFalse(self.calls)

    @patch('local_services.probe',return_value=('ready',[]))
    def test_pause_before_second_window_then_resume_without_repeating_the_first(self,probe):
        import book_pipeline
        import server
        book_pipeline.recover(self.store)
        jid='b01-pause'
        cfg=config('galtransl')
        bid=self.store.import_book(volume('<p>「<ruby>王都<rt>ルミナ</rt></ruby>へ。」実はもう着いた。</p>'),'ja')
        # This short fixture requires the same explicit choice as in the UI.
        import project_state
        project_state.save(self.store,bid,'setup',dict(data={'language_overrides':{'0':'ja'}},version=0))
        u=self.store.unit(self.store.units(bid)['items'][0]['id'])
        pause=threading.Event()
        waiting=threading.Event()
        class Cancel(threading.Event):
            def wait(self,timeout=None):
                if pause.is_set():
                    waiting.set()
                return super().wait(timeout)
        cancel=Cancel()
        calls=[]
        def dispatch(base,route,payload,*args,**kwargs):
            text=body(payload['prompt'])
            calls.append(text)
            if len(calls)==1:
                pause.set()
            return response(text)
        with self.store.db:
            self.store.db.execute('INSERT INTO jobs(id,book,config,state,total,created) VALUES(?,?,?,?,?,?)',
                                  (jid,bid,json.dumps(cfg),'queued',1,time.time()))
        control=dict(cancel=cancel,pause=pause,finished=False)
        with patch.object(server,'store',self.store),patch.dict(server.controls,{jid:control}),patch.object(providers,'api_call',new=dispatch):
            worker=threading.Thread(target=server.worker,args=(jid,[u['id']],cfg,[]),daemon=True)
            worker.start()
            try:
                self.assertTrue(waiting.wait(3),calls)
                self.assertEqual(calls,['「王都へ。」'])
                self.assertFalse(self.store.revisions(u['id']))
            finally:
                pause.clear()
                worker.join(4)
                if worker.is_alive():
                    cancel.set()
                    worker.join(2)
            self.assertFalse(worker.is_alive())
            self.assertTrue(control['finished'])
        state=self.store.db.execute('SELECT state,error FROM jobs WHERE id=?',(jid,)).fetchone()
        self.assertEqual(state['state'],'completed',state['error'])
        self.assertEqual(calls,['「王都へ。」','実はもう着いた。'])
        self.assertEqual(len(self.store.revisions(u['id'])),1)

    def test_only_approved_evidence_for_corresponding_occurrence(self):
        u=paragraph('「<ruby>王都<rt>ルミナ</rt></ruby>へ。」実は王都だ。')
        people=dict(confirmed_occurrences=[
            dict(source='王都',target='帝都',context='実は王都だ。',start_cp=8),
            dict(source='王都',target='後來才知道',context='王都の秘密',start_cp=30)])
        for mode in ('sakura','galtransl'):
            self.run_local(u,{'「王都へ。」':'「王都へ。」','実は王都だ。':'実は王都だ。'},
                           mode,person_context=people)
            self.assertEqual(len(self.calls),2)
            self.assertNotIn('帝都',self.calls[0])
            self.assertIn('帝都',self.calls[1])
            self.assertNotIn('後來才知道',''.join(self.calls))

    def test_same_draft_with_tampered_offsets_cannot_reuse_proof(self):
        result=self.run_local(self.u,{VISIBLE:CHINESE})
        self.record['inline']['annotations'][0]['draft_cp']=[1,3]
        with self.store.db:
            provider_projection.save(self.store,'corrupt','aligned_output',self.record)
        self.store.revision(self.u,result,'機器','corrupt',select=True,expected=0)
        a,_,b=positions.load(self.store,self.bid,0)[2]
        self.assertIsNone(a.aligned(1,3))
        self.assertEqual(b.draft_at(b.aligned(1,3)),'春人')

    def test_truncated_delivery_replans_without_splitting_the_name_or_honorific(self):
        u=paragraph('門から来たのは<ruby>ルナ<rt>月</rt></ruby>ちゃんだけでした。')
        full='門から来たのはルナちゃんだけでした。'
        for mode in ('sakura','galtransl'):
            calls=[]
            def dispatch(base,route,payload,*args,**kwargs):
                text=body(payload['prompt'])
                calls.append(text)
                return response('不完整' if len(calls)==1 else text,limit=len(calls)==1)
            with patch.object(providers,'api_call',new=dispatch):
                result=providers.translate_api(dict(config(mode),_format_unit=u),request(u))
            self.assertEqual(calls[0],full)
            self.assertGreater(len(calls),2)
            self.assertEqual(''.join(calls[1:]),full)
            self.assertEqual(sum('ルナちゃん' in t for t in calls[1:]),1)
            # The real final conversion runs after the verified fragments merge.
            self.assertEqual(result,u['source_text'].replace('来','來'))

    def test_unsafe_split_at_combining_mark_does_not_publish(self):
        u=paragraph('初めに<em>か</em>゙見えた。')
        with self.assertRaises(InputBlocked):
            self.run_local(u,{'初めにが見えた。':'最先看見的。'})
        self.assertNotIn('aligned_output',dict(self.traces))

    @patch('local_services.probe',return_value=('ready',[]))
    def test_worker_resumes_only_unfinished_repair(self,probe):
        import book_pipeline
        import server
        book_pipeline.recover(self.store)
        bid=self.store.import_book(volume('<p>「<ruby>ルナ<rt>月</rt></ruby>だ。」</p><p>「はい。」</p>'),'ja')
        # This short fixture requires the same explicit choice as in the UI.
        import project_state
        project_state.save(self.store,bid,'setup',dict(data={'language_overrides':{'0':'ja'}},version=0))
        u=self.store.unit(self.store.units(bid)['items'][0]['id'])
        calls=[]
        def reply(base,route,payload,*args,**kwargs):
            text=body(payload['prompt'])
            calls.append(text)
            if len(calls)==2:
                raise providers.ProviderError('known HTTP 503')
            return response({'「ルナだ。」\n「はい。」':'「是露娜。」\n「好。」','ルナ\nだ。」':'露娜\n來了。」'}[text])
        def work(jid):
            cfg=dict(config(),_pipeline_id='repair-resume')
            with self.store.db:
                self.store.db.execute('INSERT INTO jobs(id,book,config,state,total,created) VALUES(?,?,?,?,?,?)',
                                      (jid,bid,json.dumps(cfg),'queued',1,time.time()))
            with patch.dict(server.controls,{jid:dict(cancel=threading.Event(),pause=threading.Event(),finished=False)}):
                server.worker(jid,[u['id']],cfg,[])
            return self.store.db.execute('SELECT state,error FROM jobs WHERE id=?',(jid,)).fetchone()
        with patch.object(server,'store',self.store),patch.object(providers,'api_call',new=reply):
            first=work('b01-fail')
            self.assertEqual(first['state'],'failed',first['error'])
            self.assertEqual(len(calls),2,first['error'])
            self.assertFalse(self.store.revisions(u['id']))
            second=work('b01-resume')
            self.assertEqual(second['state'],'completed',second['error'])
        self.assertEqual(calls,['「ルナだ。」\n「はい。」','ルナ\nだ。」','ルナ\nだ。」'])
        self.assertEqual(len(self.store.revisions(u['id'])),1)
        raw=self.store.db.execute("SELECT data FROM provider_artifacts WHERE kind='aligned_output'").fetchone()[0]
        self.assertEqual(len(json.loads(raw)['inline']['local_retries']),1)


if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--fixture':
        with Path(sys.argv[2]).open('xb') as stream:
            stream.write(volume(DIALOGUE))
    else:
        unittest.main()
