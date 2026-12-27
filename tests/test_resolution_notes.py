"""Synthetic, offline checks for pending and historical resolution evidence."""
import json
import tempfile
import unittest
from unittest.mock import patch

import machine_resolution
import native_review
import review_state
import selection_evidence
from store import Store, Conflict
from test_pre_snapshot import reviewed_pair
import test_native_review


class ResolutionNotes(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(folder.name)
        self.addCleanup(self.store.db.close)
        self.items = [dict(id='a', part=1, reason='主詞有歧義', quote='風'),
                      dict(id='b', part=None, reason='待確認時態', quote='')]

    def prepare(self, index=-1):
        def results(store, run, row):
            key = json.loads(row['audit'])['decisions'][index]['id'][5:]
            return {key:dict(status='warning', reason='仍有疑點', open_issues=self.items)}
        with patch.object(machine_resolution, 'results', results):
            self.book, key, _ = reviewed_pair(self.store, dict(review_mode='machine'))
        return key

    def rows(self):
        return native_review.handle(self.store, self.book, dict(chapter=0))['rows']

    def test_manual_selection_retires_only_live_notes(self):
        key = self.prepare()
        with self.store.db:
            self.store.db.execute("""INSERT INTO review_findings(id,review,unit,data,state,candidate)
                SELECT 'link','review',unit,'{}','generated',id FROM revisions WHERE unit=?
                AND id!=(SELECT selected FROM units WHERE id=?)""", (key, key))
        title, row = self.rows()
        self.assertEqual(title['application'], '沿用')
        self.assertFalse(row['checked'] or row['pending'])
        self.assertEqual(row['application'], '未解 2 項，保留現稿')
        issue, = row['issues']
        self.assertEqual(issue['state'], 'warning')
        self.assertEqual(issue['title'], row['application'])
        self.assertIn('區塊內第 1 段　主詞有歧義　原證「風」', issue['reason'])
        self.assertIn('段落待定位　待確認時態', issue['reason'])
        saved, = [h for h in row['history'] if h['stage']=='resolution']
        self.assertEqual(saved['open_issues'], self.items)
        votes = {h['stage']:h for h in row['history']}
        self.assertEqual(votes['audit']['adoption'], issue['title'])
        self.assertNotEqual(votes['recheck']['adoption'], issue['title'])
        self.assertIn('apply', row['actions'])
        command = test_native_review.NativeReview.command
        native_review.handle(self.store, self.book, command(row, 'apply'))
        with self.assertRaises(Conflict):
            native_review.handle(self.store, self.book, command(row, 'finalize'))
        current = self.rows()[1]
        self.assertIn(saved, current['history'])
        self.assertEqual(current['application'], '已套用')
        self.assertFalse(any(i['title']==issue['title'] for i in current['issues']))

    def test_warning_overrides_otherwise_approved_unchanged_unit(self):
        self.prepare(0)
        row = self.rows()[0]
        outcome = json.loads(self.store.db.execute("SELECT result FROM pipeline_chapters").fetchone()[0])['unit_outcomes'][row['unit']]
        self.assertFalse(outcome['can_apply'])
        self.assertEqual(outcome['reason'], 'unresolved_findings')
        self.assertEqual(outcome['open_issues'], self.items)
        self.assertEqual(row['application'], '未解 2 項，保留現稿')
        self.assertFalse(row['checked'])
        self.assertIsNot(review_state.projection(self.store, self.book)['_coverage'][row['unit']]['semantic_verified'], True)

    def test_mismatched_archived_target_does_not_gain_a_resolution_label(self):
        key = self.prepare()
        db = self.store.db
        result = json.loads(db.execute("SELECT result FROM pipeline_chapters").fetchone()[0])
        result['unit_outcomes'][key]['coverage_target'] = 'other'
        with db:
            db.execute("UPDATE pipeline_chapters SET result=?", (json.dumps(result),))
        row = self.rows()[1]
        self.assertNotEqual(row['application'], '未解 2 項，保留現稿')
        self.assertFalse(any(h['stage']=='resolution' for h in row['history']))
        self.assertFalse(row['checked'])

    def test_open_warning_prevents_otherwise_automatic_candidate(self):
        import book_pipeline
        original = book_pipeline.unit_outcome
        def allow(*args, **kwargs):
            outcome, target = original(*args, **kwargs)
            return dict(outcome, can_apply=True, reason='machine_verified'), target
        with patch.object(book_pipeline, 'unit_outcome', allow):
            key = self.prepare()
        result = json.loads(self.store.db.execute("SELECT result FROM pipeline_chapters").fetchone()[0])
        self.assertNotIn(key, result['applied'])
        self.assertIn(key, result['pending_units'])
        self.assertIn('風吹過', self.rows()[1]['before'])

    def test_reuse_pins_evidence_and_version(self):
        key = self.prepare()
        units = {key:self.store.unit(key)}
        prior = machine_resolution.evidence(self.store,self.book,0,dict(review_mode='machine'))[key]
        result = dict(pending_units=[key], reuse_provenance={key:prior})
        def notes():
            return selection_evidence.unresolved_states(self.store,self.book,0,result,None,units)
        self.assertEqual(notes()[key]['open_issues'], self.items)
        units[key]['version'] += 1
        self.assertEqual(notes(), {})
        units[key]['version'] -= 1
        prior['from_run'] = 'other'
        self.assertEqual(notes(), {})
