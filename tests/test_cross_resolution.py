"""Synthetic, offline pipeline: one cross-paragraph objection survives to both checks."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
import native_review
import segmentation
import selection_evidence
import test_machine_resolution as mr
from store import dumps
from test_model_roles import sample, JA


class CrossResolution(unittest.TestCase):
    def replay(self, mode):
        t = mr.MachineResolutionTests()
        t.setUp()
        self.addCleanup(t.tearDown)
        t.configure()
        repeated = mode=='repeated'
        source = ['だから彼は帰った。' if repeated else 'だから待つ。', '灯が消えた。', 'だから彼は帰った。']
        t.bid = t.store.import_book(sample('</p><p>'.join(source), JA), 'ja', 'context')
        t.chapters = [0]
        key = t.store.units(t.bid,0)['items'][0]['id']
        unit = t.store.unit(key)
        lines = ['所以他回家了。' if repeated else '所以要等。','燈熄了。','他回家了。']
        draft = segmentation.join_parts(unit,lines)
        t.store.revision(unit,draft,'模型',select=True,expected=0)
        fixture = t.model
        quote = '\n\n\n\n'.join(source[1:])
        evidence = dict(unit_id=key, quote=quote)
        seen = []

        def respond(base, route, payload, *args, **kwargs):
            snap = json.loads(payload['messages'][-1]['content'].rsplit('\n',1)[-1])
            phase = snap.get('resolution_phase')
            if not phase:
                response = fixture(base,route,payload,*args,**kwargs)
                if snap.get('check_stage') != 'recheck':
                    return response
                value = json.loads(response['choices'][0]['message']['content'])
                reason = '兩句之間有漏譯。' if mode=='ambiguous' else '漏了「だから」的因果。'
                value['decisions'][0].update(reason=reason,evidence=evidence)
            else:
                ctx = snap['resolution_context']
                seen.append((phase,ctx))
                if phase=='judge':
                    before = '燈熄了。' if mode=='wrong' else '他回家了。'
                    value = dict(decision='repair', reason='核對因果',evidence=evidence,
                                 spans=[dict(before=before,instruction='補回連接詞',kind='omission')])
                    if repeated:
                        value['evidence'] = dict(unit_id=key, quote='だから')
                        value['spans'][0]['occurrence'] = 2
                elif phase=='repair':
                    span, = ctx['spans']
                    value = dict(replacements=[dict(span_id=span['span_id'],before=span['before'],
                                                    after='因此他回家了。')])
                else:
                    value = mr.answer_issues(ctx,dict(verdict='approved',reason='因果已補回',
                        evidence=dict(unit_id=key,quote=source[-1])))
            return dict(choices=[dict(message=dict(content=dumps(value)))])

        t.model = respond
        run = t.run_one()
        record = t.store.db.execute('SELECT plan,result FROM machine_resolution_attempts WHERE unit=?',(key,)).fetchone()
        self.assertTrue(record and record['result'], run.get('error'))
        result = json.loads(record['result'])
        stored = json.loads(record['plan'])['context']
        self.assertNotIn('cross_targets',stored)
        row = native_review.handle(t.store,t.bid,dict(chapter=0))['rows'][0]
        selected = t.store.db.execute('SELECT text FROM revisions WHERE id=?',(row['selected'],)).fetchone()[0]
        if mode=='ok' or repeated:
            self.assertEqual(result['status'],'approved',result.get('reason'))
            self.assertEqual([p for p,_ in seen],['judge','repair','verify','verify'])
            target, = seen[0][1]['cross_targets']
            self.assertEqual((target['part'],target['current_text']),(3,'他回家了。'))
            self.assertEqual(draft[slice(*target['current_cp'])],target['current_text'])
            for _, ctx in seen[-2:]:
                issue, = ctx['obligations']
                span, = ctx['repair_scope']
                self.assertEqual(span['issue_id'],issue['issue_id'])
                self.assertEqual(issue['issue_id'],target['issue_id'])
                self.assertEqual((issue['quote'],issue['evidence_quote']),('だから',quote))
                self.assertEqual(issue['translation'],'因此他回家了。')
                self.assertFalse(set(ctx) & {'cross_targets','prior_checks','decision'})
            self.assertEqual(segmentation.split_parts(unit,selected),lines[:2]+['因此他回家了。'])
            self.assertTrue(row['checked'])
        else:
            self.assertEqual(result['status'],'warning')
            self.assertEqual(selected,draft)
            self.assertFalse(row['checked'])
            self.assertEqual([p for p,_ in seen],['judge'] if mode=='wrong' else [])
            notice = selection_evidence.unresolved(dict(result,can_apply=False))
            self.assertIn('跨段原證',notice['reason'])
            self.assertIn('區塊內第 3 段' if mode=='wrong' else '段落待定位',notice['reason'])
            self.assertIn('未解',row['application'])

    def test_recheck_cross_quote_survives_both_independent_checks(self):
        self.replay('ok')

    def test_wrong_judged_paragraph_keeps_draft_and_item(self):
        self.replay('wrong')

    def test_duplicate_source_and_translation_still_require_the_bound_occurrence(self):
        self.replay('repeated')

    def test_unclear_quote_does_not_dispatch_repairs(self):
        self.replay('ambiguous')
