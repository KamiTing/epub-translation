"""D04. Same understanding call, independent adoption, publication and resumption."""
import json
import unittest

import book_pipeline as flow
import chapter_products
import fact_memory
import product_links
import review_state
from store import dumps
import test_independent_checks as fixture
import test_resolution_windows as windows


def answer(keys, dependency='c2'):
    value = fixture.graph_reply(keys)
    value['patches'] = [
        dict(unit_id=keys[0], before='涼', after='田中涼', reason='確認指涉人物', evidence='涼、鍵'),
        dict(unit_id=keys[3], before='兩次', after='兩聲', reason='量詞', evidence='二度')]
    value['text_dependencies'] = [dict(unit_id=keys[0], evidence='涼、鍵', claim_refs=[dependency])]
    lines = [dict(id='s1', chapter=0, text='三原涼回答。', claim_refs=['c1']),
             dict(id='s2', chapter=0, text='田中涼說話。', claim_refs=['c2'])]
    value['summary_sentences'] = lines
    value['outline'] = value['chapters'][0]['summary'] = '\n'.join(i['text'] for i in lines)
    return value


class Positions(unittest.TestCase):
    def test_only_exact_issued_positions_and_claims(self):
        facts = {'claims':[{'id':'c1'}]}
        src = {'u':dict(text='他說。他說。')}
        one = dict(unit_id='u', evidence='他', claim_refs=['c1'])
        for bad in [one, dict(one, evidence='她'), dict(one, unit_id='v'),
                    dict(one, start_cp=True, end_cp=1), dict(one, evidence='。他', claim_refs=['c3'])]:
            with self.assertRaises(ValueError):
                product_links.validate([bad], src, facts)
        result = product_links.validate([dict(one, start_cp=3, end_cp=4)], src, facts)
        self.assertEqual(result, [dict(unit_id='u', start_cp=3, end_cp=4, claim_refs=['c1'])])

    def test_omitted_dependency_is_recovered_only_for_new_unambiguous_names(self):
        graph={'entities':[dict(id='e2',kind='person',canonical_source='田中涼',target='田中涼')],'aliases':[]}
        facts={'claims':[dict(id='c2',kind='identity')],'entity_dependencies':{'e2':['c2']}}
        links=[]
        grouped={'u':[(0,1,dict(before='他',after='田中涼',evidence='彼は')),
                      (2,4,dict(before='田中涼。',after='田中涼！',evidence='だ。'))]}
        product_links.from_patches(links,grouped,graph,facts,{'u':dict(text='彼は田中涼だ。')})
        self.assertEqual([(l['start_cp'],l['end_cp'],l['claim_refs']) for l in links],[(0,2,['c2'])])
        self.assertEqual(product_links.blocked(links,{'c2'}),{})

    def test_nested_reductions_do_not_join_unrelated_local_ids(self):
        def link(uid):
            return dict(text_dependencies=[dict(unit_id=uid,start_cp=0,end_cp=2,claim_refs=['c1'])])
        def move(node, refs, action='carried'):
            return dict(source_claim_id='task'+node+':claim:c1', disposition=action, claim_refs=refs)
        result = dict(fact_graph=dict(claims=[dict(id='c1'),dict(id='c2')]),
                      analysis_coverage=[move('4',['c2']),move('1',[], 'deferred'),move('3',[], 'unsupported')])
        middle = dict(analysis_coverage=[move('0',['c1'])])
        records = [(str(i), {}, link(str(i))) for i in range(4)] + [('4',{},middle), ('final',{},result)]
        product_links.merge('plan',records,result)
        links = result['text_dependencies']
        self.assertEqual(links[0]['claim_refs'],['c2'])
        self.assertTrue(links[1]['unresolved'][0].startswith('analysis-deferred:'))
        self.assertEqual(set(product_links.blocked(links,{'c1','c2'})),{'1','2','3'})
        detached = list(product_links.project(result,['0'],'another_review'))
        self.assertIn('0', product_links.blocked(detached, {'c2'}))


