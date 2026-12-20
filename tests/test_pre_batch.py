"""PRE-02/03 rename protection and the location of stale review evidence."""
import tempfile
import unittest

from test_core import make_epub
import drafts
import finalization
import hierarchy
import manual_review
import review_state
import segmentation
from store import Conflict, Store, dumps


class ProtectedRename(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name)
        self.addCleanup(self.store.db.close)
        self.book = self.store.import_book(make_epub(), 'zh-Hans', 'source')
        self.other = Store(tmp.name)
        self.addCleanup(self.other.db.close)
        self.title, self.first, self.second = self.store.units(self.book)['items'][:3]
        self.keys = [self.first['id'], self.second['id']]
        self.store.revision(self.title, '第一章', '機器', select=True)
        for u in (self.first, self.second):
            self.store.revision(u, '小春讀書。', '機器', select=True)

    def preview(self):
        return self.store.preview_change(self.book, '小春', '春人', include_locked=True)

    def confirm(self, key):
        basis = review_state.projection(self.other, self.book)['_unit_basis'][key]
        review_state.verify_unit(self.other, key, dict(basis=basis))

    def test_unlocked_confirmed_and_late_confirmation_cannot_be_forced(self):
        a, b = self.keys
        self.confirm(a)
        plan = self.preview()
        self.assertEqual((plan['hit_count'], plan['unit_count'], plan['excluded_count']), (2, 2, 1))
        first, second = plan['items']
        self.assertFalse(first['checked'] or first['locked'])
        self.assertEqual(first['excluded_reasons'], ['finalized'])
        self.assertFalse(second['excluded_reasons'])
        self.confirm(b)
        results = self.store.apply_change(plan['id'], [a, second['occurrences'][0]['id']])
        for result, key in zip(results, self.keys):
            self.assertEqual(result['status'], 'conflict')
            self.assertIn('定案', result['reason'])
            self.assertEqual(result['current']['finalization'], 'finalized')
            self.assertEqual(result['current']['version'], result['version'])
            self.assertEqual(len(self.other.revisions(key)), 1)
            self.assertEqual(finalization.status(self.other, self.other.unit(key))['state'], 'finalized')
        with self.assertRaises(Conflict):
            self.store.apply_change(plan['id'], [b])

    def test_stale_confirmation_and_working_copy(self):
        a, b = self.keys
        self.confirm(a)
        self.other.save_term(self.book, dict(kind='人物', source='小春', target='春人'))
        drafts.save(self.other, b, dict(version=0, data=dict(version=1, text='保留')))
        plan = self.preview()
        self.assertEqual([p['excluded_reasons'] for p in plan['items']], [['stale'], ['working_copy']])
        self.assertEqual([r['status'] for r in self.store.apply_change(plan['id'], self.keys)], ['conflict'] * 2)
        self.assertEqual(drafts.get(self.other, b)['data']['text'], '保留')

    def test_manual_hold_and_locked_after_preview(self):
        a, b = self.keys
        plan = self.preview()
        basis = review_state.projection(self.other, self.book)['_unit_basis'][a]
        manual_review.save(self.other, a, dict(action='hold', basis=basis))
        with self.other.atomic_write():
            self.other.db.execute('UPDATE units SET locked=1 WHERE id=?', (b,))
        later = self.preview()
        self.assertEqual([p['excluded_reasons'] for p in later['items']], [['manual_hold'], ['locked']])
        for p in (plan, later):
            self.assertEqual([r['status'] for r in self.store.apply_change(p['id'], self.keys)], ['conflict'] * 2)

    def test_unlocked_manual_edit_and_legacy_preview(self):
        a, b = self.keys
        edit = self.other.edit(a, '小春手稿。', 1)
        self.other.select(a, edit, 2, False)
        plan = self.preview()
        self.assertEqual(plan['items'][0]['excluded_reasons'], ['manual_edit'])
        self.assertEqual(self.store.apply_change(plan['id'], [a])[0]['status'], 'conflict')
        plan = self.preview()
        for item in plan['items']:
            for field in ('occurrences', 'finalization', 'excluded_reasons', 'decision_id'):
                item.pop(field)
        with self.other.atomic_write():
            self.other.db.execute('UPDATE changes SET plan=? WHERE id=?', (dumps(plan), plan['id']))
        with self.assertRaises(Conflict):
            self.store.apply_change(plan['id'], [b])
        self.assertEqual(len(self.store.revisions(b)), 1)

    def test_undo_after_confirmation_skips_only_that_unit(self):
        a, b = self.keys
        plan = self.preview()
        results = self.store.apply_change(plan['id'], self.keys)
        self.confirm(a)
        undo = self.store.undo_change(plan['id'])
        self.assertEqual([r['status'] for r in undo], ['conflict', 'reverted'])
        self.assertEqual(self.other.unit(a)['selected'], results[0]['result'])
        self.assertEqual(self.other.unit(b)['selected'], results[1]['base'])
        self.assertEqual(finalization.status(self.other, self.other.unit(a))['state'], 'finalized')
        with self.assertRaises(Conflict):
            self.other.undo_change(plan['id'])

    def test_busy_pipeline_does_not_consume_plan_or_undo(self):
        plan = self.preview()
        with self.other.atomic_write():
            self.other.db.execute("INSERT INTO book_pipelines VALUES('busy',?,'{}','running',1,NULL)", (self.book,))
        with self.assertRaises(Conflict):
            self.store.apply_change(plan['id'], self.keys)
        with self.other.atomic_write():
            self.other.db.execute("UPDATE book_pipelines SET state='paused' WHERE id='busy'")
        self.assertEqual([r['status'] for r in self.store.apply_change(plan['id'], self.keys)], ['applied'] * 2)
        with self.other.atomic_write():
            self.other.db.execute("UPDATE book_pipelines SET state='running' WHERE id='busy'")
        with self.assertRaises(Conflict):
            self.store.undo_change(plan['id'])
        with self.other.atomic_write():
            self.other.db.execute("UPDATE book_pipelines SET state='paused' WHERE id='busy'")
        self.assertEqual([r['status'] for r in self.store.undo_change(plan['id'])], ['reverted'] * 2)

    def test_multiple_selections_are_bound_to_one_plan_and_one_revision(self):
        key = self.keys[0]
        text = '𠮷小春、小春𠮷小春e\u0301'
        self.other.revision(self.first, text, '機器', select=True, expected=1)
        self.assertFalse(self.store.preview_change(self.book, 'e', 'E')['items'])
        plan = self.store.preview_change(self.book, '小春', '夏')
        hits = plan['items'][0]['occurrences']
        self.assertEqual([h['utf16'] for h in hits], [[2,4], [5,7], [9,11]])
        foreign = self.preview()['items'][0]['occurrences'][0]['id']
        with self.assertRaises(ValueError):
            self.store.apply_change(plan['id'], [hits[0]['id'], foreign])
        result, = self.store.apply_change(plan['id'], [hits[2]['id'], hits[0]['id']])
        self.assertEqual(result['after'], '𠮷夏、小春𠮷夏e\u0301')
        self.assertEqual(len(self.other.revisions(key)), 3)
        self.assertEqual(len(self.other.revisions(self.keys[1])), 1)

    def test_one_occurrence_in_group_preserves_layout_and_siblings(self):
        bid = self.store.import_book(make_epub(), 'zh-Hans', 'context')
        unit = self.store.units(bid)['items'][1]
        values = [p['source_text'] for p in unit['parts']]
        values[1] = '𠮷小春，小春！'
        before = segmentation.join_parts(unit, values).replace('\n', '\r\n')
        base = self.store.revision(unit, before, '機器', select=True)
        plan = self.store.preview_change(bid, '小春', '春人君', chapter=unit['chapter'])
        self.assertEqual((plan['hit_count'], plan['unit_count']), (4, 1))
        hits = plan['items'][0]['occurrences']
        self.assertEqual([(h['part_index'], h['occurrence_index']) for h in hits], [(0,0),(1,0),(1,1),(2,0)])
        chosen = hits[2]
        self.assertEqual(chosen['part_start_cp'], 4)
        self.assertEqual(chosen['cp'], [4, 6])
        self.assertEqual(chosen['utf16'], [5, 7])
        self.assertEqual(before[chosen['start_cp']:chosen['end_cp']], '小春')
        self.assertFalse(any(h['checked'] for h in hits))
        with self.assertRaises(ValueError):
            self.store.apply_change(plan['id'], [unit['id'], chosen['id']])
        result = self.other.apply_change(plan['id'], [chosen['id']])[0]
        self.assertEqual(result['after'], before.replace('，小春', '，春人君'))
        self.assertEqual(self.store.revisions(unit['id'])[0]['text'], result['after'])
        self.assertEqual(self.store.undo_change(plan['id'])[0]['status'], 'reverted')
        self.assertEqual(self.other.unit(unit['id'])['selected'], base)
        marker = unit['boundaries'][0][2:-2]
        self.assertEqual(self.store.preview_change(bid, marker, '禁止')['hit_count'], 0)

    def seed_review(self, pipeline):
        units = self.store.units(self.book)['items'][:3]
        basis = [{k:u[k] for k in ('id', 'source_sha256', 'selected', 'version')} for u in units]
        with self.store.atomic_write():
            if pipeline:
                result = dict(local_basis=basis, pending_units=[], pending_relationships=[])
                self.store.db.execute("INSERT INTO book_pipelines VALUES('p',?,'{}','completed',1,NULL)", (self.book,))
                self.store.db.execute("""INSERT INTO pipeline_chapters(run,chapter,state,stage,result)
                                      VALUES('p',0,'completed','done',?)""", (dumps(result),))
            else:
                entries = [dict(unit_id=u['id'], revision=u['selected'], version=u['version']) for u in units]
                sources = {u['id']:dict(text=u['source_text'], source_sha256=u['source_sha256']) for u in units}
                snap = dict(draft_chapters=[dict(chapter=0, units=entries)], _sources=sources, _glossary=[])
                self.store.db.execute("INSERT INTO chapter_reviews VALUES('r',?,NULL,?,'{}',NULL,1)",
                                      (self.book, dumps(snap)))
        self.assertFalse(review_state.issues(self.store, self.book)['items'])

    def test_pipeline_invalidations_cover_changed_units_without_title(self):
        self.seed_review(True)
        self.other.apply_change(self.preview()['id'], self.keys)
        issue, = review_state.issues(self.store, self.book)['items']
        self.assertEqual(issue['unit_id'], self.keys[0])
        self.assertEqual(issue['payload']['affected_units'], self.keys)
        self.assertEqual(issue['payload']['invalidations'],
                         [dict(unit_id=k, reasons=['selected','version']) for k in self.keys])
        self.assertEqual(review_state.overview(self.store, self.book)['affected_units'], 2)
        rows = hierarchy.paragraphs(self.store, self.book, 0)['items']
        self.assertEqual([r['pending'] for r in rows[:3]], [0, 1, 1])
        for row in rows[:3]:
            scope = {'0':dict(units=[row['unit']], pieces={})}
            self.assertEqual(hierarchy.stats(self.store, self.book, [0], scope)['pending'], row['pending'])

    def test_manual_basis_and_unlocated_glossary_change(self):
        self.seed_review(False)
        self.other.save_term(self.book, dict(kind='人物', source='未出現', target='無關'))
        issue, = review_state.issues(self.store, self.book)['items']
        self.assertIsNone(issue['unit_id'])
        self.assertEqual(issue['payload']['affected_units'], [])
        self.assertEqual(issue['payload']['invalidations'], [dict(unit_id=None, reasons=['glossary'])])
        self.other.edit(self.keys[1], '編輯。', 1)
        issue, = review_state.issues(self.store, self.book)['items']
        self.assertEqual(issue['unit_id'], self.keys[1])
        self.assertEqual(issue['payload']['affected_units'], self.keys[1:])
