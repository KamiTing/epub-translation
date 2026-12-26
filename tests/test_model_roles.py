"""B03: use the actual pipeline and isolated books, no online inference."""
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import zipfile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
import antigravity
import book_pipeline
import chapter_routes
import model_reports
import model_routes
import project_state
import review_state
import server
from store import Store, Conflict
from test_core import make_epub
from understanding_fixture import fixture


def sample(first,second):
    raw=io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(fixture(False))) as old,zipfile.ZipFile(raw,'w') as new:
        for part in old.infolist():
            data=old.read(part)
            if part.filename in ('OEBPS/chapter.xhtml','OEBPS/chapter2.xhtml'):
                paragraph=second if '2.xhtml' in part.filename else first
                data=('<html xmlns="http://www.w3.org/1999/xhtml"><head><title>試讀</title></head>'
                      '<body><p>'+paragraph+'</p></body></html>').encode()
            new.writestr(part,data)
    return raw.getvalue()


JA='「明日は旅に出ますか？」と少女はたずねた。庭の白い花が揺れていた。'
SIMPLE='这时候她打开电脑，移动鼠标，看见荧幕里的风景，听见窗外传来的声音。'
TRAD='這時候她打開電腦，移動滑鼠，看見螢幕裡的風景，聽見窗外傳來的聲音。'


def tagged(role,backend,model,**options):
    p=dict(backend=backend,model=model,**options)
    return dict(p,**model_routes.describe(role,p))


def profiles():
    return {
        'translation':tagged('translation','chat','sakura-14b-v2-nvfp4-fp8attn-q8embd.gguf',
                             output_mode='sakura',local_only=True,base_url='http://127.0.0.1:8080/v1',
                             protocol='llama_completion',draft_policy='reuse'),
        'understanding':tagged('understanding','codex','gpt-6.2-sol',reasoning_effort='medium',recheck_effort='high'),
        'audit':tagged('audit','antigravity','gemini-4-neon',reasoning_effort='auto'),
        'reference':tagged('reference','chat','qwen4-mtp:128k',local_only=True,output_mode='structured',
                           base_url='http://127.0.0.1:11441/v1',protocol='basalt_chat')
    }