class Workflow(unittest.TestCase):
    initialize = fixture.Delivery.initialize
    initial = fixture.Delivery.initial
    run_queue = windows.GraphWorkflow.run_queue

    def setUp(self):
        windows.GraphWorkflow.setUp(self)
        self.reject = set()
        self.dependency = 'c2'
        self.uncertain = ['claims:c2','entities:1','claims:open']

    def provider(self, base, route, payload, *args, **kwargs):
        p = json.loads(self.store.db.execute('SELECT snapshot FROM requests ORDER BY rowid DESC LIMIT 1').fetchone()[0])
        if p.get('resolution_phase'):
            self.assertEqual(p['resolution_phase'],'graph')
            self.packets.append((p['_verification_stage'],p['window_scope']['graph_ids']))
            pause = self.behavior=='partial' and len(self.packets)==1
            val = windows.decisions(p, 1 if pause else None, self.reject)
            if pause:
                run = self.store.db.execute("SELECT id FROM book_pipelines WHERE state='running'").fetchone()[0]
                flow.action(self.store,run,'pause')
        else:
            if not p.get('check_stage'):
                val = answer(self.keys, self.dependency)
            else:
                val = fixture.reply(p,uncertain=self.uncertain)
            self.calls.append(p.get('check_stage','understand'))
        return dict(choices=[dict(message=dict(content=dumps(val)))])

    def selected(self, n):
        return self.store.db.execute('SELECT text FROM revisions WHERE id=?',
                                     (self.store.unit(self.keys[n])['selected'],)).fetchone()[0]

    def result(self, run):
        return json.loads(self.store.db.execute('SELECT result FROM pipeline_chapters WHERE run=?',
                                                (run,)).fetchone()[0])

    def test_graph_pause_keeps_independent_text_and_summaries_and_no_repeated_calls(self):
        first = self.run_queue()
        self.assertEqual(first['state'],'paused',first.get('error'))
        self.assertEqual(len(self.packets),1, first)
        initial_calls = self.calls[:]
        run = first['id']
        result = self.result(run)
        self.assertTrue(result['products']['graph_pending'])
        self.assertEqual(self.selected(3),'鐘響了兩聲。')
        self.assertEqual(self.selected(0),fixture.DRAFTS[0])
        self.assertEqual(list(result['products']['text']['waiting']),[self.keys[0]])
        self.assertEqual(result['products']['memory']['summary_ids'],['s1'])
        self.assertEqual([i['id'] for i in flow.memory(self.store,self.bid)[0]['facts']['claims']],['c1'])
        version = self.store.unit(self.keys[3])['version']
        import server
        from store import Store
        path=self.store.path
        self.store.db.close()
        self.store=Store(path)
        server.store=self.store
        self.addCleanup(self.store.db.close)
        flow.recover(self.store)
        final = self.run_queue(run)
        self.assertEqual(final['state'],'completed_with_warnings',final.get('error') or final['chapters'][0].get('error'))
        self.assertEqual(self.calls,initial_calls)
        self.assertEqual(self.packets[1][1],self.packets[0][1][1:])
        result = self.result(run)
        self.assertEqual(set(result['applied']),{self.keys[0],self.keys[3]})
        self.assertIn('田中涼', self.selected(0))
        self.assertEqual(self.store.unit(self.keys[3])['version'],version)
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM machine_unit_evidence WHERE run=?',(run,)).fetchone()[0],len(self.keys))
        self.assertEqual(result['products']['memory']['summary_ids'],['s1','s2'])
        self.assertEqual(result['products']['memory']['pending_ids'],['claims:open'])
        self.assertEqual(result['products']['text']['state'],'ready')

    def test_changed_draft_blocks_resume_without_overwrite(self):
        first = self.run_queue()
        self.assertEqual(len(self.packets),1)
        with self.store.atomic_write():
            self.store._revision(self.store.unit(self.keys[3]),'已人工修訂。','human',select=True)
        count = len(self.packets)
        state = self.run_queue(first['id'])
        self.assertEqual(state['chapters'][0]['state'],'needs_attention')
        self.assertEqual(self.selected(3),'已人工修訂。')
        self.assertEqual(len(self.packets),count)
        self.assertEqual(self.selected(0),fixture.DRAFTS[0])

    def plan(self):
        import reuse_plan
        return reuse_plan.build(self.store,dict(id='dry',book=self.bid,config=dumps(self.profiles)),0)

    def change(self, key, action):
        view = review_state.projection(self.store,self.bid)
        item = next(i for i in view['issues'] if i['origin'][-1]==key)
        return review_state.decide(self.store,self.bid,item['id'],
                                   dict(action=action,basis=item['basis'],decision_version=item['decision_version']))

    def test_denied_claim_does_not_leak_via_reuse_and_confirmation_can_release(self):
        self.behavior='finish'
        self.reject={'claims:c2'}
        first = self.run_queue()
        self.assertEqual(first['state'],'completed_with_warnings',first.get('error'))
        self.assertEqual(self.selected(0),fixture.DRAFTS[0])
        result = self.result(first['id'])
        self.assertIn(self.keys[0],result['products']['text']['waiting'])
        self.assertEqual(result['products']['memory']['summary_ids'],['s1'])
        issue = next(i for i in review_state.projection(self.store,self.bid)['issues'] if i['unit_id']==self.keys[0])
        self.assertIn('田中涼',issue['reason'])
        self.assertEqual(issue['evidence'],'涼、鍵')
        plan=self.plan()
        self.assertEqual(plan['waiting'][self.keys[0]]['reason'],'claim_dependency')
        self.assertEqual(plan['long_calls'],0)
        before = list(self.calls)
        next_run = self.run_queue()
        self.assertEqual(before,self.calls)
        self.assertEqual(self.selected(0),fixture.DRAFTS[0])
        self.assertIn(self.keys[0], self.result(next_run['id'])['products']['text']['waiting'])
        self.change('claims:c2','dismiss')
        self.assertIn(self.keys[0],self.plan()['waiting'])
        self.change('claims:c2','confirm')
        # The person itself also lacked approval. Neither click alone suffices.
        self.assertIn(self.keys[0],self.plan()['waiting'])
        self.change('entities:1','confirm')
        self.assertEqual(self.selected(0),fixture.DRAFTS[0])
        self.assertNotIn(self.keys[0],self.plan()['waiting'])
        self.assertEqual(self.plan()['long_calls'],0)
        self.assertEqual(self.result(next_run['id'])['products']['memory']['summary_ids'],['s1','s2'])
        self.change('claims:c2','reopen')
        self.assertIn(self.keys[0],self.plan()['waiting'])
        self.change('claims:c2','confirm')
        last=self.run_queue()
        self.assertIn('田中涼',self.selected(0),last['chapters'][0].get('error'))
        self.assertEqual(before,self.calls)
        self.assertEqual(len(self.packets),2)
        self.assertEqual(self.result(last['id'])['products']['memory']['pending_ids'],['claims:open'])
        self.change('claims:c2','reopen')
        # Retraction is scoped, not a request to overwrite anything.
        self.assertEqual(set(self.plan()['waiting']),{self.keys[0]})
        self.assertEqual(self.selected(0),'「田中涼，你有帶鑰匙嗎？」')
        self.assertEqual(self.result(last['id'])['products']['memory']['summary_ids'],['s1'])
        self.assertNotIn('c2',{c['id'] for c in flow.memory(self.store,self.bid)[0]['facts']['claims']})

    def test_reading_a_narrow_scope_never_replaces_other_receipts(self):
        import editions
        self.behavior='finish'
        self.reject={'claims:c2'}
        self.run_queue()
        before = self.calls[:],self.packets[:]
        for n in (4,0,3):
            self.profiles['unit_scope']={'0':dict(units=[self.keys[n]],pieces={})}
            self.run_queue()
            view=review_state.projection(self.store,self.bid)
            self.assertEqual(len(view['issues']),4)
            self.assertTrue(all(i['state']=='warning' for i in view['issues']))
            product=view['chapters'][0]['products']
            self.assertEqual((product['ready'],product['total'],product['dependent']),(5,6,1))
            self.assertEqual(product['summaries'],1)
            self.assertEqual(editions.preview(self.store,self.bid)['publication']['state'],'blocked')
            self.assertEqual(len(flow.memory(self.store,self.bid)[0]['facts']['claims']),1)
        del self.profiles['unit_scope']
        self.assertEqual(set(self.plan()['waiting']),{self.keys[0]})
        self.run_queue()
        self.assertEqual((self.calls,self.packets),before)
        self.assertEqual(self.selected(0),fixture.DRAFTS[0])

    def _separate_edit(self, limited):
        import editions
        from unittest.mock import patch
        self.behavior='finish'
        self.reject={'claims:c2'}
        first=self.run_queue()
        with self.store.atomic_write():
            self.store._revision(self.store.unit(self.keys[5]),'隔天早上，她說本名是里歐。','manual',select=True)
        if limited:
            self.profiles['unit_scope']={'0':dict(units=[self.keys[5]],pieces={})}
        self.uncertain=[]
        empty=dict(contract_version='entity-relations-v3',outline='',chapters=[dict(chapter=0,summary='')],
                   entities=[],aliases=[],relations=[],uncertainties=[],evidence=[],claims=[],
                   summary_sentences=[],patches=[],counter_evidence=[],text_dependencies=[])
        before=len(self.calls)
        with patch(__name__+'.answer',return_value=empty):
            self.run_queue()
        self.profiles.pop('unit_scope',None)
        self.assertEqual(self.calls[before:],['understand','audit','recheck'])
        view=review_state.projection(self.store,self.bid)
        self.assertEqual(len(view['issues']),4)
        self.assertTrue(all(i['origin'][1]==first['id'] for i in view['issues']))
        self.assertEqual(view['chapters'][0]['products']['ready'],5)
        self.assertEqual(editions.preview(self.store,self.bid)['publication']['dependent'],1)
        self.assertEqual(set(self.plan()['waiting']),{self.keys[0]})
        self.change('claims:c2','confirm')
        self.change('entities:1','confirm')
        self.assertEqual(self.plan()['long_calls'],0)
        self.assertFalse(self.plan()['waiting'])
        self.run_queue()
        self.assertEqual(self.selected(0),'「田中涼，你有帶鑰匙嗎？」')
        self.assertEqual(review_state.overview(self.store,self.bid)['chapters'][0]['products']['ready'],6)
        self.change('claims:c2','reopen')
        self.assertEqual(set(self.plan()['waiting']),{self.keys[0]})
        self.assertEqual(editions.preview(self.store,self.bid)['publication']['dependent'],1)
        self.assertEqual(self.selected(0),'「田中涼，你有帶鑰匙嗎？」')
        self.assertEqual(self.calls[before:],['understand','audit','recheck'])

    def test_partial_edit_and_withdrawal_preserve_each_owning_review(self):
        self._separate_edit(True)

    def test_new_check_and_old_dependency_in_same_job_use_their_own_receipts(self):
        self._separate_edit(False)

    def test_quarantined_link_cannot_be_released_by_tampered_votes(self):
        first=self.run_queue()
        with self.store.db:
            self.store.db.execute("UPDATE pipeline_chapters SET audit='{}' WHERE run=?",(first['id'],))
        final=self.run_queue(first['id'])
        self.assertEqual(final['chapters'][0]['state'],'needs_attention')
        self.assertEqual(len(self.packets),1)
        self.assertEqual(self.selected(0),fixture.DRAFTS[0])
        self.assertEqual(self.selected(3),'鐘響了兩聲。')

    def test_missing_dependency_in_partial_receipt_cannot_release_text(self):
        first=self.run_queue()
        with self.store.db:
            result=self.result(first['id'])
            result['products']['text']['waiting']={}
            self.store.db.execute("UPDATE pipeline_chapters SET result=? WHERE run=?",(dumps(result),first['id']))
        final=self.run_queue(first['id'])
        self.assertEqual(final['chapters'][0]['state'],'needs_attention')
        self.assertEqual(len(self.packets),1)
        self.assertEqual(self.selected(0),fixture.DRAFTS[0])

    def test_human_confirmation_and_exact_dependency_navigation(self):
        self.profiles['workflow']=dict(review_mode='human',adoption='automatic')
        first=self.run_queue()
        self.assertFalse(self.packets)
        self.assertEqual(self.selected(3),'鐘響了兩聲。')
        self.assertEqual(self.selected(0),fixture.DRAFTS[0])
        page=review_state.issues(self.store,self.bid,0,'pending',limit=1)
        links=page['items'][0]['claim_links']
        self.assertEqual({i['label'] for i in links},{'田中涼','名字是田中涼'})
        for link in links:
            direct=review_state.issues(self.store,self.bid,0,'all',offset=link['index'],limit=1)
            self.assertEqual(link['id'],direct['items'][0]['id'])
        self.change('entities:1','confirm')
        self.assertFalse(review_state.human_context(self.store,self.bid,0)['items'])
        self.change('claims:c2','confirm')
        self.assertEqual(self.plan()['long_calls'],0)
        self.assertEqual(self.result(first['id'])['products']['memory']['approved_ids'],['c1','c2'])

    def test_uncertain_hypothesis_stays_out_and_human_text_is_advisory_only(self):
        self.behavior='finish'
        self.dependency='open'
        first=self.run_queue()
        self.change('claims:open','confirm')
        self.assertIn(self.keys[0],self.plan()['waiting'])
        self.assertNotIn('open', self.result(first['id'])['products']['memory']['approved_ids'])
        view=review_state.projection(self.store,self.bid)
        review_state.verify_unit(self.store,self.keys[0],{'basis':view['_unit_basis'][self.keys[0]]})
        self.assertNotIn(self.keys[0],self.plan()['waiting'])
        self.assertEqual(self.plan()['long_calls'],0)
        current=review_state.overview(self.store,self.bid)['chapters'][0]
        self.assertTrue(current['text_complete'])
        self.assertEqual(current['products']['advisories'],1)
        self.assertEqual(self.selected(0),fixture.DRAFTS[0])

    def test_publication_runs_on_selected_text_while_graph_remains_open(self):
        import editions
        self.uncertain=['claims:open','entities:0','claims:c1']
        first=self.run_queue()
        self.assertEqual(first['state'],'paused',first.get('error'))
        current=review_state.overview(self.store,self.bid)['chapters'][0]
        self.assertTrue(current['text_complete'])
        self.assertFalse(current['memory_complete'])
        preview=editions.preview(self.store,self.bid)
        # Graph work does not veto independent prose. While the run is
        # paused, the selected versions still lack final semantic receipts.
        gate=preview['publication']
        self.assertEqual((gate['dependent'],gate['text_pending'],gate['completeness']['blocked']),(0,0,0))
        self.assertEqual((gate['state'],gate['completeness']['unchecked']),('confirm',len(self.keys)))
        body=dict(request_key='independent-export',preview_revision=preview['revision'])
        with self.assertRaisesRegex(ValueError,'語意未核對'):
            editions.create(self.store,self.bid,body)
        body['acknowledge_saved']=True
        edition=editions.create(self.store,self.bid,body)
        self.assertEqual(edition['publication']['state'],'verified')
        self.assertTrue(edition['publication']['toc'])
        before=editions.file_bytes(self.store,edition['id'])
        last=self.run_queue(first['id'])
        self.assertEqual(last['state'],'completed_with_warnings')
        updated=editions.preview(self.store,self.bid)
        self.assertEqual(updated['publication']['selection'],gate['selection'])
        self.assertEqual(updated['publication']['state'],'ready_for_check')
        self.assertEqual(updated['publication']['completeness']['verified'],len(self.keys))
        self.assertNotEqual(updated['revision'],preview['revision'])
        self.assertEqual(edition['publication']['completeness']['unchecked'],len(self.keys))
        self.assertEqual(editions.file_bytes(self.store,edition['id']),before)
        self.assertEqual(editions.create(self.store,self.bid,body)['id'],edition['id'])
        self.assertEqual(edition['publication']['memory_pending'],3)
        self.assertEqual(editions.preview(self.store,self.bid)['publication']['memory_pending'],1)

    def test_only_linked_text_blocks_formal_edition_and_draft_stays_frozen(self):
        import editions
        first=self.run_queue()
        preview=editions.preview(self.store,self.bid)
        self.assertEqual(preview['publication']['dependent'],1)
        self.assertEqual(preview['publication']['state'],'blocked')
        body=dict(request_key='export-held-draft',preview_revision=preview['revision'])
        import server
        with self.assertRaises(ValueError):
            server.export(self.bid,dict(acknowledge_saved=True))
        with self.assertRaises(ValueError):
            server.export(self.bid,dict(draft=True,acknowledge_saved=True))
        self.assertTrue(server.export(self.bid,dict(body,draft=True,acknowledge_saved=True))['data'])
        with self.assertRaises(ValueError):
            editions.create(self.store,self.bid,dict(body,acknowledge_saved=True))
        with self.assertRaises(ValueError):
            editions.create(self.store,self.bid,dict(body,draft=True))
        draft=editions.create(self.store,self.bid,dict(body,acknowledge_saved=True,draft=True))
        self.assertEqual(draft['publication']['state'],'draft')
        before=editions.file_bytes(self.store,draft['id'])
        self.run_queue(first['id'])
        self.assertEqual(editions.preview(self.store,self.bid)['publication']['state'],'ready_for_check')
        self.assertEqual(editions.file_bytes(self.store,draft['id']),before)
        with self.assertRaises(windows.Conflict):
            editions.create(self.store,self.bid,dict(body,request_key='old-cannot-publish'))


