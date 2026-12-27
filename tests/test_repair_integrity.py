"""From the first rejected vote through independent checks, history and adoption."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
import test_machine_resolution as mr
import native_review
import segmentation
from store import dumps, Conflict
from test_model_roles import sample, JA


class RepairIntegrity(unittest.TestCase):
    def exercise(self, mode):
        t=mr.MachineResolutionTests()
        t.setUp()
        self.addCleanup(t.tearDown)
        t.configure()
        t.bid=t.store.import_book(sample('報酬は百円以上だ。</p><p>だから彼は頷いた。</p><p>雨が降った。',JA),'ja','context')
        t.chapters=[0]
        key=t.store.units(t.bid,0)['items'][0]['id']
        unit=t.store.unit(key)
        draft=segmentation.join_parts(unit,['報酬一百。','他點頭了。','下雪了。'])
        t.store.revision(unit,draft,'模型',select=True,expected=0)
        base_model=t.model
        checks=[]
        def model(base,route,payload,*args,**kwargs):
            snap=json.loads(payload['messages'][-1]['content'].rsplit('\n',1)[-1])
            phase=snap.get('resolution_phase')
            ev=dict(unit_id=key,quote='だから彼は頷いた。')
            if not phase:
                raw=base_model(base,route,payload,*args,**kwargs)
                value=json.loads(raw['choices'][0]['message']['content'])
                if 'patches' in value:
                    value['patches']=[dict(unit_id=key,before='一百',after='至少一百日圓',reason='保留單位與下限',evidence='報酬は百円以上だ。')]
                elif snap.get('check_stage')=='recheck':
                    value['decisions'][0].update(reason='漏了「だから」的因果。另有「雨」誤譯。',evidence=ev)
            else:
                ctx=snap['resolution_context']
                changes={'下雪':'下雨'}
                if mode!='veto':
                    changes['他點頭']='因此他點頭'
                if phase=='judge':
                    self.assertNotIn('merge_plan',ctx)
                    value=dict(decision='repair',reason='修正錯譯',evidence=ev,
                               spans=[dict(before=b,instruction='對照原意',evidence=dict(unit_id=key,quote='雨' if b=='下雪' else 'だから')) for b in changes])
                elif phase=='repair':
                    value=dict(replacements=[dict(span_id=s['span_id'],before=s['before'],after=changes[s['before']]) for s in ctx['spans']])
                else:
                    checks.append(ctx)
                    value=dict(verdict='approved',reason='已核對',evidence=ev,
                        span_verdicts=[dict(span_id=s['span_id'],verdict='approved',reason='正確',linked=[]) for s in ctx['repair_scope']])
                    if mode!='blanket':
                        mr.answer_issues(ctx,value)
                    if mode=='veto':
                        value['verdict']='rejected'
                        value['issue_verdicts'][0].update(verdict='rejected',reason='缺因果',translation_quote='')
            return dict(choices=[dict(message=dict(content=dumps(value)))])
        t.model=model
        r=t.run_one()
        a=t.store.db.execute('select * from machine_resolution_attempts where unit=?',(key,)).fetchone()
        self.assertIsNotNone(a,r.get('error'))
        result=json.loads(a['result'])
        self.assertTrue(checks,str(result)[:300])
        for ctx in checks:
            self.assertIn('至少一百日圓',ctx['proposed_translation'])
            self.assertIn('下雨',ctx['proposed_translation'])
            self.assertEqual([i['part'] for i in ctx['obligations']],[2,3])
            self.assertNotIn('prior_checks',ctx)
            self.assertEqual({s['part'] for s in ctx['repair_scope']},{1,3} if mode=='veto' else {1,2,3})
        row=native_review.handle(t.store,t.bid,dict(chapter=0))['rows'][0]
        selected=t.store.db.execute('select text from revisions where id=?',(row['selected'],)).fetchone()[0]
        if mode=='pass':
            self.assertEqual(r['state'],'completed',str(result)[:300])
            self.assertEqual(len(checks),2)
            self.assertEqual(segmentation.split_parts(unit,selected),['報酬至少一百日圓。','因此他點頭了。','下雨了。'])
            self.assertTrue(row['checked'])
            run=t.store.db.execute('select * from book_pipelines where id=?',(r['id'],)).fetchone()
            chapter=t.store.db.execute('select * from pipeline_chapters where run=?',(r['id'],)).fetchone()
            result['checks']['audit']['issue_verdicts'].pop()
            with t.store.db:
                t.store.db.execute('update machine_resolution_attempts set result=? where id=?',(dumps(result),a['id']))
            with self.assertRaises(Conflict):
                mr.machine_resolution.results(t.store,run,chapter)
        else:
            self.assertFalse(row['checked'])
            self.assertEqual(selected,draft)
            self.assertEqual(result['status'],'warning')
            self.assertEqual([i['part'] for i in result['open_issues']],[2] if mode=='veto' else [2,3])
            self.assertIn('未解',row['application'])
            if mode=='veto':
                self.assertIn('缺因果',result['open_issues'][0]['reason'])

    def test_legacy_plan_with_unanswered_objection_cannot_resume_as_approved(self):
        import repair_integrity
        ctx=dict(unit_id='k',prior_checks=dict(recheck=[dict(verdict='rejected')]))
        self.assertTrue(repair_integrity.legacy_hold(ctx)['open_issues'])
        self.assertIsNone(repair_integrity.legacy_hold(dict(unit_id='k',prior_checks={})))

    def test_each_stage_approves_both_meanings_and_merged_corrections(self):
        self.exercise('pass')

    def test_approved_edits_do_not_cancel_a_prior_omission(self):
        self.exercise('veto')

    def test_missing_answers_leave_every_objection_open(self):
        self.exercise('blanket')
