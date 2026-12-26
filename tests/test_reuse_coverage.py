"""Model receipts cannot override local completeness holds."""
import copy
import json
import unittest
from unittest.mock import patch

import test_book_pipeline as pipeline
from test_model_roles import JA, sample
import review_reuse
import review_state
import server
import translation_coverage as tc
from store import dumps


class CoverageReuse(unittest.TestCase):
    good = '「明天就出發嗎？」少女問道。庭院裡的白花輕輕搖曳。'
    mixed = good.replace('明天就', '明日は')

    def setUp(self):
        t = self.t = pipeline.PipelineTests()
        t.setUp()
        self.addCleanup(t.tearDown)
        self.store = t.store
        t.bid = self.bid = self.store.import_book(sample(JA, JA.replace('明日', '昨日')), 'ja', 'source')
        self.key = self.store.units(self.bid, 0)['items'][0]['id']
        self.draft = self.good
        self.spec = dict(scope='chapter', chapters=[0], profiles=t.profiles)
        self.enterContext(patch.object(server, 'translate_api', side_effect=self.initial))
        self.enterContext(patch.object(pipeline.review_provider, 'api_call', side_effect=self.judge))

    def initial(self, cfg, snap):
        self.t.initial(cfg, snap)
        return dumps(dict(text=self.draft))

    def judge(self, base, route, payload, *args, **kwargs):
        result = self.t.model(base, route, payload, *args, **kwargs)
        slot = result['choices'][0]['message']
        data = json.loads(slot['content'])
        if 'patches' in data and self.draft == self.good:
            data['patches'] = [dict(unit_id=self.key, before='明天就', after='明日は',
                                    reason='測試兩輪誤放行', evidence='明日は旅に出ますか？')]
            slot['content'] = dumps(data)
        return result

    def start(self):
        self.t.calls.clear()
        plan = server.pipeline_preview(self.bid, self.spec)
        job = server.pipeline_start(self.bid, dict(self.spec, preview_revision=plan['preview_revision']))
        return self.t.wait(job['id'])

    def test_blocked_candidate_stays_pending_until_finalized(self):
        first = self.start()
        self.assertEqual(first['state'], 'completed_with_issues')
        original = self.store.unit(self.key)
        self.assertEqual(tc.detail(self.store, self.key)['target'], self.good)
        plan = server.pipeline_preview(self.bid, self.spec)
        counts = plan['counts']
        self.assertEqual((counts['waiting'], counts['pending_apply'], counts['reused']), (1, 0, 0))
        self.assertEqual(plan['execution_plan'][0]['next_stage'], 'await_human')
        self.assertEqual(plan['long_calls_minimum'], 0)
        again = self.start()
        self.assertEqual(again['state'], 'completed_with_issues')
        self.assertFalse(self.t.calls)
        row = again['chapters'][0]
        self.assertEqual(row['result']['pending_units'], [self.key])
        self.assertEqual(row['progress']['reused'], 0)
        self.assertEqual(self.store.unit(self.key), original)
        self.assertIn(0, server.pipeline_remaining(self.bid, dict(scope='remaining', profiles=self.t.profiles))['chapters'])
        view = review_state.projection(self.store, self.bid)
        issue, = [i for i in view['issues'] if i['unit_id']==self.key and i['state']=='open']
        self.assertIn('日文', issue['reason'])
        self.assertTrue(issue['candidate'])
        self.assertFalse(view['chapters'][0]['model_passed'])

        # A pre-fix preview could still carry an invalid candidate at write time.
        old = copy.deepcopy(row['result']['reuse_provenance'])
        old[self.key]['pending_candidate'] = old[self.key].pop('coverage_hold')['candidate']
        checked = review_reuse.apply_prepared(self.store, old)
        self.assertIn('coverage_hold', checked[self.key])
        self.assertNotIn('pending_candidate', checked[self.key])
        self.assertEqual(self.store.unit(self.key), original)
        review_state.verify_unit(self.store, self.key, dict(basis=view['_unit_basis'][self.key]))
        self.assertEqual(self.start()['state'], 'completed')
        self.assertFalse(self.t.calls)
        self.assertEqual(self.store.unit(self.key)['selected'], original['selected'])

    def test_unchanged_draft_respects_scoped_exception_and_revocation(self):
        self.draft = self.mixed
        self.assertEqual(self.start()['state'], 'completed_with_issues')
        self.assertEqual(self.start()['state'], 'completed_with_issues')
        self.assertFalse(self.t.calls)
        row = tc.detail(self.store, self.key)
        self.assertEqual(row['missing'], 1)
        spot, = [f['key'] for f in row['findings'] if f['kind']=='kana']
        for action, status in [('allow','completed'), ('revoke','completed_with_issues')]:
            current = tc.detail(self.store, self.key)
            tc.decide(self.store, self.key, dict(action=action, basis=current['basis'],
                      authority=current['authority'], spot=spot, reason='此處原文引用'))
            self.assertEqual(self.start()['state'], status)
            self.assertFalse(self.t.calls)
            self.assertEqual(tc.detail(self.store, self.key)['missing'], int(action=='revoke'))

    def test_machine_warning_is_not_permission_to_apply(self):
        self.t.profiles['workflow'] = dict(review_mode='machine')
        self.assertEqual(self.start()['state'], 'completed_with_warnings')
        again = self.start()
        self.assertEqual(again['state'], 'completed_with_warnings')
        self.assertFalse(self.t.calls)
        self.assertEqual(tc.detail(self.store, self.key)['target'], self.good)
        self.assertEqual(again['chapters'][0]['result']['pending_units'], [self.key])
        view = review_state.projection(self.store, self.bid)
        self.assertFalse(view['chapters'][0]['model_passed'])
        self.assertFalse(view['_coverage'][self.key]['requires_human'])
        self.assertTrue(any(i['state']=='warning' and i['unit_id']==self.key for i in view['issues']))

    def test_new_review_of_another_unit_carries_local_hold(self):
        t = self.t
        t.bid = self.store.import_book(pipeline.fixture(False), 'ja', 'source')
        self.draft = None
        first, *_, last = self.store.units(t.bid, 0)['items']
        def initial(cfg, snap):
            if snap['unit_id']==first['id']:
                return dumps(dict(text='出発します'))
            return t.initial(cfg, snap)
        def reject_last(*args, **kw):
            reply = t.model(*args, **kw)
            msg = reply['choices'][0]['message']
            value = json.loads(msg['content'])
            for vote in value.get('decisions', []):
                if vote['id']=='unit:'+last['id']:
                    vote['verdict']='rejected'
            msg['content']=dumps(value)
            return reply
        with patch.object(server,'translate_api',side_effect=initial), patch.object(
                pipeline.review_provider,'api_call',side_effect=reject_last):
            self.assertEqual(t.wait(t.launch([0]))['state'], 'completed_with_issues')
        t.calls.clear()
        again = t.wait(t.launch([0]))
        self.assertEqual(again['state'], 'completed_with_issues', again.get('error'))
        self.assertEqual(again['chapters'][0]['result']['pending_units'], [first['id']])
        self.assertEqual([stage for stage,_ in t.calls], ['understand','audit','recheck'])
        self.assertEqual(again['chapters'][0]['review_scope']['processing'], 1)
