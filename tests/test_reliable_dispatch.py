"""Interrupt at real transaction boundaries. No model service or credentials."""
from pathlib import Path
from unittest.mock import patch
import io
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import zlib
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
import book_pipeline
import chapter_review
import dispatch_state as state
import http_dispatch
import providers
import recovery_work
import server
import understanding
from store import Store,uid,dumps,Conflict
from understanding_fixture import fixture


class StopProcess(BaseException):
    pass


def message(text='星霧之都。',reason='stop'):
    return dict(choices=[dict(finish_reason=reason,message=dict(content=text,reasoning_content='not_for_disk'))],
                usage=dict(prompt_tokens=17,completion_tokens=8,ignored='not_for_disk'),
                headers={'X-Ignore':'not_for_disk'})


def transport(raw):
    if not isinstance(raw,bytes):
        raw=dumps(raw).encode()
    return io.BytesIO(raw)


class Recovery(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.seed(tmp.name)

    def seed(self,directory):
        self.root=Path(directory)
        self.store=Store(self.root)
        self.old=server.store
        server.store=self.store
        self.addCleanup(setattr,server,'store',self.old)
        self.addCleanup(lambda:self.store.db.close())
        self.book=self.store.import_book(fixture(),'ja','source')
        self.units=self.store.units(self.book)['items']
        self.u=next(u for u in self.units if u['source_text'].startswith('春人は星霧'))
        self.cfg=dict(backend='chat',language='ja',task='translate',model='sample-model',
                      base_url='http://localhost:17000/v1',local_only=True,output_mode='plain')
        self.sent=[]

    def restart(self):
        self.store.db.close()
        self.store=Store(self.root)
        server.store=self.store
        book_pipeline.recover(self.store)

    def job(self,**kwargs):
        cfg=dict(self.cfg,**kwargs)
        jid=uid()
        persisted={k:v for k,v in cfg.items() if k not in ('api_key','_analysis_snapshot')}
        with self.store.db:
            self.store.db.execute('INSERT INTO jobs(id,book,config,state,total,created) VALUES(?,?,?,?,?,?)',
                                  (jid,self.book,dumps(persisted),'queued',1,time.time()))
        server.controls[jid]=dict(cancel=threading.Event(),pause=threading.Event(),finished=False)
        self.addCleanup(server.controls.pop,jid,None)
        self.jid=jid
        return cfg

    def run_work(self,config,reply,*,unit=None):
        def open_request(request,timeout):
            self.sent.append(json.loads(request.data))
            return reply(request) if callable(reply) else transport(reply)
        with patch('providers.urllib.request.build_opener') as opener:
            opener.return_value.open.side_effect=open_request
            server.worker(self.jid,[unit or self.u['id']],config,[])
        return dict(self.store.db.execute('SELECT * FROM jobs WHERE id=?',(self.jid,)).fetchone())

    def request(self):
        return dict(self.store.db.execute('SELECT * FROM requests WHERE job=?',(self.jid,)).fetchone())

    def interrupt(self,reply=None,*,before=False,at=1,**kwargs):
        at+=len(self.sent)
        receive=http_dispatch.Journal.receive
        def crash(journal,*args):
            if len(self.sent)!=at:
                return receive(journal,*args)
            if not before:
                receive(journal,*args)
            raise StopProcess()
        with patch.object(http_dispatch.Journal,'receive',crash),self.assertRaises(StopProcess):
            self.run_work(self.job(**kwargs),reply or message())
        self.restart()
        return self.request()['id']

    def offline(self):
        with patch('providers.urllib.request.build_opener',side_effect=AssertionError('network during recovery')) as network:
            result=server.recover_dispatches(self.jid)['results']
            self.assertFalse(network.called)
        return result

    def pending(self):
        items=server.dispatches(self.book)['pending']
        self.assertEqual(len(items),1,items)
        return items[0]

    def choice(self,row):
        return dict(epoch=row['epoch'],job=row['job'],state=row['state'],attempts=[a['id'] for a in row['attempts']])

    def test_success_after_durable_reply_no_reprompt_no_double_usage(self):
        rid=self.interrupt(api_key='unused_fictional_key')
        self.assertEqual(self.pending()['state'],'stored')
        with self.assertRaises(state.DeliveryUnknown):
            state.require_scope_ready(self.store,self.book,{},self.u['id'])
        raw=bytes(self.store.db.execute('SELECT answer FROM dispatch_answers').fetchone()[0])
        self.assertNotIn(b'not_for_disk',zlib.decompress(raw))
        self.assertNotIn(b'unused_fictional_key',zlib.decompress(raw))
        self.assertEqual(self.offline()[0]['state'],'recovered')
        self.assertEqual(self.offline(),[])
        self.assertEqual(server.dispatch_recover(self.book,rid)['results'][0]['state'],'recovered')
        self.assertTrue(self.request()['receipt'])
        self.assertEqual(len(self.store.revisions(self.u['id'])),1)
        self.assertEqual(self.store.db.execute('SELECT done FROM jobs WHERE id=?',(self.jid,)).fetchone()[0],1)
        self.assertIsNone(self.store.db.execute('SELECT answer FROM dispatch_answers').fetchone()[0])
        data=[json.loads(r[0]) for r in self.store.db.execute('SELECT data FROM model_usage WHERE request=?',(rid,))]
        self.assertEqual(len(data),1)
        self.assertEqual((data[0]['input_tokens'],data[0]['output_tokens']),(17,8))
        meta=data[0]['http_input']
        self.assertEqual((meta['round'],meta['state']),(1,'reply'))
        self.assertGreater(meta['body_bytes'],0)
        self.assertEqual(len(self.sent),1)

    def test_stale_response_and_expiry_are_not_permission_to_overwrite(self):
        rid=self.interrupt()
        self.store.edit(self.u['id'],'人工定案',0)
        self.assertEqual(self.offline()[0]['state'],'changed')
        self.assertEqual(self.store.revisions(self.u['id'])[0]['text'],'人工定案')
        self.assertFalse(self.request()['receipt'])
        with self.store.db:
            state.expire(self.store,time.time()+state.RETENTION+10)
        self.assertEqual(self.pending()['state'],'expired')
        self.assertIsNone(self.store.db.execute('SELECT answer FROM dispatch_answers WHERE request=?',(rid,)).fetchone()[0])
        self.assertEqual(self.offline()[0]['state'],'expired')
        with self.assertRaises(state.DeliveryUnknown):
            state.require_job_ready(self.store,self.jid)

    def test_unknown_after_receive_before_commit_cancellation_and_explicit_decision(self):
        rid=self.interrupt(before=True)
        self.assertEqual(self.offline()[0]['state'],'unknown')
        row=self.pending()
        self.assertEqual(row['state'],'started')
        state.require_scope_ready(self.store,self.book,{},self.units[-1]['id'])
        with self.assertRaises(state.DeliveryUnknown):
            state.require_scope_ready(self.store,self.book,{},self.u['id'])
        with self.store.db:
            self.store.db.execute("UPDATE jobs SET state='cancelled',epoch=epoch+1 WHERE id=?",(self.jid,))
        self.assertEqual(self.offline()[0]['state'],'cancelled')
        current=self.pending()
        self.assertTrue(current['cancelled'])
        decision=dict(self.choice(row),decision='abandon',accept_duplicate_cost=True,reason='已核對')
        with self.assertRaises(Conflict):
            server.abandon_dispatch(self.book,rid,decision)
        decision.update(self.choice(current))
        with self.assertRaises(ValueError):
            server.abandon_dispatch(self.book,rid,dict(decision,accept_duplicate_cost=False))
        with self.assertRaises(Conflict):
            server.abandon_dispatch(self.book,rid,dict(decision,attempts=[]))
        with self.assertRaises(Conflict):
            server.abandon_dispatch('another-book',rid,decision)
        self.assertFalse(server.abandon_dispatch(self.book,rid,decision)['sent'])
        self.assertEqual(server.dispatches(self.book)['pending'],[])
        self.assertEqual(server.dispatches(self.book)['history'][0]['decision'],'已核對')
        self.assertEqual(len(self.sent),1)
        with self.assertRaises(Conflict):
            server.submit(rid,'晚到')
        with self.assertRaises(Conflict):
            http_dispatch.Journal(self.store,rid,'translate').receive(decision['attempts'][0],'chat/completions',message(),'')
        state.require_scope_ready(self.store,self.book,{},self.u['id'])
        self.assertIsNone(self.store.unit(self.u['id'])['selected'])
        final=self.run_work(self.job(),message())
        self.assertEqual(final['state'],'completed',final.get('error'))
        self.assertEqual(len(self.sent),2)

    def test_crash_between_selection_and_receipt_rolls_back_then_reuses_fragment(self):
        self.store.db.execute("""CREATE TEMP TRIGGER stop_receipt BEFORE UPDATE OF receipt ON requests
                               BEGIN SELECT RAISE(ABORT,'disk failure'); END""")
        result=self.run_work(self.job(),message())
        self.assertEqual(result['state'],'failed',result)
        self.restart()
        self.assertEqual(self.pending()['state'],'checkpoint')
        self.assertFalse(self.store.revisions(self.u['id']))
        self.assertEqual(self.offline()[0]['state'],'recovered')
        self.assertEqual(len(self.store.revisions(self.u['id'])),1)
        self.assertEqual(len(self.sent),1)

    def test_transport_failure_classes_and_no_error_page_retention(self):
        for response,expected in [(b'not_for_disk html','invalid_json'),(b'x'*(http_dispatch.LIMIT+1),'too_large'),
                ({'error':'not_for_disk'},'invalid_envelope'),(message('Bearer forbidden_message'),'invalid_envelope'),
                (message('unused_fictional_key'),'invalid_envelope')]:
            with self.subTest(expected=expected):
                row=self.run_work(self.job(api_key='unused_fictional_key'),response)
                self.assertEqual(row['state'],'failed')
                self.assertNotIn('not_for_disk',row['error'])
                hist=server.dispatches(self.book)
                self.assertEqual(hist['pending'],[])
                self.assertEqual(hist['history'][0]['outcome'],expected)
        def rejected(request):
            raise urllib.error.HTTPError(request.full_url,502,'not_for_disk',{},None)
        self.run_work(self.job(),rejected)
        self.assertEqual(server.dispatches(self.book)['history'][0]['outcome'],'http_502')
        def short(request):
            stream=transport(message())
            stream.headers={'Content-Length':'20000'}
            return stream
        self.run_work(self.job(),short)
        self.assertEqual(self.pending()['state'],'started')
        self.assertFalse(self.store.db.execute('SELECT 1 FROM dispatch_answers WHERE answer IS NOT NULL').fetchone())

    def test_truncated_input_is_not_a_valid_reply_even_after_restart(self):
        rid=self.interrupt(dict(message(),input_truncated=True))
        self.assertEqual(self.pending()['attempts'][0]['outcome'],'input_truncated')
        self.assertEqual(self.offline()[0]['state'],'integrity')
        self.restart()
        self.assertEqual(self.offline()[0]['state'],'integrity')
        self.assertEqual(len(self.sent),1)
        self.assertFalse(self.request()['receipt'])
        self.assertFalse(self.store.revisions(self.u['id']))

    def test_responses_and_rejected_json_replay_without_a_transport(self):
        answer=dict(status='completed',output=[dict(type='message',content=[dict(type='output_text',text='星霧之都。')])],
                    usage=dict(input_tokens=9,output_tokens=5))
        self.interrupt(answer,backend='responses')
        self.assertEqual(self.offline()[0]['state'],'recovered')
        self.assertEqual(self.store.revisions(self.u['id'])[0]['text'],'星霧之都。')
        self.u=self.units[0]
        self.interrupt(message('malformed'),output_mode='structured')
        self.assertNotEqual(self.offline()[0]['state'],'recovered')
        self.assertFalse(self.request()['receipt'])
        self.assertFalse(self.store.revisions(self.u['id']))
        self.assertTrue(self.pending())
        self.assertEqual(len(self.sent),2)

    @patch('local_services.probe',return_value=('ready',[]))
    def test_sakura_checkpoint_only_continue_missing_child_after_confirmation(self,probe):
        # Parent output limit, first child validated, second not sent yet.
        def local(request):
            body=self.sent[-1]
            text=body['prompt'].split('将下面的日文文本翻译成中文：',1)[1].split('<|im_end|>',1)[0]
            return transport(dict(content=text,stop_type='limit' if len(self.sent)==1 else 'eos',
                                  tokens_predicted=6,tokens_evaluated=12))
        old=http_dispatch.Journal.begin_http
        def halt(journal,*args):
            if len(self.sent)==2:raise StopProcess()
            return old(journal,*args)
        with patch.object(http_dispatch.Journal,'begin_http',halt),self.assertRaises(StopProcess):
            self.run_work(self.job(output_mode='sakura',local_only=False),local)
        self.restart()
        self.assertEqual(len(self.sent),2)
        self.assertEqual(self.offline()[0]['state'],'partial')
        self.assertEqual(self.offline()[0]['state'],'partial')
        row=self.pending()
        self.assertEqual(row['state'],'partial')
        with self.assertRaises(ValueError):
            server.continue_dispatch(self.book,row['request'],self.choice(row))
        def send(request,timeout):
            self.sent.append(json.loads(request.data))
            return local(request)
        with patch('providers.urllib.request.build_opener') as opener:
            opener.return_value.open.side_effect=send
            server.continue_dispatch(self.book,row['request'],dict(self.choice(row),send_missing=True))
            end=time.monotonic()+6
            while not server.controls[self.jid]['finished'] and time.monotonic()<end:
                time.sleep(.02)
        self.assertTrue(self.request()['receipt'],self.store.rows('SELECT state,error FROM jobs'))
        self.assertEqual(len(self.sent),3)
        self.assertEqual(len({body['prompt'] for body in self.sent}),3)
        self.assertEqual(len(self.store.rows('SELECT * FROM model_usage WHERE job=?',(self.jid,))),3)
        self.assertEqual(server.dispatches(self.book)['pending'],[])

    def test_lookup_reply_and_second_round_replayed_without_duplicate_charge(self):
        chapters=[c['id'] for c in understanding.chapter_index(self.store,self.book) if c['title']=='出発']
        for chapter in understanding.prepare(self.store,self.book,chapters,80000,[])['source_chapters']:
            for row in chapter['units']:
                u=self.store.unit(row['unit_id'])
                self.store.edit(u['id'],'初稿'+u['source_text'],u['version'])
        snap=chapter_review.prepare(self.store,self.book,chapters,80000,[])
        self.u=self.store.unit(next(iter(chapter_review.units(snap))))
        key=self.u['id']
        value={'overview':'大綱','chapters':[{'chapter':c,'summary':'摘要'} for c in chapters],
               'relationships':[],'uncertainties':'','terms':[],'issues':[],'expand_check':False}
        def reply(request):
            return transport(message(dumps(dict(need_source=[dict(unit_id=key,offset=1)]) if len(self.sent)==1 else value)))
        rid=self.interrupt(reply,at=2,task='review_chapters',output_mode='legacy',_analysis_snapshot=snap)
        calls=lambda:len(self.store.rows("SELECT * FROM review_access WHERE request=? AND kind='lookup_call'",(rid,)))
        self.assertEqual(calls(),1)
        self.assertEqual(self.offline()[0]['state'],'recovered')
        self.assertEqual(calls(),1)
        self.assertEqual(len(self.sent),2)
        self.assertEqual(len(self.store.rows('SELECT * FROM model_usage WHERE request=?',(rid,))),2)
        self.assertEqual(len(self.store.rows('SELECT * FROM chapter_reviews WHERE request=?',(rid,))),1)
        self.assertFalse(self.store.rows('SELECT * FROM dispatch_access WHERE request=?',(rid,)))

    def test_all_three_review_stages_resume_from_receipts(self):
        import test_book_pipeline as fixtures
        self.bid=self.book
        self.chapters=[c['id'] for c in understanding.chapter_index(self.store,self.book) if c['title']=='出発']
        profile=dict(backend='chat',model='long',base_url='http://localhost:17000/v1',max_source_chars=80000)
        self.profiles={'translation':dict(backend='chat',model='small'),'understanding':profile,'audit':dict(profile,model='audit')}
        self.calls=[]
        self.fail_once=self.reject_units=self.uncertain_entities=False
        def reply(request,timeout):
            body=json.loads(request.data)
            self.sent.append(body)
            return transport(fixtures.PipelineTests.model(self,None,None,body))
        receive=http_dispatch.Journal.receive
        def halt(journal,*args):
            receive(journal,*args)
            raise OSError('halt after persistence')
        with patch.object(server,'translate_api',side_effect=lambda cfg,snap:fixtures.PipelineTests.initial(self,cfg,snap)), \
             patch('providers.urllib.request.build_opener') as opener,patch.object(http_dispatch.Journal,'receive',halt):
            opener.return_value.open.side_effect=reply
            run=fixtures.PipelineTests.launch(self)
            for n,stage in enumerate(('understand','audit','recheck'),1):
                first=fixtures.PipelineTests.wait(self,run)
                self.assertEqual(first['state'],'paused',first.get('error'))
                self.assertEqual(len(self.sent),n,first.get('error'))
                self.assertEqual(self.pending()['stage'],stage)
                self.restart()
                recovered=server.pipeline_recover(self.book,run)
                self.assertEqual(recovered['jobs'][0]['results'][0]['state'],'recovered')
                self.assertFalse(server.pipeline_recover(self.book,run)['jobs'])
                self.assertEqual(len(self.sent),n)
                book_pipeline.launch(self.store,run,self.profiles,server.pipeline_execute)
            last=fixtures.PipelineTests.wait(self,run)
            self.assertTrue(last['state'].startswith('completed'),last.get('error'))
            self.assertEqual(len(self.sent),3)
            self.assertEqual(len([v for v in self.calls if v[0]=='translate']),len(self.store.units(self.book,self.chapters[0])['items']))

    def test_tampered_fragments_and_changed_rules_must_not_authorize_a_request(self):
        self.store.db.execute("""CREATE TEMP TRIGGER fail_receipt BEFORE UPDATE OF receipt ON requests
                               BEGIN SELECT RAISE(ABORT,'interrupt'); END""")
        self.run_work(self.job(),message())
        self.restart()
        self.assertEqual(self.pending()['state'],'checkpoint')
        with patch('inline_draft.bind',return_value={'_format_rules':[dict(source='changed')]}):
            self.assertEqual(self.offline()[0]['state'],'changed')
        with self.store.db:
            self.store.db.execute('DELETE FROM translation_fragments')
        self.assertEqual(self.offline()[0]['state'],'changed')
        self.assertEqual(len(self.sent),1)
        self.assertFalse(self.request()['receipt'])

    def test_overlapping_jobs_prepared_before_transport_are_still_serialized(self):
        self.interrupt(before=True)
        r=self.request()
        self.job()
        with self.store.atomic_write():
            next_id=uid()
            self.store.db.execute('INSERT INTO requests VALUES(?,?,?,?,?,NULL)',
                  (next_id,self.jid,0,r['unit'],r['snapshot']))
            with self.assertRaises(state.DeliveryUnknown):
                state.event(self.store,next_id,'started')
        self.assertEqual(len(self.sent),1)

    def test_remote_chat_completion_without_mcp_submission_keeps_its_hold(self):
        for i,backend in enumerate(('external','antigravity','codex')):
            with self.subTest(backend=backend):
                self.u=self.units[i]
                with patch('external_mcp.wait_for_result'),patch('antigravity.Antigravity'),patch('server.Codex') as codex:
                    codex.return_value.__enter__.return_value.last_output='ok'
                    codex.return_value.__enter__.return_value.turn_id=None
                    outcome=self.run_work(self.job(backend=backend),message())
                self.assertEqual(outcome['state'],'failed')
                self.assertEqual(self.offline()[0]['state'],'unknown')
                self.assertFalse(self.request()['receipt'])
                with self.assertRaises(state.DeliveryUnknown):
                    state.require_scope_ready(self.store,self.book,{},self.u['id'])
        self.assertEqual(len(server.dispatches(self.book)['pending']),3)
        self.assertEqual(self.sent,[])

    def codex_drop(self,after_receipt=False):
        from types import SimpleNamespace
        def respond(model,rid,*args,**kwargs):
            c.remote_callback('codex','test-thread',None)
            c.remote_callback('codex','test-thread','test-turn')
            scope=next(s for s in server.scopes.values() if s['request']==rid)
            req=SimpleNamespace(state=SimpleNamespace(scope=scope))
            body=dict(name='epub_submit_candidates',arguments=dict(request_id=rid,text='春人從星霧之都出發了。賢者雷是他的師父。'))
            if after_receipt:
                self.assertTrue(server.mcp_call(body,req)['saved'])
                raise providers.ProviderError('lost completion')
            with patch.object(server,'submit',side_effect=ConnectionError('lost before commit')):
                server.mcp_call(body,req)
        with patch.object(server,'Codex') as client,patch.object(server,'archive_saved_chats'):
            c=client.return_value.__enter__.return_value
            c.origin,c.principal,c.usage,c.turn_id='workshop-v1-test','me',None,'test-turn'
            c.translate.side_effect=respond
            result=self.run_work(self.job(backend='codex'),message())
            c.translate.assert_called_once()
        return result

    def test_codex_interruption_before_receipt_uses_original_scoped_mcp_body(self):
        self.assertEqual(self.codex_drop()['state'],'failed')
        rid=self.request()['id']
        self.restart()
        item=state.remote_attempts(self.store,self.jid)[0]
        self.assertEqual((item['origin'],item['principal']),('workshop-v1-test','me'))
        with self.assertRaises(Conflict),self.store.atomic_write():
            state.bind_remote(self.store,rid,item['attempt'],'codex','test-thread','test-turn',
                              identity=('workshop-v1-another','other'))
        with self.assertRaises(state.DeliveryUnknown):state.require_scope_ready(self.store,self.book,{},self.u['id'])
        with patch.object(server,'Codex',side_effect=AssertionError('no history needed')),patch.object(server,'archive_saved_chats'):
            self.assertEqual(self.offline()[0]['state'],'recovered')
            self.assertEqual(self.offline(),[])
            self.assertEqual(server.dispatch_recover(self.book,rid)['results'][0]['state'],'recovered')
        self.assertEqual(self.store.db.execute('SELECT count(*) FROM request_dispatches').fetchone()[0],1)
        self.assertIsNone(self.store.db.execute('SELECT payload FROM dispatch_codex').fetchone()[0])
        self.assertEqual(len(self.store.revisions(self.u['id'])),1)

    def test_codex_committed_receipt_wins_over_lost_completion(self):
        job=self.codex_drop(after_receipt=True)
        self.assertEqual((job['state'],job['done']),('completed',1))
        self.restart()
        self.assertEqual(self.offline(),[])
        self.assertEqual(len(self.store.revisions(self.u['id'])),1)

    def test_codex_journal_cannot_override_edit_or_expiry_and_account_mismatch(self):
        self.codex_drop()
        self.restart()
        key=self.u['id']
        with self.store.atomic_write():
            self.store.db.execute('UPDATE units SET version=version+1 WHERE id=?',(key,))
        with patch.object(server,'Codex',side_effect=AssertionError('local verification only')):
            self.assertEqual(self.offline()[0]['state'],'unknown')
        self.assertFalse(self.store.revisions(key))
        with self.store.atomic_write():state.expire(self.store,time.time()+state.RETENTION+10)
        self.assertIsNone(self.store.db.execute('SELECT payload FROM dispatch_codex').fetchone()[0])
        with patch.object(server,'Codex',side_effect=ValueError('wrong account')) as attempt:
            self.assertEqual(self.offline()[0]['state'],'unknown')
        self.assertEqual(attempt.call_args.kwargs['history']['origin'],'workshop-v1-test')
        with self.assertRaises(state.DeliveryUnknown):state.require_scope_ready(self.store,self.book,{},key)
        self.assertFalse(self.request()['receipt'])

    def test_missing_codex_candidate_preserves_hold_after_terminal_turn(self):
        cfg=self.job(backend='codex')
        rid=uid()
        with self.store.db:
            self.store.db.execute("UPDATE jobs SET state='failed' WHERE id=?",(self.jid,))
            self.store.db.execute('INSERT INTO requests VALUES(?,?,?,?,?,NULL)',
                                  (rid,self.jid,0,self.u['id'],dumps(dict(unit_id=self.u['id']))))
            attempt=state.event(self.store,rid,'started')
            state.bind_remote(self.store,rid,attempt,'codex','thread','turn')
        server.controls[self.jid]['finished']=True
        with patch.object(server,'Codex'),patch('dispatch_recovery.inspect_codex',return_value=dict(state='terminal',candidates=[])):
            self.assertEqual(self.offline()[0]['state'],'unknown')
            self.assertEqual(self.pending()['attempts'][0]['remote_status'],'terminal')
            with self.store.db:
                self.store.db.execute("UPDATE jobs SET state='cancelled',epoch=1 WHERE id=?",(self.jid,))
            self.assertEqual(self.offline()[0]['state'],'cancelled')
            self.assertTrue(self.pending()['cancelled'])
        self.assertFalse(self.store.revisions(self.u['id']))