class SeparateOutputs(unittest.TestCase):
    def test_saved_leaf_links_remain_qualified_after_a_real_window_restart(self):
        from unittest.mock import patch
        import test_scene_pipeline as scene
        import chapter_review
        sample = scene.SceneExecution()
        sample.setUp()
        self.addCleanup(sample.doCleanups)
        self.addCleanup(sample.tearDown)
        original = scene.response
        def with_links(packet):
            reply = original(packet)
            if not packet.get('analysis_reports'):
                ev=reply['evidence'][0]
                reply['text_dependencies']=[dict(unit_id=ev['unit_id'],evidence=ev['quote'],start_cp=ev['start_cp'],end_cp=ev['end_cp'],claim_refs=['c1','c2'])]
            return reply
        with patch.object(scene,'response',side_effect=with_links):
            count=scene.replay(sample)['coverage']['windows']
        result=chapter_review.list_results(sample.s,sample.s.books()[0]['id'])[0]['data']
        self.assertEqual(len(result['text_dependencies']),count)
        self.assertTrue(all(link['claim_refs']==['c1'] for link in result['text_dependencies']))
        self.assertEqual({link['unresolved'][0] for link in result['text_dependencies']},
                         {i['id'] for i in result['analysis_deferred']})

    def test_unrelated_pending_claim_does_not_veto_confirmed_volume_signal(self):
        import test_volume_plan as volume
        import volume_plan
        case=volume.Volumes()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.record(3,'ending','arc_closed')
        db=case.db
        db.execute("UPDATE pipeline_chapters SET state='completed_with_warnings' WHERE chapter=3")
        self.assertEqual(volume_plan.signals(case.store,'b'),{})
        p=dict(version=chapter_products.VERSION,review='review3',graph_pending=False)
        db.execute('UPDATE pipeline_chapters SET result=? WHERE chapter=3',(dumps(dict(products=p)),))
        self.assertEqual(volume_plan.signals(case.store,'b')[3]['ending'][0],'arc_closed')
        fact_memory.reject(case.store,'review3',['c2'])
        self.assertEqual(volume_plan.signals(case.store,'b'),{})
