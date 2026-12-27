import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'core'))
import native_review
import repair_decisions as decisions
import segmentation
import test_machine_resolution as mr
from test_model_roles import sample, JA
from store import dumps, Conflict


class Decisions(unittest.TestCase):
    def test_fail_closed_and_dependency_closure(self):
        scope = [dict(span_id=k, part=k, before=k, after=k+'甲') for k in 'abc']
        rows = [dict(span_id=k, verdict='approved', reason='通過', linked=[]) for k in 'abc']
        vote = dict(verdict='rejected', span_verdicts=rows)
        for values in [None, rows[:2], rows[:2]+rows[:1], rows[:2]+[dict(rows[2], linked=['x'])]]:
            with self.assertRaises(ValueError):
                decisions.stamp(scope, dict(vote, span_verdicts=values))
        def states():
            sealed = decisions.stamp(scope, vote)
            with self.assertRaises(Conflict):
                decisions.checked(scope[::-1], sealed)
            self.assertEqual(decisions.group_results(scope, {'audit':sealed}, ['audit','recheck']), [])
            return [g['state'] for g in decisions.group_results(scope, {'audit':sealed}, ['audit'])]
        self.assertEqual(states(), ['linked']*3)
        rows[2]['verdict'] = 'uncertain'
        with self.assertRaises(ValueError):
            decisions.stamp(scope, dict(vote, verdict='approved'))
        rows[2]['linked'] = ['b']
        self.assertEqual(states(), ['preserve','linked','revise'])
        scope[0]['part'] = 'b'
        self.assertEqual(states(), ['linked','linked','revise'])

    def run_case(self, rounds, rejector='long', pause=False):
        t = mr.MachineResolutionTests()
        t.setUp()
        self.addCleanup(t.tearDown)
        t.configure()
        t.profiles['workflow']['max_repair_rounds'] = rounds
        t.bid = t.store.import_book(sample('空が晴れて、星が見えた。</p><p>突然雨が降り出した。', JA),'ja','context')
        t.chapters = [0]
        key = t.store.units(t.bid,0)['items'][0]['id']
        unit = t.store.unit(key)
        self.assertEqual(len(unit['parts']), 2)
        draft = segmentation.join_parts(unit,['晴朗舊字。','下雨舊字。'])
        t.store.revision(unit,draft,'模型',select=True,expected=0)
        other = t.model
        repairs, checks, judges = [], [], []
        def model(base,route,payload,*args,**kwargs):
            snap = json.loads(payload['messages'][-1]['content'].rsplit('\n',1)[-1])
            phase = snap.get('resolution_phase')
            if not phase:
                return other(base,route,payload,*args,**kwargs)
            ctx = snap['resolution_context']
            evidence = dict(unit_id=key,quote='空が晴れて')
            if phase == 'judge':
                judges.append(phase)
                value = dict(decision='repair',reason='兩處有誤', evidence=evidence, spans=[
                    dict(before='晴朗舊字',instruction='補星'),dict(before='下雨舊字',instruction='補突然')])
            elif phase == 'repair':
                repairs.append([s['before'] for s in ctx['spans']])
                changes = {'晴朗舊字':'晴空中看得見星星','下雨舊字':'下雨' if len(repairs)==1 else '突然下起雨來'}
                value = dict(replacements=[dict(span_id=s['span_id'],before=s['before'],after=changes[s['before']])
                                           for s in ctx['spans']])
            else:
                scope = ctx['repair_scope']
                checks.append(scope)
                reject = len(repairs)==1 and payload['model']==rejector
                value = dict(verdict='rejected' if reject else 'approved',reason='判定',evidence=evidence,
                             span_verdicts=[dict(span_id=s['span_id'], linked=[], reason='逐處判定',
                                 verdict='rejected' if reject and s['before']=='下雨舊字' else 'approved') for s in scope])
                mr.answer_issues(ctx,value)
                if pause and len(checks)==2:
                    run = t.store.db.execute("SELECT id FROM book_pipelines WHERE state='running'").fetchone()
                    mr.flow.action(t.store,run['id'],'pause')
            return dict(choices=[dict(message=dict(content=dumps(value)))])
        t.model = model
        result = t.run_one()
        if pause:
            self.assertEqual(result['state'],'paused',result.get('error'))
            with patch.object(mr.review_provider,'api_call',side_effect=model):
                mr.flow.launch(t.store,result['id'],t.profiles,mr.server.pipeline_execute)
                result = t.wait(result['id'])
        row = native_review.handle(t.store,t.bid,dict(chapter=0))['rows'][0]
        self.assertEqual(len(judges),1, result.get('error'))
        self.assertEqual(repairs,[['晴朗舊字','下雨舊字'],['下雨舊字']][:rounds],str(row['history'])[:800])
        self.assertEqual(len(checks),rounds*2)
        self.assertEqual(checks[::2],checks[1::2])
        self.assertTrue(all(len(s)==2 for s in checks))
        history = [h for h in row['history'] if h.get('kind')=='repair' and h['stage']=='recheck']
        self.assertTrue(any([g['state'] for g in h.get('groups',[])]==['preserve','revise'] for h in history))
        actual = t.store.db.execute('SELECT text FROM revisions WHERE id=?',(row['selected'],)).fetchone()[0]
        if rounds==1:
            self.assertEqual(result['state'],'completed_with_warnings')
            self.assertEqual(actual,draft)
            self.assertIn('1/2',row['application'])
        else:
            self.assertEqual(result['state'],'completed',result.get('error'))
            self.assertEqual(actual,segmentation.join_parts(unit,['晴空中看得見星星。','突然下起雨來。']))
            def applied():
                return mr.machine_resolution.checked_rounds(t.store,result['id'],0,applied_only=True)
            self.assertEqual([v['round'] for v in applied()[key]],[2])
            with t.store.db:
                changed = t.store.db.execute("""UPDATE requests SET receipt=NULL
                    WHERE job IN (SELECT job FROM machine_resolution_steps WHERE step='verify_recheck1')""")
            self.assertEqual(changed.rowcount,1)
            self.assertNotIn(key,applied())

    def test_one_round_preserves_but_does_not_select(self):
        self.run_case(1)

    def test_resume_only_rewrites_failed_but_rechecks_both(self):
        self.run_case(2, pause=True)

    def test_recheck_cannot_override_failed_audit(self):
        self.run_case(2, rejector='judge')
