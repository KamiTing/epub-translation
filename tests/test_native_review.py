"""Native review round trips using only synthetic manuscripts and local receipts."""
import tempfile
import unittest
import uuid

from test_pre_snapshot import create_example, reviewed_pair, save_parts
from store import Conflict, Store
import desktop_contract
import drafts
import native_review


class NativeReview(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = temp.name
        self.store = Store(self.path)
        self.addCleanup(lambda: self.store.db.close())

    def read(self, summary=False):
        return native_review.handle(self.store, self.book, dict(chapter=0, summary_only=summary))

    @staticmethod
    def command(row, action, note=''):
        return dict(command_id=uuid.uuid4().hex, chapter=0, action=action, unit=row['unit'],
                    revision=row['revision'], note=note, paragraphs=[p['id'] for p in row['parts']])

    def write(self, body):
        return native_review.handle(self.store, self.book, body)

    def test_local_partial_then_complete_requires_each_paragraph_and_one_receipt(self):
        self.book, _, ids, _ = create_example(self.store)
        save_parts(self.store, [1])
        self.assertEqual(self.read(True), dict(missing=2, failed=0, pending=0))
        page = self.read()
        self.assertTrue(page['local'])
        self.assertEqual(page['usage']['attempts'], 0)
        row, = page['rows']
        self.assertEqual([p['id'] for p in row['parts'] if not p['saved']], [ids[0], ids[2]])
        self.assertEqual(row['parts'][1]['partial_text'], '雲擋住了陽光。')
        self.assertEqual(row['audit'], 'not_required')
        self.assertFalse(row['checked'])
        self.assertNotIn('finalize', row['actions'])
        save_parts(self.store, [0, 2])
        with self.assertRaises(Conflict):
            self.write(self.command(row, 'finalize'))
        full, = self.read()['rows']
        body = self.command(full, 'finalize', '確認全區塊')
        with self.assertRaises(Conflict):
            self.write(dict(body, paragraphs=ids[1:2]))
        saved = self.write(body)
        self.assertTrue(saved['whole_unit_finalized'])
        self.store.db.close()
        self.store = Store(self.path)
        receipt = desktop_contract.handle(self.store, self.book, 'receipt',
            dict(api_version=1, command_id=body['command_id']))['data']
        self.assertEqual(receipt, saved)
        self.assertTrue(self.write(body)['replayed'])
        with self.assertRaises(Conflict):
            self.write(dict(body, action='reject'))
        current, = self.read()['rows']
        self.assertEqual(current['finalization'], 'finalized')
        self.assertEqual(current['parts'][1]['target'], row['parts'][1]['partial_text'])
        self.assertEqual(len(current['history']), 1)
        self.assertEqual(current['actions'], ['reopen'])
        with self.assertRaises(Conflict):
            self.write(self.command(current, 'reopen'))
        reopen = self.command(current, 'reopen', '核對稱呼')
        self.write(reopen)
        reopened, = self.read()['rows']
        self.assertEqual(reopened['finalization'], 'reopened')
        self.assertEqual(reopened['selected'], current['selected'])
        self.assertEqual(self.read(True)['pending'], 1)
        self.write(self.command(reopened, 'finalize'))
        with self.assertRaises(Conflict):
            self.write(self.command(current, 'reopen', '這是舊版畫面'))

    def test_wrong_target_and_human_dispositions_do_not_approve_the_other_unit(self):
        self.book, key, _ = reviewed_pair(self.store)
        title, row = self.read()['rows']
        self.assertTrue(title['checked'])
        self.assertEqual(title['application'], '沿用')
        self.assertEqual(self.read(True), dict(missing=0, failed=1, pending=1))
        self.assertEqual((row['audit'], row['recheck']), ('different_target', 'rejected'))
        first, second = row['history']
        self.assertEqual((first['kind'], second['kind']), ('candidate', 'retained'))
        self.assertNotEqual(first['after'], second['after'])
        self.assertEqual(second['after'], row['before'])
        self.assertEqual(first['reason'], '核對')
        with self.assertRaises(Conflict):
            self.write(dict(self.command(row, 'finalize'), unit=title['unit']))
        with self.assertRaises(ValueError):
            self.write(self.command(row, 'reject'))
        self.write(self.command(row, 'reject', '保留原稱呼'))
        with self.assertRaises(Conflict):
            self.write(self.command(row, 'finalize'))
        rejected = self.read()['rows'][1]
        self.assertEqual(rejected['held'], 'reject')
        self.assertEqual(rejected['history'][0]['reason'], '保留原稱呼')
        self.write(self.command(rejected, 'release'))
        self.write(self.command(self.read()['rows'][1], 'hold'))
        held = self.read()['rows'][1]
        self.assertEqual(held['held'], 'hold')
        self.assertEqual(self.store.unit(key)['selected'], row['selected'])
        self.write(self.command(held, 'finalize'))
        title, final = self.read()['rows']
        self.assertEqual(title['finalization'], 'none')
        self.assertEqual(final['finalization'], 'finalized')
        self.assertFalse(final['checked'])
        self.assertEqual(self.read(True), dict(missing=0, failed=0, pending=0))

    def test_candidate_rechecks_draft_and_protection_before_adoption(self):
        self.book, key, corrected = reviewed_pair(self.store)
        with self.store.db:
            self.store.db.execute("""INSERT INTO review_findings(id,review,unit,data,state,candidate)
                SELECT 'link','review',unit,'{}','generated',id FROM revisions WHERE unit=?
                AND id!=(SELECT selected FROM units WHERE id=?)""", (key, key))
        row = self.read()['rows'][1]
        self.assertIn('apply', row['actions'])
        self.assertEqual(row['application'], '待套用')
        self.write(self.command(row, 'hold'))
        with self.assertRaises(Conflict):
            self.write(self.command(row, 'apply'))
        held = self.read()['rows'][1]
        self.assertNotIn('apply', held['actions'])
        self.write(self.command(held, 'release'))
        with self.assertRaises(Conflict):
            self.write(self.command(row, 'apply'))
        before = self.read()['rows'][1]
        self.write(self.command(before, 'apply'))
        after = self.read()['rows'][1]
        self.assertEqual(after['selected'], row['candidate'])
        self.assertEqual(after['application'], '已套用')
        self.assertEqual(after['finalization'], 'none')
        self.assertTrue(after['locked'])
        self.assertNotIn('apply', after['actions'])
        drafts.save(self.store, key, dict(version=drafts.get(self.store, key)['version'],
                                          data=dict(version=after['version'], text=corrected)))
        with self.assertRaises(Conflict):
            self.write(self.command(after, 'finalize'))
        self.assertNotIn('finalize', self.read()['rows'][1]['actions'])


if __name__ == '__main__':
    unittest.main()