class Roles(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store=Store(tmp.name)
        self.addCleanup(self.store.db.close)
        swap=patch.object(server,'store',self.store)
        swap.start()
        self.addCleanup(swap.stop)
        self.profiles=profiles()

    def join(self,rid):
        thread=book_pipeline.RUNTIME[rid]['thread']
        thread.join(6)
        self.assertFalse(thread.is_alive())
        return self.store.db.execute('SELECT state FROM book_pipelines WHERE id=?',(rid,)).fetchone()[0]

    def test_v4_backup_once_and_preserve_original_job_on_reopen(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as folder:
            old=Store(folder)
            bid=old.import_book(sample(JA,TRAD),'ja','source')
            snap={'translation':dict(backend='codex',model='old'),
                  'understanding':dict(backend='codex',model='previous-long')}
            key=book_pipeline.create(old,bid,snap,[0])
            with old.db:
                old.db.execute('UPDATE library_migrations SET version=4')
                old.db.execute('DROP TABLE local_chapter_routes')
                old.db.execute('DROP TABLE model_reports')
            old.db.close()
            for _ in range(2):
                upgraded=Store(folder)
                try:
                    row=book_pipeline.snapshot(upgraded,bid)[0]
                    self.assertEqual((row['id'],row['state']),(key,'paused'))
                    self.assertEqual(row['config']['translation'],snap['translation'])
                    self.assertEqual(upgraded.db.execute('SELECT MAX(version) FROM library_migrations').fetchone()[0],__import__('migrations').SCHEMA)
                    self.assertFalse(upgraded.rows('SELECT * FROM local_chapter_routes'))
                    self.assertFalse(upgraded.rows('SELECT * FROM model_reports'))
                finally:
                    upgraded.db.close()
            backups=list((Path(folder)/'backups').glob('before-model-roles-*.sqlite'))
            self.assertEqual(len(backups),1)
            restored=sqlite3.connect(backups[0])
            try:
                self.assertEqual(restored.execute('PRAGMA integrity_check').fetchone()[0],'ok')
                self.assertEqual(restored.execute('SELECT MAX(version) FROM library_migrations').fetchone()[0],4)
                self.assertEqual(restored.execute('SELECT state FROM book_pipelines WHERE id=?',(key,)).fetchone()[0],'paused')
            finally:
                restored.close()

    def test_four_roles_and_frozen_recheck(self):
        bid=self.store.import_book(fixture(False),'ja','context')
        p=self.profiles
        project_state.save(self.store,bid,'setup',{'version':0,'data':{'profiles':p,'language_overrides':{'0':'ja'}}})
        saved=project_state.get(self.store,bid,'setup')['data']['profiles']
        self.assertEqual(saved,p)
        self.assertEqual(book_pipeline.profile_for_stage(p,'recheck')['reasoning_effort'],'high')
        self.assertEqual(book_pipeline.profile_for_stage(p,'understand')['reasoning_effort'],'medium')
        self.assertIs(book_pipeline.profile_for_stage(p,'audit'),p['audit'])
        self.assertEqual(book_pipeline.profile_for_stage(p,'resolve')['reasoning_effort'],'medium')
        p['translation']['api_key']='never-persist'
        p['chapter_languages']={'0':'ja'}
        key=book_pipeline.create(self.store,bid,p,[0])
        frozen=book_pipeline.snapshot(self.store,bid)[0]['config']
        self.assertNotIn('reference',frozen)
        self.assertNotIn('never-persist',json.dumps(frozen))
        with self.assertRaises(Conflict):
            book_pipeline.launch(self.store,key,dict(p,chapter_languages={'0':'zh-Hant'}),None)
        with self.assertRaises(Conflict):
            book_pipeline.launch(self.store,key,dict(p,understanding=dict(p['understanding'],recheck_effort='low')),None)
        changed=dict(p,reference=dict(p['reference'],base_url='http://127.0.0.1:15432/v1'))
        seen=[]
        def stop(run,row,config):
            seen.append(set(config))
            book_pipeline.action(self.store,run['id'],'pause')
            return False
        book_pipeline.launch(self.store,key,changed,stop)
        self.assertEqual(self.join(key),'paused')
        self.assertEqual(book_pipeline.snapshot(self.store,bid)[0]['config'],frozen)
        self.assertEqual(len(seen),1)
        self.assertNotIn('reference',seen[0])

    def test_old_snapshots_and_profiles_are_not_upgraded_on_resume(self):
        bid=self.store.import_book(fixture(False),'ja','source')
        old={'translation':dict(backend='codex',model='original'),
             'understanding':dict(backend='codex',model='original-long',reasoning_effort='high')}
        key=book_pipeline.create(self.store,bid,old,[0])
        snap=book_pipeline.snapshot(self.store,bid)[0]['config']
        self.assertEqual(snap['translation'],old['translation'])
        self.assertNotIn('reference',snap)
        self.assertNotIn('chapter_languages',snap)
        seen=[]
        def stop(run,row,config):
            seen.append(config)
            book_pipeline.action(self.store,run['id'],'pause')
            return False
        book_pipeline.launch(self.store,key,dict(snap,reference=self.profiles['reference']),stop)
        self.assertEqual(self.join(key),'paused')
        self.assertEqual(seen,[snap])

    def test_reference_confined_to_local_settings(self):
        ref=self.profiles['reference']
        for change in [dict(base_url='https://example.org/v1'),dict(local_only=False),dict(backend='codex'),
                       dict(output_mode='plain'),dict(api_key='do-not-store'),dict(reasoning_effort='high'),
                       dict(base_url='http://a:b@localhost:1234/v1'),dict(base_url='http://localhost:1234/v1?query=1')]:
            with self.subTest(change=change),self.assertRaises(ValueError):
                project_state.validate({'profiles':{'reference':dict(ref,**change)}},'setup')
        with self.assertRaises(ValueError):model_routes.validate_job(ref)
        with self.assertRaises(ValueError):model_routes.validate_job(dict(ref,task='extract_reference'))
        with self.assertRaises(ValueError):model_routes.validate('translation',dict(ref,profile_role='translation'))
        with self.assertRaises(ValueError):model_routes.validate('translation',dict(self.profiles['translation'],protocol='openai_chat'))
        with self.assertRaises(ValueError):chapter_routes.validate_overrides({'01':'ja'})

    def test_port_never_overrides_explicit_selection(self):
        from draft_wire import native
        from context_plan import initial_budget_config
        from basalt_draft import selected
        p=dict(backend='chat',model='generic',output_mode='structured',base_url='http://localhost:11434/v1',
               protocol='openai_chat',local_only=True)
        self.assertFalse(native(p))
        self.assertNotIn('context_window_tokens',initial_budget_config(p))
        native_p=dict(p,base_url='http://127.0.0.1:15500/v1',protocol='ollama_chat')
        self.assertTrue(native(native_p))
        self.assertEqual(initial_budget_config(native_p)['context_window_tokens'],8192)
        self.assertEqual(model_routes.protocol(dict(native_p,output_mode='sakura',protocol='ollama_generate')),'ollama_generate')
        self.assertEqual(model_routes.protocol(dict(p,output_mode='sakura',protocol='llama_completion')),'llama_completion')
        self.assertTrue(selected(dict(native_p,protocol='basalt_chat',model='qwen4-mtp:128k')))
        self.assertFalse(selected(self.profiles['reference']))

    def test_low_confidence_requires_explicit_overrides_then_two_local_chapters(self):
        bid=self.store.import_book(sample(SIMPLE,TRAD),'ja','source')
        p=self.profiles
        p['understanding']['model']=''
        body={'profiles':p,'scope':'book','language_overrides':{}}
        self.assertTrue(any(c['samples'] for c in server.chapter_languages(bid)))
        with self.assertRaisesRegex(ValueError,'語言'):
            server.pipeline_start(bid,body)
        self.assertFalse(server.jobs())
        body['language_overrides']={'0':'zh-Hans','1':'zh-Hant'}
        with patch.object(server,'Codex',side_effect=AssertionError()),patch.object(server,'translate_api',side_effect=AssertionError()),patch('local_services.launch',side_effect=AssertionError()):
            plan=server.pipeline_preview(bid,body)
            self.assertEqual(plan['long_calls_minimum'],0)
            self.assertEqual(plan['draft_counts']['translate'],2)
            body.update(request_key='local-start-test',preview_revision=plan['preview_revision'])
            rid=server.pipeline_start(bid,body)['id']
            self.assertEqual(self.join(rid),'completed')
            changed=dict(body,language_overrides={'0':'zh-Hant','1':'zh-Hant'})
            with self.assertRaises(Conflict):server.pipeline_start(bid,changed)
            self.assertTrue(server.pipeline_start(bid,body)['reused'])
            self.assertEqual(server.pipeline_preview(bid,dict(body,scope='remaining'))['chapters'],[])
        self.assertTrue(all(j['backend']=='convert' for j in server.jobs()))
        self.assertFalse(self.store.rows('SELECT * FROM request_dispatches'))
        self.assertFalse(self.store.rows('SELECT * FROM pipeline_memory'))
        toc=review_state.projection(self.store,bid)['chapters']
        self.assertTrue(all(c['workflow_complete'] and not c['model_passed'] for c in toc))
        text=[v['text'] for v in self.store.rows('SELECT text FROM revisions r JOIN units u ON r.id=u.selected WHERE u.book=? ORDER BY u.ordinal',(bid,))]
        self.assertIn('電腦',text[0])
        self.assertEqual(text[1],TRAD)
        with self.assertRaisesRegex(ValueError,'多種語言'):
            server.start_job(dict(book=bid,config=p['translation'],scope='book',language_overrides=body['language_overrides']))

    def test_mixed_preview_and_edited_languages_reject_a_stale_start(self):
        bid=self.store.import_book(sample(JA,TRAD),'ja','source')
        body=dict(scope='book',profiles=self.profiles,language_overrides={'1':'zh-Hant'})
        with patch.object(server,'Codex',side_effect=AssertionError()),patch('local_services.launch',side_effect=AssertionError()):
            plan=server.pipeline_preview(bid,body)
            self.assertEqual(plan['chapter_languages'],{'0':'ja','1':'zh-Hant'})
            self.assertEqual(plan['long_calls_minimum'],3)
            self.assertFalse(server.jobs())
            with self.assertRaises(Conflict):
                server.pipeline_start(bid,dict(body,preview_revision=plan['preview_revision'],language_overrides={'0':'zh-Hans','1':'zh-Hant'}))
        self.assertIn('mixed',chapter_routes._classify([JA,TRAD],'mixed'))
        self.assertEqual(chapter_routes._classify(['花。'],'ja')[1],'low')

    def test_chinese_default_no_remote_and_no_rewrite_if_only_changing_effort(self):
        bid=self.store.import_book(make_epub(),'zh-Hans','context')
        q={'profiles':self.profiles,'scope':'book','language_overrides':{}}
        plan=server.pipeline_preview(bid,q)
        self.assertEqual(plan['chapter_languages'],{'0':'zh-Hans'})
        self.assertEqual(self.join(server.pipeline_start(bid,q)['id']),'completed')
        old=self.store.rows('SELECT id,selected,version FROM units')
        self.profiles['understanding']['recheck_effort']='low'
        self.assertEqual(self.join(server.pipeline_start(bid,q)['id']),'completed')
        self.assertEqual(old,self.store.rows('SELECT id,selected,version FROM units'))
        self.assertEqual(len(server.jobs()),1)


    def test_local_first_chapter_cannot_be_used_in_later_japanese_context(self):
        import context_access
        s=self.store
        bid=s.import_book(sample(TRAD,JA),'ja','source')
        first=s.units(bid,0)['items'][0]
        s.edit(first['id'],TRAD,first['version'])
        review_state.verify_unit(s,first['id'],dict(basis=review_state.projection(s,bid)['_unit_basis'][first['id']]))
        following=s.unit(s.units(bid,1)['items'][0]['id'])
        only_second=lambda:context_access.scope(s,bid,[1])
        ctx={0:{'chapter_summary':'僅留本機的摘要','scope_chapters':[0]}}
        # Use a channel that can receive a summary to exercise both sides of the privacy gate.
        draft=tagged('translation','chat','local-structured',output_mode='structured',
                     local_only=True,base_url='http://127.0.0.1:1234/v1')
        draft.update(language='ja',chapter_contexts=ctx)
        sakura=dict(self.profiles['translation'],language='ja',chapter_contexts=ctx)
        # Even before selecting a route, uncertain chapters stay private.
        self.assertFalse(context_access.allowed(only_second(),0))
        self.assertNotIn('previous_chapter_summary',server.assignment('x',0,following,draft,[]))
        with chapter_routes.preview_scope(bid,{'0':'ja'}):
            self.assertTrue(context_access.allowed(only_second(),0))
            self.assertIn('previous_chapter_summary',server.assignment('x',0,following,draft,[]))
            scoped=server.assignment('x',0,following,sakura,[])
            self.assertNotIn('previous_chapter_summary',scoped)
            self.assertNotIn('human_checked_context',scoped)
            self.assertNotIn(ctx[0]['chapter_summary'],json.dumps(scoped,ensure_ascii=False))
        with self.assertRaisesRegex(ValueError,'指定語言'):
            server.pipeline_preview(bid,dict(scope='book',profiles=self.profiles))
        with chapter_routes.preview_scope(bid,{'0':'zh-Hant','1':'ja'}):
            self.assertFalse(context_access.allowed(only_second(),0))
        self.assertFalse(context_access.allowed(only_second(),0))
        body=dict(profiles=self.profiles,scope='chapter',chapters=[0],language_overrides={'0':'zh-Hant'})
        preview=server.pipeline_preview(bid,body)
        self.assertFalse(s.rows('SELECT * FROM local_chapter_routes'))
        self.assertEqual(self.join(server.pipeline_start(bid,dict(body,preview_revision=preview['preview_revision']))['id']),'completed')
        self.assertFalse(context_access.allowed(only_second(),0))
        for profile in (draft,sakura):
            outbound=server.assignment('x',0,following,profile,[])
            self.assertNotIn('previous_chapter_summary',outbound)
            self.assertNotIn(TRAD,json.dumps(outbound,ensure_ascii=False))
        with self.assertRaises(Conflict):
            context_access.require(only_second(),[{'chapter':0}])
        self.assertFalse(server.jobs())

    def test_finalized_japanese_survives_reference_and_thinking_changes_without_dispatch(self):
        s=self.store
        bid=s.import_book(sample(JA,TRAD),'ja','source')
        unit=s.units(bid,0)['items'][0]
        key=unit['id']
        s.edit(key,'「明天出發嗎？」少女問道。庭裡白花搖曳。',unit['version'])
        review_state.verify_unit(s,key,dict(basis=review_state.projection(s,bid)['_unit_basis'][key]))
        revision=s.unit(key)['selected']
        for level,port in [('low',11001),('high',11002)]:
            self.profiles['reference']['base_url']=f'http://127.0.0.1:{port}/v1'
            self.profiles['understanding']['recheck_effort']=level
            self.profiles['audit']['reasoning_effort']=level
            body=dict(profiles=self.profiles,scope='chapter',chapters=[0])
            plan=server.pipeline_preview(bid,body)
            self.assertEqual(plan['long_calls_minimum'],0)
            self.assertEqual(plan['execution_plan'][0]['next_stage'],'done')
            with patch.object(server,'pipeline_execute',side_effect=AssertionError()) as dispatch:
                self.assertEqual(self.join(server.pipeline_start(bid,body)['id']),'completed')
                dispatch.assert_not_called()
            self.assertEqual(s.unit(key)['selected'],revision)
        self.assertFalse(server.jobs())


class Efforts(unittest.TestCase):
    def acp(self,answer):
        c=object.__new__(antigravity.Antigravity)
        c.root=Path('.')
        c.session='fixture'
        states=lambda level:{'configOptions':[
            {'category':'model','id':'m','currentValue':'neon','options':[{'value':'neon'}]},
            {'category':'thought_level','id':'t','currentValue':level,'options':[{'value':'high'},{'value':'low'}]}]}
        def new(mcp):
            c.state=states('high')
            return c.state
        calls=[]
        def call(method,params,**kw):
            calls.append((method,params))
            if method=='session/set_config_option':
                return states(answer)
            return {'stopReason':'end_turn'}
        c.call=call
        c.new=new
        return c,calls

    def test_codex_frozen_effort_reaches_both_requests_and_mismatch_blocks_delivery(self):
        import providers,queue
        p=profiles()
        for stage,effort,session in [('understand','medium','medium'),('recheck','high','high'),('recheck','high','low')]:
            cfg=book_pipeline.profile_for_stage(p,stage)
            c=object.__new__(providers.Codex)
            c.root=Path('.')
            c.reasoning_effort=cfg['reasoning_effort']
            c.catalog=lambda:{'models':[dict(id=cfg['model'],efforts=['low','medium','high'],default_effort='low')]}
            c.events=queue.Queue()
            c.events.put(dict(method='turn/completed',params={'turn':dict(id='test',status='completed',reasoningEffort=effort)}))
            calls=[]
            def invoke(method,params):
                calls.append((method,params))
                if method=='thread/start':
                    return dict(thread=dict(id='t'),model=cfg['model'],reasoningEffort=session)
                if method=='mcpServerStatus/list':
                    return {'data':[{'name':'epub','tools':{'epub_submit_candidates':{}}}]}
                if method=='turn/start':
                    return {'turn':{'id':'test'}}
                raise AssertionError(method)
            c.call=invoke
            with model_reports.observe(cfg) as metrics:
                if session!=effort:
                    with self.assertRaisesRegex(providers.ProviderError,'未套用'):
                        c.translate(cfg['model'],'id',threading.Event(),lambda _:None)
                    self.assertEqual(len(calls),1)
                    self.assertIsNone(metrics['sent'])
                    continue
                c.translate(cfg['model'],'id',threading.Event(),lambda _:None)
            self.assertEqual(calls[0][1]['config']['model_reasoning_effort'],effort)
            self.assertEqual(calls[-1][1]['effort'],effort)
            for field in ('selected','sent','reported','session'):
                self.assertEqual(metrics[field],effort)

    def test_unconfirmed_effort_never_sends_a_prompt(self):
        for level in ['medium','low']:
            c,calls=self.acp('high')
            with self.assertRaises(antigravity.ACPError):
                c.translate('neon','request','base','ephemeral',threading.Event(),lambda _:None,level)
            self.assertFalse(any(op=='session/prompt' for op,args in calls))

    def test_selected_sent_session_and_reported_are_distinct(self):
        c,calls=self.acp('low')
        p=dict(profiles()['audit'],reasoning_effort='low')
        with model_reports.observe(p) as stats:
            c.translate('neon','request','base','ephemeral',threading.Event(),lambda _:None,'low')
        self.assertEqual([row[0] for row in calls],['session/set_config_option','session/prompt'])
        self.assertEqual((stats['selected'],stats['sent'],stats['session'],stats['reported']),('low','low','low',None))
        self.assertNotIn('ephemeral',str(stats))
        with model_reports.observe(profiles()['audit']) as stats:
            c.translate('neon','request','base','ephemeral',threading.Event(),lambda _:None,'auto')
        self.assertEqual((stats['sent'],stats['session'],stats['reported']),(None,'high',None))

    def test_legacy_acp_without_thought_option_rejects_explicit_level(self):
        c,calls=self.acp('low')
        def legacy(mcp):
            c.state={'models':{'currentModelId':'neon','availableModels':[{'modelId':'neon'}]}}
        c.new=legacy
        with self.assertRaises(antigravity.ACPError):
            c.translate('neon','request','base','ephemeral',threading.Event(),lambda _:None,'low')
        self.assertEqual(calls,[])
