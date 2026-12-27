import json,tempfile,time,unittest
from unittest.mock import MagicMock,patch
import dispatch_recovery,dispatch_state,server,understanding,chapter_review,book_pipeline
from providers import CodexRpcError
from store import Store,uid,dumps,Conflict
from understanding_fixture import fixture

class RecoveryTests(unittest.TestCase):
    def test_archive_only_single_completed_turn_with_exact_saved_body(self):
        import hashlib
        remote={'thread_id':'work-thread','turn_id':'work-turn','request':'r',
                'receipt':json.dumps({'saved':True,'hash':hashlib.sha256(b'accepted').hexdigest()})}
        client=MagicMock()
        verdict={'sole_turn':True,'remote_status':'completed','candidates':['accepted']}
        with patch.object(dispatch_recovery,'inspect_codex',return_value=verdict):
            self.assertTrue(dispatch_recovery.archive_saved(client,remote))
        client.call.assert_called_once_with('thread/archive',{'threadId':'work-thread'},30)
        client.reset_mock()
        for changed in ({'sole_turn':False},{'remote_status':'inProgress'},{'candidates':['different']}):
            with patch.object(dispatch_recovery,'inspect_codex',return_value=dict(verdict,**changed)):
                self.assertFalse(dispatch_recovery.archive_saved(client,remote))
        self.assertFalse(dispatch_recovery.archive_saved(client,dict(remote,receipt=None)))
        client.call.assert_not_called()
    def test_read_only_exact_turn_and_tool_request_binding(self):
        client=MagicMock();remote={'thread_id':'t','turn_id':'v','request':'r'}
        good={'type':'mcpToolCall','server':'epub','tool':'epub_submit_candidates','arguments':{'request_id':'r','text':'candidate'}}
        client.call.return_value={'data':[{'id':'v','status':'completed','items':[dict(good,server='other'),dict(good,arguments={'request_id':'wrong','text':'bad'}),good,{'type':'agentMessage','text':'not a receipt'}]}]}
        result=dispatch_recovery.inspect_codex(client,remote)
        self.assertEqual(result['candidates'],['candidate'])
        client.call.assert_called_once_with('thread/turns/list',{'threadId':'t','itemsView':'full','limit':8},60)
        client.call.return_value['data'][0]['status']='inProgress'
        self.assertEqual(dispatch_recovery.inspect_codex(client,remote)['state'],'running')
    def test_missing_remote_id_never_guesses_or_starts_turn(self):
        client=MagicMock()
        self.assertEqual(dispatch_recovery.inspect_codex(client,{'thread_id':'t'})['state'],'unknown')
        client.call.assert_not_called()
    def test_paginated_history_and_legacy_fallback_never_guess_supplied_text(self):
        remote=dict(thread_id='t',turn_id='v',request='r')
        tool=dict(type='mcpToolCall',server='epub',tool='epub_submit_candidates')
        turn=dict(id='v',status='completed',items=[
            dict(tool,arguments=None),dict(tool,arguments=json.dumps(dict(request_id='r',text='ok')))])
        client=MagicMock()
        client.call.side_effect=[dict(data=[dict(turn,id='other')],nextCursor='next'),dict(data=[turn])]
        result=dispatch_recovery.inspect_codex(client,remote)
        self.assertEqual(result['candidates'],['ok'])
        self.assertFalse(result['sole_turn'])
        self.assertEqual(client.call.call_args.args[1]['cursor'],'next')
        client.call.side_effect=[CodexRpcError({'code':-32601}),dict(thread=dict(id='t',turns=[turn]))]
        self.assertTrue(dispatch_recovery.inspect_codex(client,remote)['sole_turn'])
        client.call.assert_called_with('thread/read',{'threadId':'t','includeTurns':True},60)
        client.call.side_effect=[dict(data=[],nextCursor='loop')]*2
        with self.assertRaises(Conflict):dispatch_recovery.inspect_codex(client,remote)
        self.assertTrue(all(call.args[0] in ('thread/read','thread/turns/list') for call in client.call.call_args_list))
    def test_recovered_tool_submission_uses_normal_save_contract(self):
        with tempfile.TemporaryDirectory() as folder:
            store=Store(folder);old=server.store;server.store=store
            try:
                book_pipeline.recover(store);bid=store.import_book(fixture(),'ja','source')
                chapters=[c['id'] for c in understanding.chapter_index(store,bid) if c['title']=='出発']
                source=understanding.prepare(store,bid,chapters,80000,[])
                for c in source['source_chapters']:
                    for row in c['units']:
                        u=store.unit(row['unit_id']);store.edit(u['id'],'初稿'+u['source_text'],u['version'])
                snap=chapter_review.prepare(store,bid,chapters,80000,[])
                jid,rid=uid(),uid();anchor=next(iter(chapter_review.units(snap)))
                # API backend lets this focused test isolate save guards from
                # Codex's separate mandatory page-read contract.
                with store.db:
                    store.db.execute("INSERT INTO jobs(id,book,config,state,total,created) VALUES(?,?,?,'failed',1,?)",(jid,bid,dumps({'backend':'chat','model':'m','task':'review_chapters'}),time.time()))
                    store.db.execute('INSERT INTO requests VALUES(?,?,?,?,?,NULL)',(rid,jid,0,anchor,dumps(snap)))
                    attempt=dispatch_state.event(store,rid,'started');dispatch_state.bind_remote(store,rid,attempt,'codex','thread','turn')
                value={'overview':'大綱','chapters':[{'chapter':c,'summary':'摘要'} for c in chapters],'relationships':[],'uncertainties':'','terms':[],'issues':[],'expand_check':False}
                remote={'state':'terminal','remote_status':'completed','candidates':[dumps(value),'invalid JSON']}
                with patch.object(server,'Codex') as client,patch.object(dispatch_recovery,'inspect_codex',return_value=remote):
                    result=server.recover_dispatches(jid)
                self.assertEqual(result['results'][0]['state'],'recovered')
                self.assertEqual(store.db.execute('SELECT COUNT(*) FROM chapter_reviews').fetchone()[0],1)
                self.assertEqual(dispatch_state.unknown(store,jid),[])
                self.assertEqual(server.recover_dispatches(jid),{'results':[]})
                with store.db:store.db.execute("UPDATE jobs SET state='cancelled' WHERE id=?",(jid,))
                with self.assertRaises(Conflict):server.recover_dispatches(jid)
            finally:server.store=old;store.db.close()
