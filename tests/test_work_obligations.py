"""E01. Real host, database and window executors with synthetic model replies."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'core'))
import test_book_pipeline as suite
from test_model_roles import sample, JA
import book_pipeline as flow
import chapter_review
import drafts
import editions
import finalization
import receipt_scope
import review_provider
import review_state
import reuse_plan
import server
import work_obligations
from store import Conflict, Store, dumps


class Obligations(unittest.TestCase):
    def initial(self, config, snap):
        reply = json.loads(suite.PipelineTests.initial(self, config, snap))
        reply['text'] = '初稿：' + self.translations[snap['source_text']]
        return dumps(reply)

    answer = suite.PipelineTests.model
    wait = suite.PipelineTests.wait
    tearDown = suite.PipelineTests.tearDown

    def setUp(self):
        suite.PipelineTests.setUp(self)
        raw = ['ルナは夜明け前に戻った。', '北風が吹き始めた。', '古い橋を渡り、丘に着いた。',
               '赤い花が三つ咲いていた。', '手紙を届けに行った。', 'ルナは先に帰った。']
        self.translations = dict(zip(raw, ['露娜在黎明前回來了。', '北風開始吹了。', '過了古橋，來到山丘上。',
                                           '三朵紅花盛開了。', '去送信了。', '露娜先回去了。'], strict=True))
        self.bid = self.store.import_book(sample('</p><p>'.join(raw), JA), 'ja', 'source')
        self.ids = [u['id'] for u in self.store.units(self.bid, 0)['items']]
        self.assertEqual(len(self.ids), len(raw))
        self.inputs = []
        self.partial = False
        self.startMock = patch.object(server,'translate_api',side_effect=self.initial)
        self.reviewMock = patch.object(review_provider,'api_call',side_effect=self.capture)
        for p in (self.startMock,self.reviewMock):
            p.start()
            self.addCleanup(p.stop)

    def capture(self,base,route,payload,*args,**kw):
        snap = json.loads(payload['messages'][-1]['content'].rsplit('\n',1)[-1])
        stage = snap.get('check_stage','understand')
        self.inputs.append((stage,list(chapter_review.units(snap))))
        answer = self.answer(base,route,payload,*args,**kw)
        if stage == 'audit' and self.partial:
            self.partial = False
            msg = answer['choices'][0]['message']
            rows = json.loads(msg['content'])['decisions']
            msg['content'] = dumps(dict(decisions=rows[:1],remaining_ids=[d['id'] for d in rows[1:]]))
            flow.action(self.store,flow.active(self.store,self.bid)['id'],'pause')
        return answer

    def scope(self, ids):
        self.profiles['unit_scope'] = {'0':dict(units=ids,pieces={})}

    def plan(self):
        return reuse_plan.build(self.store,dict(book=self.bid,id='preview',config=dumps(self.profiles)),0)

    def preview(self):
        return server.pipeline_preview(self.bid,dict(profiles=self.profiles,chapters=[0]))

    def execute(self,stop=None):
        def callback(run,row,profiles):
            if row['stage']==stop:
                raise ValueError('測試中止')
            return server.pipeline_execute(run,row,profiles)
        self.calls.clear()
        self.inputs.clear()
        run = flow.create(self.store,self.bid,self.profiles,[0])
        flow.launch(self.store,run,self.profiles,callback)
        report = self.wait(run)
        if stop:
            self.assertEqual(report['state'],'paused',report['error'])
            self.assertEqual(report['error'],'測試中止')
        return report

    def verify(self,key):
        review_state.verify_unit(self.store,key,dict(
            basis=review_state.projection(self.store,self.bid)['_unit_basis'][key]))

    def stale(self,key,person=False):
        self.store.edit(key,'僅供人工核對的舊稿。',0)
        self.verify(key)
        self.store.save_term(self.bid,dict(source='ルナ' if person else '夜明け',
                                          target='露娜' if person else '黎明',kind='人物' if person else '術語'))
        self.assertEqual(finalization.status(self.store,self.store.unit(key))['state'],'stale')
        return self.store.unit(key)['selected']

    def test_one_read_view_for_human_decisions_and_no_repeated_suffix_queries(self):
        for k in self.ids:
            self.store.edit(k,'已人工確認。',0)
            self.verify(k)
        review_state.projection(self.store,self.bid)
        seen=[]
        writes=self.store.db.total_changes
        self.store.db.set_trace_callback(seen.append)
        try:
            report=self.preview()
        finally:
            self.store.db.set_trace_callback(None)
        self.assertEqual(report['counts']['reused'],len(self.ids))
        self.assertEqual(report['long_calls_minimum'],0)
        self.assertEqual(self.store.db.total_changes,writes)
        self.assertFalse(self.store.db.in_transaction)
        queries=[s.lower() for s in seen if 'from human_decisions' in s.lower()]
        self.assertEqual(len(queries),1,queries)
        self.assertNotIn('created>',queries[0])
        self.assertFalse(server.translate_api.called)
        self.assertFalse(self.inputs)

    def test_new_preview_detects_peer_edit_without_changing_inflight_snapshot(self):
        import planning_inputs
        for k in self.ids:
            self.store.edit(k,'已人工確認。',0)
            self.verify(k)
        peer=Store(self.store.path)
        try:
            original=planning_inputs.BookInputs.chapter
            writes=[]
            def edit_during_read(inputs,chapter):
                if not writes:
                    writes.append(peer.edit(self.ids[0],'新稿。',1))
                return original(inputs,chapter)
            with patch.object(planning_inputs.BookInputs,'chapter',edit_during_read):
                current=self.preview()
            self.assertEqual(current['counts']['reused'],len(self.ids))
            self.assertEqual(len(writes),1)
            updated=self.preview()
            self.assertEqual(updated['counts']['waiting'],1)
            self.assertEqual(updated['counts']['reused'],len(self.ids)-1)
            self.assertEqual(self.store.unit(self.ids[0])['selected'],writes[0])
        finally:
            peer.db.close()

    def test_two_derivatives_must_prove_both_sets_even_on_the_same_parent_review(self):
        finished=self.execute()
        self.assertEqual(finished['state'],'completed')
        rid=self.store.db.execute('SELECT review FROM pipeline_chapters WHERE run=?',
                                  (finished['id'],)).fetchone()[0]
        # Localize a later change to the second group without dropping the
        # first group just because both came from one review.
        groups=[dict(stage='understand',reads=[key],targets=[key]) for key in self.ids]
        proof=dict(obligations=dict(dependencies=dict(version=receipt_scope.VERSION,groups=groups)))
        with self.store.db:
            self.store.db.execute('UPDATE pipeline_chapters SET result=? WHERE run=?',
                                  (dumps(proof),finished['id']))
            self.store.db.execute("UPDATE units SET data=json_set(data,'$.source_sha256',?) WHERE id=?",
                                  ('2'*64,self.ids[-1]))
        links=[dict(review=rid,run=finished['id'],units=[key]) for key in (self.ids[-1],self.ids[0])]
        receipt_scope.verify_origins(self.store,self.bid,{'_unit_origins':links[1:]})
        with self.assertRaisesRegex(Conflict,'已改變'):
            receipt_scope.verify_origins(self.store,self.bid,{'_unit_origins':links})

    def test_synthesis_keeps_reads_from_completed_children_only(self):
        import memory_pages, stage_windows
        stage_windows.setup(self.store)
        rows=[dict(chapter=i,graph={'clue':word}) for i,word in enumerate(('小舟','塔','鐘'))]
        packet=dict(_book=self.bid,_memory_catalog=memory_pages.pin(self.store,self.bid,rows))
        db=self.store.db
        for n,word in enumerate(('小舟','塔','鐘')):
            request='test-'+str(n)
            receipt=dumps(dict(saved=True,review_id='fragment:'+request))
            db.execute("INSERT INTO requests VALUES(?,?,0,NULL,'{}',?)",(request,request,receipt))
            state='completed' if n!=1 else 'superseded'
            db.execute("INSERT INTO stage_tasks VALUES('plan',?,'{}',?,?,?)",
                       (n,state,request,receipt))
            db.execute('INSERT INTO memory_page_reads VALUES(?,?,?,0,1,1)',
                       (request,packet['_memory_catalog']['id'],word))
        receipt_scope.pin_lookups(self.store,None,packet,plan='plan')
        self.assertEqual(packet['_read_memory_chapters'],[0,2])
        # The current, not-yet-completed synthesis may have used another page.
        receipt_scope.pin_lookups(self.store,'test-1',packet,plan='plan')
        self.assertEqual(packet['_read_memory_chapters'],[0,1,2])
        packet['_memory_catalog']=memory_pages.pin(self.store,self.bid,rows[:1])
        with self.assertRaises(Conflict):
            receipt_scope.pin_lookups(self.store,None,packet,plan='plan')

    def test_waiting_is_local_while_preview_execute_export_and_reopen_agree(self):
        key = self.ids[0]
        previous = self.stale(key)
        preview = self.preview()
        self.assertEqual([preview['counts'][k] for k in ('processing','waiting','reused')],[5,1,0])
        plan = preview['execution_plan'][0]
        self.assertEqual(plan['awaiting_confirmation'],[key])
        self.assertEqual(plan['obligations']['rows'][0]['next_action'],'await_human')
        run = self.execute()
        self.assertEqual(run['state'],'completed_with_issues',run['error'])
        self.assertEqual([k for stage,k in self.calls if stage=='translate'],self.ids[1:])
        self.assertEqual(self.inputs,[(stage,self.ids[1:]) for stage in ('understand','audit','recheck')])
        for r in self.store.db.execute("SELECT snapshot FROM requests"):
            self.assertNotIn(key,r[0])
            self.assertNotIn('僅供人工核對的舊稿',r[0])
        result = run['chapters'][0]['result']
        self.assertEqual(result['awaiting_confirmation'],[key])
        self.assertNotIn(key,result['reused_units'])
        self.assertEqual(result['obligations']['required'],['audit','recheck'])
        self.assertEqual(len(result['obligations']['checks']),5)
        self.assertEqual(self.store.unit(key)['selected'],previous)
        self.assertEqual(editions.preview(self.store,self.bid)['pending'],1)
        self.store.db.close()
        self.store = server.store = Store(self.tmp.name)
        self.assertEqual(self.preview()['counts']['reused'],5)
        self.assertEqual(self.execute()['state'],'completed_with_issues')
        self.assertEqual(self.calls,[])
        self.verify(key)
        self.assertTrue(review_state.overview(self.store,self.bid)['chapters'][0]['workflow_complete'])
        self.assertEqual(self.execute()['state'],'completed')
        self.assertEqual(self.calls,[])

    def test_equal_creation_times_show_latest_work_after_confirmation(self):
        # Fast reuse-only passes can share one system-clock tick on Windows.
        self.stale(self.ids[0])
        earlier=self.execute()
        self.assertEqual(earlier['state'],'completed_with_issues')
        self.verify(self.ids[0])
        self.execute()
        self.assertFalse(self.calls)
        with self.store.db:
            self.store.db.execute("UPDATE book_pipelines SET created=123 WHERE book=?",(self.bid,))
        newest=self.store.db.execute("SELECT id FROM book_pipelines WHERE book=? ORDER BY rowid DESC LIMIT 1",(self.bid,)).fetchone()[0]
        current=flow.snapshot(self.store,self.bid)[0]
        self.assertEqual(current['id'],newest)
        self.assertEqual(current['state'],'completed')
        self.assertEqual(self.preview()['counts']['reused'],6)

    def test_equal_decision_times_respect_reopen_and_reconfirmation(self):
        import planning_inputs
        key=self.ids[0]
        self.store.edit(key,'露娜回來了。',0)
        self.verify(key)
        with self.store.db:
            self.store.db.execute("""INSERT INTO human_decisions(id,book,issue,basis,action,note,item,created)
                SELECT 'reopened',book,'finding',basis,'reopen','',item,created
                FROM human_decisions WHERE book=? AND issue=?""",(self.bid,'unit:'+key))
        def check(state):
            self.assertEqual(finalization.status(self.store,self.store.unit(key))['state'],state)
            self.assertEqual(planning_inputs.BookInputs(self.store,self.bid).chapter(0).status(key)['state'],state)
            self.assertEqual(review_state.overview(self.store,self.bid)['chapters'][0]['human_verified'],
                             int(state=='finalized'))
        check('reopened')
        self.verify(key)
        with self.store.db:
            self.store.db.execute("UPDATE human_decisions SET created=123 WHERE book=?",(self.bid,))
        check('finalized')

    def test_waiting_cannot_be_overridden_by_force_or_machine(self):
        key = self.ids[0]
        selected = self.stale(key)
        self.profiles['workflow'] = dict(review_mode='machine')
        for mode in ('reuse','reunderstand','retranslate'):
            self.profiles['translation']['draft_policy'] = mode
            result = self.execute()
            self.assertEqual(result['state'],'completed_with_issues',result['error'])
            self.assertEqual(result['chapters'][0]['progress']['awaiting_confirmation'],1)
            self.assertNotIn(('translate',key),self.calls)
            self.assertTrue(all(key not in packet for _,packet in self.inputs))
            self.assertEqual(self.store.unit(key)['selected'],selected)

    def test_disputed_identity_and_unrelated_draft(self):
        key = self.ids[0]
        self.stale(key,True)
        plan = self.preview()['execution_plan'][0]
        self.assertEqual(plan['awaiting_confirmation'],[key,self.ids[-1]])
        self.assertEqual(plan['waiting_reasons'][self.ids[-1]]['depends_on'],[key])
        result = self.execute()
        self.assertEqual(result['state'],'completed_with_issues',result['error'])
        self.assertEqual(self.inputs[0][1],self.ids[1:-1])
        self.verify(key)
        self.assertEqual(self.preview()['counts']['processing'],1)

    def test_temporary_edit_blocks_only_its_own_unit(self):
        key = self.ids[2]
        drafts.save(self.store,key,dict(version=0,data=dict(text='編輯暫存',version=0)))
        self.assertEqual(self.plan()['waiting'][key]['reason'],'working_copy')
        run = self.execute()
        self.assertEqual(run['chapters'][0]['result']['awaiting_confirmation'],[key])
        self.assertEqual(drafts.get(self.store,key)['data']['text'],'編輯暫存')
        self.assertTrue(all(key not in packet for _,packet in self.inputs))

    def test_pause_reopen_resume_still_excludes_waiting_unit(self):
        self.stale(self.ids[0])
        run = self.execute('audit')
        self.store.db.close()
        self.store = server.store = Store(self.tmp.name)
        self.calls.clear()
        flow.launch(self.store,run['id'],self.profiles,server.pipeline_execute)
        result = self.wait(run['id'])
        self.assertEqual(result['state'],'completed_with_issues',result['error'])
        self.assertEqual([s for s,_ in self.calls],['audit','recheck'])
        self.assertEqual(result['chapters'][0]['result']['awaiting_confirmation'],self.ids[:1])

    def test_shrink_verified_scope_uses_only_selected_input(self):
        self.scope(self.ids[:4])
        run = self.execute('recheck')
        flow.action(self.store,run['id'],'cancel')
        self.scope(self.ids[1:3])
        self.assertEqual(self.plan()['next_stage'],'recheck')
        report = self.execute()
        self.assertEqual(report['state'],'completed',report['error'])
        self.assertEqual(self.inputs,[('recheck',self.ids[1:3])])
        snap=json.loads(self.store.db.execute('SELECT snapshot FROM requests ORDER BY rowid DESC LIMIT 1').fetchone()[0])
        self.assertEqual(set(snap['_sources']),set(self.ids[1:3]))
        self.assertNotIn(self.store.unit(self.ids[0])['source_text'],dumps(chapter_review.public(snap)))
        self.execute()
        self.assertFalse(self.calls)

    def test_expand_incomplete_scope_and_recheck_all(self):
        self.scope(self.ids[1:3])
        run = self.execute('recheck')
        flow.action(self.store,run['id'],'cancel')
        self.scope(self.ids[:4])
        self.profiles['understanding']['max_source_chars'] = 42000
        report = self.execute()
        self.assertEqual(report['state'],'completed',report['error'])
        self.assertEqual([k for s,k in self.calls if s=='translate'],[self.ids[0],self.ids[3]])
        self.assertEqual(self.inputs,[('understand',self.ids[0:1]+self.ids[3:4]),
                                     ('audit',self.ids[0:1]+self.ids[3:4]),('recheck',self.ids[:4])])
        self.execute()
        self.assertEqual(self.calls,[])

    def test_partial_understanding_after_cancel_keeps_receipted_window_across_repacking(self):
        import analysis_windows
        def split(snap,config):
            return [analysis_windows.scope(snap,self.ids[:3]),
                    analysis_windows.scope(snap,self.ids[3:])]
        def pause(base,route,payload,*args,**kw):
            response=self.capture(base,route,payload,*args,**kw)
            msg=response['choices'][0]['message']
            value=json.loads(msg['content'])
            value.update(contract_version='entity-relations-v3',outline='',patches=[],
                         evidence=[],claims=[],summary_sentences=[],chapters=[dict(chapter=0,summary='')])
            msg['content']=dumps(value)
            flow.action(self.store,flow.active(self.store,self.bid)['id'],'pause')
            return response
        self.reviewMock.stop()
        with patch.object(review_provider,'api_call',side_effect=pause):
            with patch.object(analysis_windows,'plan',side_effect=split):
                first=self.execute()
            self.assertEqual(first['state'],'paused',first['error'])
            self.assertEqual(self.inputs,[('understand',self.ids[:3])])
            flow.action(self.store,first['id'],'cancel')
            # A larger budget would normally pack all six positions together.
            self.profiles['understanding']['max_source_chars']=95000
            windows=self.preview()['execution_plan'][0]['analysis_windows']
            self.assertEqual(windows['retained_windows'],1,windows)
            self.assertEqual([w['retained'] for w in windows['windows']],[True,False])
            second=self.execute()
            self.assertEqual(second['state'],'paused',second['error'])
            self.assertEqual(self.inputs,[('understand',self.ids[3:])])
            tasks=self.store.rows("""SELECT t.job FROM stage_tasks t JOIN stage_window_plans p
                ON t.plan=p.id WHERE p.stage='understand' AND t.state='completed' ORDER BY t.rowid""")
            self.assertEqual(len(tasks),3)
            self.assertEqual(tasks[0]['job'],tasks[1]['job'])

    def test_partial_audit_cross_run_reuses_receipted_items_only(self):
        self.partial=True
        run=self.execute()
        self.assertEqual(run['state'],'paused',run['error'])
        flow.action(self.store,run['id'],'cancel')
        self.profiles['understanding']['max_source_chars']=45000
        result=self.execute()
        self.assertEqual(result['state'],'completed',result['error'])
        self.assertEqual(self.inputs,[('audit',self.ids[1:]),('recheck',self.ids)])
        votes=result['chapters'][0]['result']['obligations']['checks']
        self.assertEqual(set(votes),{'unit:'+i for i in self.ids})
        self.assertTrue(all(len(row)==2 for row in votes.values()))

    def test_added_name_rechecks_just_the_two_matching_units(self):
        self.execute()
        self.store.save_term(self.bid,dict(source='ルナ',target='露娜',kind='人物'))
        self.assertEqual(self.preview()['counts']['processing'],2)
        self.assertEqual(self.execute()['state'],'completed')
        self.assertEqual(self.inputs,[(s,[self.ids[0],self.ids[5]]) for s in ('understand','audit','recheck')])

    def test_stale_preview_cannot_launch_after_draft_change(self):
        preview=self.preview()
        drafts.save(self.store,self.ids[2],dict(version=0,data=dict(text='手改中',version=0)))
        with self.assertRaises(Conflict):
            server.pipeline_start(self.bid,dict(profiles=self.profiles,chapters=[0],
                                                preview_revision=preview['preview_revision']))
        self.assertFalse(self.calls)

    def test_protection_added_while_paused_retires_only_the_old_cursor(self):
        run = self.execute('audit')
        first = self.ids[0]
        selected = self.store.unit(first)['selected']
        self.verify(first)
        self.store.save_term(self.bid, dict(source='夜明け',target='黎明',kind='術語'))
        self.assertEqual(finalization.status(self.store,self.store.unit(first))['state'],'stale')
        self.store.db.close()
        self.store = server.store = Store(self.tmp.name)
        self.inputs.clear()
        self.calls.clear()
        flow.launch(self.store,run['id'],self.profiles,server.pipeline_execute)
        result = self.wait(run['id'])
        self.assertEqual(result['state'],'completed_with_issues',result.get('error'))
        self.assertEqual(self.store.unit(first)['selected'], selected)
        self.assertEqual(self.inputs, [(stage,self.ids[1:]) for stage in ('understand','audit','recheck')])
        self.assertEqual(result['chapters'][0]['result']['awaiting_confirmation'],[first])
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM analysis_plans WHERE result IS NOT NULL").fetchone()[0],2)
        self.assertFalse(any(stage=='translate' for stage,_ in self.calls))

    def test_context_edit_invalidates_only_the_delivered_scope_and_keeps_the_drafts(self):
        self.scope(self.ids[:3])
        self.assertEqual(self.execute()['state'],'completed')
        self.scope(self.ids[3:])
        self.assertEqual(self.execute()['state'],'completed')
        self.scope(self.ids)
        self.assertEqual(self.preview()['counts']['processing'],0)
        # Change one host-side source version in a synthetic fixture. Every
        # window in the first selection read that source. The second did not.
        with self.store.db:
            self.store.db.execute("UPDATE units SET data=json_set(data,'$.source_sha256',?) WHERE id=?",
                                  ('1'*64,self.ids[1]))
        p = self.plan()
        self.assertEqual(p['targets'],self.ids[:3])
        self.assertEqual(p['drafts']['translate'],[])
        self.assertEqual(self.execute()['state'],'completed')
        self.assertEqual(self.inputs,[(stage,self.ids[:3]) for stage in ('understand','audit','recheck')])

    def test_retained_receipts_and_new_work_have_different_next_steps(self):
        self.scope(self.ids[1:3])
        r = self.execute('recheck')
        flow.action(self.store,r['id'],'cancel')
        from test_hierarchy import pick
        selection=pick(self.store,self.bid,rows=[(0,n) for n in range(4)])
        p=server.pipeline_preview(self.bid,dict(scope='hierarchy',selection=selection,profiles=self.profiles))
        rows=p['execution_plan'][0]['obligations']['rows']
        self.assertEqual([r['next_action'] for r in rows],['translate','recheck','recheck','translate'])
        self.assertEqual(p['counts']['carried_analysis'],2)
        self.assertEqual(rows[1]['checked'],{'audit':'approved'})
        self.assertEqual(rows[1]['required'],['audit','recheck'])

    def test_proof_read_set_keeps_both_support_and_counter_evidence(self):
        a,b,c=self.ids[:3]
        packet=dict(draft_chapters=[dict(units=[dict(unit_id=a)])],_scene_read=[a],
                    proofs={'fact':dict(support=[dict(unit_id=b)],counter=[dict(unit_id=c)])})
        group=receipt_scope.packet_group('audit',packet)
        self.assertEqual(group['targets'],[a])
        self.assertEqual(set(group['reads']),{a,b,c})

    def test_manual_revision_after_both_checks_clears_only_its_own_issue(self):
        self.assertEqual(self.execute()['state'],'completed')
        key = self.ids[0]
        self.store.edit(key,'這是我校定的章名。',self.store.unit(key)['version'])
        self.assertGreater(editions.preview(self.store,self.bid)['pending'],0)
        self.verify(key)
        view=review_state.overview(self.store,self.bid)
        self.assertEqual(view['pending'],0)
        self.assertTrue(view['chapters'][0]['workflow_complete'])
        self.assertFalse(view['chapters'][0]['model_passed'])
        self.assertEqual(editions.preview(self.store,self.bid)['pending'],0)
        self.assertEqual(self.preview()['counts']['processing'],0)
        self.assertEqual(self.execute()['state'],'completed')
        self.assertEqual(self.calls,[])
        key2 = self.ids[1]
        self.store.edit(key2,'這段還在修訂。',self.store.unit(key2)['version'])
        self.assertGreater(editions.preview(self.store,self.bid)['pending'],0)
        self.assertEqual(self.plan()['targets'], [key2])

    def test_retired_example_keeps_only_proven_independent_completed_positions(self):
        from reuse_evidence import fingerprint
        import reference_examples
        a,b=self.ids[:2]
        snap={'draft_chapters':[{'units':[dict(unit_id=k) for k in (a,b)]}],
              '_reference_pins':[dict(book=self.bid,unit=a)]}
        groups=[dict(stage='understand',targets=[a],reads=[a],examples=[fingerprint(snap['_reference_pins'][0])]),
                dict(stage='understand',targets=[b],reads=[b])]
        ledger=dict(obligations=dict(dependencies=dict(version=receipt_scope.VERSION,groups=groups)))
        def auth(store,book,packet):
            if packet.get('_reference_pins'):
                raise Conflict('測試撤回譯例')
        with patch.object(reference_examples,'guard',side_effect=auth):
            check=lambda result:receipt_scope.invalid_units(self.store,self.bid,'test',snap,result)
            self.assertEqual(check(ledger),{a})
            self.assertEqual(check({}),{a,b})
            groups.append(dict(stage='audit',targets=[b],reads=[a,b]))
            self.assertEqual(check(ledger),{a,b})

    def test_scope_dependency_includes_neighbors_and_propagates_across_stages(self):
        snap={'draft_chapters':[{'units':[dict(unit_id=i) for i in self.ids]}]}
        a,b,c,d,e,f=self.ids
        groups=[dict(stage='understand',targets=[a,b],reads=[a,b,c]),
                dict(stage='understand',targets=[d,e,f],reads=[d,e,f]),
                dict(stage='audit',targets=[d],reads=[b,d]),
                dict(stage='recheck',targets=[e],reads=[d,e])]
        self.assertEqual(receipt_scope.affected(snap,dict(version=receipt_scope.VERSION,groups=groups),{c}),{a,b,c,d,e})
        self.assertEqual(receipt_scope.affected(snap,{}, {c}),set(self.ids))


if __name__ == '__main__':
    unittest.main()
