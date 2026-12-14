"""P3a/P3b. Real storage, planning, execution and restarts. No external services."""
import json
import unittest
from unittest.mock import patch

import test_work_obligations as suite
from test_model_roles import sample, JA
import book_pipeline as flow
import check_coverage as coverage
import check_windows
import review_provider
import review_state
import server
import workflow_policy
from store import Conflict, dumps


class Coverage(unittest.TestCase):
    def setUp(self):
        c = self.c = suite.Obligations()
        c.setUp()
        self.addCleanup(c.doCleanups)
        self.addCleanup(c.tearDown)
        self.db = c.store.db
        self.setup_book()

    def setup_book(self, n=10, *, custom=None, mode='human'):
        c = self.c
        pairs = [('秋の波は静かに浜辺へ寄せては返した。朝日が窓から差していた。'+chr(12354+i),
                  '秋日的海浪在岸邊靜靜地來來回回，朝陽從窗外照進來。'+chr(19968+i))
                 for i in range(n)]
        if custom:
            pairs[:len(custom)] = custom
        c.bid = c.store.import_book(sample('</p><p>'.join(a for a,b in pairs),JA),'ja','source')
        keys = self.ids = [r['id'] for r in c.store.units(c.bid,0)['items']]
        self.assertEqual(len(keys), n)
        for uid,(_,text) in zip(keys,pairs):
            c.store.revision(c.store.unit(uid),text,'模型',select=True,expected=0)
        self.cfg = c.profiles['workflow'] = dict(sampling={'percent':20},review_mode=mode)

    def saved(self, report):
        return dict(self.db.execute("SELECT * FROM pipeline_chapters WHERE run=?",(report['id'],)).fetchone())

    def ledger(self, report):
        return json.loads(self.saved(report)['recheck'])['coverage']

    def calls(self):
        return [(s,len(t)) for s,t in self.c.inputs]

    def reject(self,*args,**kw):
        c = self.c
        answer = c.capture(*args,**kw)
        if c.inputs[-1][0]=='recheck' and sum(s=='recheck' for s,_ in c.inputs)==1:
            msg = answer['choices'][0]['message']
            value = json.loads(msg['content'])
            value['decisions'][0]['verdict']='rejected'
            msg['content']=dumps(value)
        return answer

    def complete(self):
        report = self.c.execute()
        self.assertEqual(report['state'],'completed',report['error'])
        return report

    def test_all_switches_and_legacy_default(self):
        for first,second in ((False,False),(True,False),(False,True),(True,True)):
            with self.subTest(first=first, second=second):
                self.setup_book()
                self.cfg.update(audit=first,recheck=second)
                report=self.complete()
                self.assertEqual(self.calls(),[('understand',10)]+([('audit',10)] if first else [])
                                 +([('recheck',2 if first else 10)] if second else []))
                self.assertEqual(bool(report['chapters'][0]['progress'].get('selection')),first and second)
                if not first and not second:
                    self.assertFalse(report['chapters'][0]['result']['obligations']['checks'])
        self.setup_book()
        self.cfg.pop('sampling')
        self.complete()
        self.assertEqual(self.calls(),[('understand',10),('audit',10),('recheck',10)])

    def test_extra_validation_and_invalid_percent(self):
        for spec in ({'percent':0},{'percent':True},{'percent':101},{'percent':20,'extra':{'a':' '}},
                     {'percent':20,'forced':True},{'percent':10,'extra':{'x':'x'*161}}):
            with self.assertRaises(ValueError):
                workflow_policy.normalize({'sampling':spec})

    def test_raise_only_delta_after_reuse_in_both_modes(self):
        for mode in ('human','machine'):
            with self.subTest(mode=mode):
                self.setup_book(mode=mode)
                first=self.complete()
                self.assertEqual(self.calls(),[('understand',10),('audit',10),('recheck',2)])
                p=first['chapters'][0]['progress']
                self.assertEqual((p['unchanged_passed'],p['not_passed'],p['skipped_rechecks']),(2,0,8))
                self.assertEqual(p['selection']['passed'],2)
                self.assertFalse(review_state.projection(self.c.store,self.c.bid)['chapters'][0]['model_passed'])
                ledger=self.ledger(first)
                self.assertEqual(ledger['total'],10)
                population=ledger['strata'][0]['ordered']
                self.assertCountEqual(population,ledger['population'])
                self.assertEqual(len(set(population)),10)
                sent=[u for u in self.c.inputs[-1][1]]
                self.assertEqual(set(sent),{k[5:] for k in population[:2]})
                second=self.complete()
                self.assertEqual(self.calls(),[])
                self.assertEqual(second['chapters'][0]['result']['skipped_rechecks'],8)
                self.cfg['sampling']['percent']=50
                self.assertEqual(self.c.plan()['next_stage'],'recheck')
                self.complete()
                self.assertEqual(self.calls(),[('recheck',3)])
                sent.extend(self.c.inputs[-1][1])
                self.assertEqual(set(sent),{k[5:] for k in population[:5]})
                self.cfg.pop('sampling')
                self.complete()
                self.assertEqual(self.calls(),[('recheck',5)])
                sent.extend(self.c.inputs[-1][1])
                self.assertCountEqual(sent,self.ids)
                self.complete()
                self.assertEqual(self.calls(),[])

    def test_risks_and_changed_candidate_are_never_exempt(self):
        self.setup_book(custom=[('朝が来た。','初稿：天亮了。'),('風は吹かなかった。','風沒有吹。'),
                      ('彼は空を見た。','他抬頭望向天空。'),('窓が三つあった。','窗。'),
                      ('エリザが来た。','伊莉莎來了。'),('舟は12艘だ。','船有11艘。')])
        report=self.complete()
        entries=self.ledger(report)['entries']
        for i,reason in enumerate(['changed','negation','speaker','possible_loss','name_or_term','flag']):
            entry=entries['unit:'+self.ids[i]]
            self.assertEqual(entry['bucket'],'mandatory',entry)
            self.assertIn(reason,entry['reasons'])
        self.assertEqual(report['chapters'][0]['progress']['selection']['skipped'],3)
        self.assertEqual(self.calls()[-1],('recheck',7))

    def test_dialogue_and_narration_have_separate_samples(self):
        self.setup_book(custom=[('「空が青い。」','「天空很藍。」'),('「月が綺麗。」','「月亮好美。」')])
        self.cfg['sampling']['percent']=1
        g=self.ledger(self.complete())['strata']
        self.assertEqual({s['kind'] for s in g},{'dialogue','narration'})
        self.assertEqual(self.calls()[-1],('recheck',2))

    def test_graph_claims_and_their_support_are_mandatory(self):
        self.setup_book(custom=[('春人は海辺へ向かった。','春人前往海邊。')])
        report=self.complete()
        ledger=self.ledger(report)
        self.assertTrue(any('graph' in e['reasons'] for e in ledger['entries'].values()))
        self.assertEqual(ledger['entries']['unit:'+self.ids[0]]['bucket'],'mandatory')
        self.assertEqual(report['chapters'][0]['progress']['selection']['graph'],1)

    def test_layout_numbers_do_not_hide_real_differences(self):
        row=dict(unit_id='p',source_text='第7夜',proposed_translation='第7夜[[ab12e0ef:12]]')
        self.assertEqual(check_windows._flags(row),[])
        self.assertTrue(check_windows._flags(dict(row,proposed_translation='第8夜[[ab12e0ef:12]]')))

    def test_partial_first_pass_and_pause_dont_change_population(self):
        c=self.c
        c.partial=True
        report=c.execute()
        self.assertEqual(report['state'],'paused',report['error'])
        self.assertFalse(self.saved(report)['recheck'])
        flow.launch(c.store,report['id'],c.profiles,server.pipeline_execute)
        result=c.wait(report['id'])
        self.assertEqual(result['state'],'completed',result['error'])
        self.assertEqual(self.calls(),[('understand',10),('audit',10),('audit',9),('recheck',2)])
        self.assertEqual(self.ledger(result)['total'],10)

    def test_sample_is_frozen_across_partial_submission_and_resume(self):
        c=self.c
        c.reviewMock.stop()
        def stop(*args,**kw):
            answer=c.capture(*args,**kw)
            if c.inputs[-1][0]=='recheck':
                msg=answer['choices'][0]['message']
                votes=json.loads(msg['content'])['decisions']
                msg['content']=dumps(dict(decisions=votes[:1],remaining_ids=[v['id'] for v in votes[1:]]))
                flow.action(c.store,flow.active(c.store,c.bid)['id'],'pause')
            return answer
        with patch.object(review_provider,'api_call',side_effect=stop):
            report=c.execute()
        self.assertEqual(report['state'],'paused',report['error'])
        before=json.loads(self.db.execute("SELECT data FROM stage_window_plans WHERE run=? AND stage='recheck'",
                                        (report['id'],)).fetchone()[0])['coverage']
        self.assertEqual(report['chapters'][0]['progress']['selection']['pending'],1)
        with patch.object(review_provider,'api_call',side_effect=c.capture):
            flow.launch(c.store,report['id'],c.profiles,server.pipeline_execute)
            finish=c.wait(report['id'])
        self.assertEqual(finish['state'],'completed',finish['error'])
        self.assertEqual(self.ledger(finish),before)
        self.assertEqual(c.inputs[-1][1],c.inputs[-2][1][1:])

    def test_no_waiver_if_mismatched_vote_ledger_or_missing_receipt(self):
        row=self.saved(self.complete())
        policy=workflow_policy.normalize(self.cfg)
        self.assertEqual(len(coverage.validate(self.c.store,row,policy)),8)
        for stage in ('audit','recheck'):
            changed=json.loads(row[stage])
            if stage=='audit':
                changed['decisions'][0]['target_version']='mismatch'
            else:
                changed['coverage']['percent']=5
            copied=dict(row,**{stage:dumps(changed)})
            with self.assertRaises(Conflict):
                coverage.validate(self.c.store,copied,policy)
            self.assertFalse(coverage.validate(self.c.store,copied,policy,reuse=True))
        self.db.execute("UPDATE requests SET receipt=NULL WHERE id IN (SELECT request FROM pipeline_checks WHERE stage='audit')")
        with self.assertRaises(Conflict):
            coverage.validate(self.c.store,row,policy)
        self.assertFalse(coverage.validate(self.c.store,row,policy,reuse=True))
        self.assertEqual(len(self.c.plan()['targets']),8)

    def test_missing_first_pass_blocks_sampling(self):
        c=self.c
        def missing(*args):
            *_,audit,_retained=args
            return self.choose(*args[:-2],dict(audit,decisions=audit['decisions'][1:]),_retained)
        self.choose=coverage.select
        with patch.object(coverage,'select',side_effect=missing):
            report=c.execute()
        self.assertEqual(report['state'],'completed_with_issues')
        self.assertIn('首查範圍',report['chapters'][0]['error'])
        self.assertFalse(report['chapters'][0]['result'])
        self.assertEqual(self.calls(),[('understand',10),('audit',10)])

    def test_expansion_does_not_duplicate_or_remove_rejection(self):
        c=self.c
        c.reviewMock.stop()
        with patch.object(review_provider,'api_call',side_effect=self.reject):
            report=c.execute()
        self.assertEqual(report['state'],'completed_with_issues',report['error'])
        self.assertEqual(self.calls()[-2:],[('recheck',2),('recheck',8)])
        self.assertCountEqual(c.inputs[-2][1]+c.inputs[-1][1],self.ids)
        p=report['chapters'][0]['progress']['selection']
        self.assertEqual((p['expanded'],p['failed'],p['passed'],p['skipped']),(8,1,9,0))
        self.cfg['sampling']['percent']=1
        self.assertEqual(c.plan()['targets'],[c.inputs[-2][1][0]])

    def test_new_objection_reopens_only_previous_exemptions_and_protects_final(self):
        c=self.c
        first=self.complete()
        skipped=list(first['chapters'][0]['result']['obligations']['not_required']['recheck'])
        current,protected=skipped[:2]
        c.verify(protected)
        before={k:c.store.unit(k)['selected'] for k in self.ids}
        self.cfg['sampling']['extra']={current:'讀者發現指代問題'}
        c.reviewMock.stop()
        with patch.object(review_provider,'api_call',side_effect=self.reject):
            report=c.execute()
        self.assertEqual(c.inputs,[('recheck',[current])])
        ledger=self.ledger(report)
        self.assertEqual(ledger['entries']['unit:'+current]['manual_reason'],'讀者發現指代問題')
        self.assertEqual(ledger['notices'],[protected])
        self.assertCountEqual(ledger['follow_up'],skipped[2:])
        self.assertEqual(report['chapters'][0]['progress']['selection']['recheck_due'],6)
        self.assertEqual(before,{k:c.store.unit(k)['selected'] for k in self.ids})
        c.verify(current)
        self.assertCountEqual(c.plan()['targets'],skipped[2:])
        with patch.object(review_provider,'api_call',side_effect=c.capture):
            self.complete()
            self.assertEqual(self.calls(),[('recheck',6)])
            self.assertCountEqual(c.inputs[0][1],skipped[2:])
            self.complete()
        self.assertEqual(self.calls(),[])

    def scoped_follow_up(self,mode='human',protect=False):
        c=self.c
        self.cfg['review_mode']=mode
        first=self.complete()
        skipped=list(first['chapters'][0]['result']['obligations']['not_required']['recheck'])
        self.assertEqual(len(skipped),8)
        current=skipped[0]
        if protect:
            c.verify(skipped[1])
        due=skipped[2 if protect else 1:]
        before={k:c.store.unit(k)['selected'] for k in self.ids}
        self.cfg['sampling']['extra']={current:'指定單段補查'}
        c.scope([current])
        c.reviewMock.stop()
        with patch.object(review_provider,'api_call',side_effect=self.reject):
            report=c.execute()
        self.assertEqual(c.inputs,[('recheck',[current])])
        ledger=self.ledger(report)
        self.assertCountEqual(ledger['follow_up'],due)
        self.assertEqual(ledger['total'],1)
        self.assertEqual(ledger['chapter_positions'][current],self.ids.index(current)+1)
        for k in due:
            self.assertEqual(ledger['chapter_positions'][k],self.ids.index(k)+1)
        self.assertEqual(ledger['notices'],skipped[1:2] if protect else [])
        self.assertEqual(before,{k:c.store.unit(k)['selected'] for k in self.ids})
        self.db.close()
        c.store=server.store=suite.Store(c.tmp.name)
        self.db=c.store.db
        flow.recover(c.store)
        del c.profiles['unit_scope']
        self.assertTrue(set(due)<=set(c.plan()['targets']))
        c.verify(current)
        self.assertCountEqual(c.plan()['targets'],due)
        progress=review_state.overview(c.store,c.bid)['chapters'][0]
        self.assertEqual(progress['recheck_due'],len(due))
        self.assertFalse(progress['workflow_complete'])
        with patch.object(review_provider,'api_call',side_effect=c.capture):
            self.complete()
            self.assertEqual(self.calls(),[('recheck',len(due))])
            self.assertCountEqual(c.inputs[0][1],due)
            self.complete()
        self.assertEqual(self.calls(),[])

    def test_single_selection_reopens_out_of_scope_after_restart(self):
        self.scoped_follow_up()

    def test_single_selection_respects_human_confirmation(self):
        self.scoped_follow_up(protect=True)

    def test_two_failures_expand_across_zones_and_replays_are_inert(self):
        entries={k:dict(zone=z,kind=t,bucket='sampled' if k=='a' else 'skipped',reasons=[])
                 for k,z,t in [('a',1,'n'),('b',1,'d'),('c',2,'n'),('d',2,'d')]}
        ledger=dict(entries=entries,events=[])
        decisions=[dict(id='a',verdict='rejected')]
        self.assertEqual(coverage.promote(ledger,decisions),['b','c'])
        self.assertFalse(ledger['events'][0]['full'])
        decisions.append(dict(id='c',verdict='rejected'))
        self.assertEqual(coverage.promote(ledger,decisions),['d'])
        self.assertTrue(ledger['events'][1]['full'])
        self.assertEqual(coverage.promote(ledger,decisions),[])
        self.assertEqual(len(ledger['events']),2)

    def test_lower_requirements_cannot_restore_machine_waiver_over_later_veto(self):
        self.setup_book(mode='machine')
        c=self.c
        earlier=self.complete()
        uid=next(iter(earlier['chapters'][0]['result']['obligations']['not_required']['recheck']))
        self.cfg.update(review_mode='human',sampling=dict(percent=20,extra={uid:'指定補查'}))
        c.reviewMock.stop()
        with patch.object(review_provider,'api_call',side_effect=self.reject):
            rejected=c.execute()
        self.assertEqual(rejected['state'],'completed_with_issues')
        self.assertEqual(c.inputs,[('recheck',[uid])])
        for mode in ('human','machine'):
            self.cfg.update(review_mode=mode,recheck=False)
            self.assertEqual(c.plan()['targets'],[uid])
        self.cfg.update(review_mode='human',audit=False)
        with patch.object(review_provider,'api_call',side_effect=c.capture):
            unchecked=c.execute()
        outcome=unchecked['chapters'][0]['result']['unit_outcomes'][uid]
        self.assertEqual(outcome['reason'],'unresolved_findings')
        self.assertFalse(outcome['can_apply'])
        self.assertEqual(c.inputs,[('understand',[uid])])
