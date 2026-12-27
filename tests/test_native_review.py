"""Native review round trips using only synthetic manuscripts and local receipts."""
import json
import tempfile
import unittest
import uuid

from test_pre_snapshot import create_example, reviewed_pair, save_parts
from store import Conflict, Store
import desktop_contract
import desktop_snapshot
import check_targets
import drafts
import native_review
import selection_evidence
from reuse_evidence import fingerprint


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
        with self.store.db:
            self.store.db.execute("UPDATE pipeline_checks SET created=CASE stage WHEN 'audit' THEN 200 ELSE 300 END")
        title, row = self.read()['rows']
        self.assertTrue(title['checked'])
        self.assertEqual(title['application'], '沿用')
        self.assertEqual(self.read(True), dict(missing=0, failed=1, pending=1))
        self.assertEqual((row['audit'], row['recheck']), ('different_target', 'rejected'))
        recheck, audit = row['history']
        self.assertEqual([(h['stage'], h['created']) for h in row['history']],
                         [('recheck', 300), ('audit', 200)])
        self.assertEqual((audit['kind'], recheck['kind']), ('candidate', 'retained'))
        self.assertNotEqual(audit['after'], recheck['after'])
        self.assertEqual(recheck['after'], row['before'])
        self.assertEqual(audit['reason'], '核對')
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

    def test_saved_vote_and_manual_approval_are_separate_from_a_new_preview(self):
        self.book, _, _ = reviewed_pair(self.store, dict(audit=True, recheck=False,
            review_mode='human', adoption='manual', manual_scope='all_units'))
        with self.store.db:
            self.store.db.execute("UPDATE pipeline_checks SET created=450")
        title, rejected = self.read()['rows']
        self.assertEqual((title['audit'], title['recheck']), ('approved', 'not_required'))
        self.assertTrue(title['pending_approval'] and title['pending'])
        self.assertFalse(title['checked'] or rejected['pending_approval'])
        self.assertEqual(title['finalization'], 'none')
        self.assertEqual(title['history'][0]['created'], 450)
        for query in (dict(chapter=0), dict(chapter=0, run_id='r')):
            unit = desktop_snapshot.snapshot(self.store, self.book, query)['units'][0]
            self.assertTrue(unit['pending_approval'])
            self.assertFalse(unit['checked'] or unit['checks']['recheck']['required'])
        self.write(self.command(title, 'finalize'))
        final = self.read()['rows'][0]
        self.assertFalse(final['pending_approval'])
        self.assertEqual(final['finalization'], 'finalized')

    def test_history_times_use_exact_window_votes_without_borrowing_run_time(self):
        self.book, _, _ = reviewed_pair(self.store)
        db = self.store.db
        with db:
            a, b = json.loads(db.execute("SELECT data FROM pipeline_checks WHERE request='audit'").fetchone()[0])['decisions']
            db.execute("UPDATE pipeline_checks SET data=?,created=210 WHERE request='audit'",
                       (json.dumps(dict(decisions=[a])),))
            db.execute("INSERT INTO requests SELECT 'part2',job,epoch,unit,snapshot,receipt FROM requests WHERE id='audit'")
            db.execute("INSERT INTO pipeline_checks VALUES('part2','r',0,'audit',?,230)",
                       (json.dumps(dict(decisions=[b])),))
        def dates():
            return [next(h['created'] for h in u['history'] if h['stage']=='audit')
                    for u in self.read()['rows']]
        self.assertEqual(dates(), [210, 230])
        with db:
            db.execute("UPDATE pipeline_checks SET data=? WHERE request='part2'",
                       (json.dumps(dict(decisions=[dict(b, target_version='another')])),))
        self.assertEqual(dates(), [210, None])

    def test_reused_vote_keeps_its_time_when_a_sibling_is_checked_again(self):
        import stage_windows
        self.book, _, _ = reviewed_pair(self.store)
        db = self.store.db
        with db:
            stage_windows.setup(self.store)
            a, b = json.loads(db.execute("SELECT data FROM pipeline_checks WHERE request='audit'").fetchone()[0])['decisions']
            db.execute("UPDATE pipeline_checks SET created=110 WHERE request='audit'")
            db.execute("INSERT INTO book_pipelines SELECT 'later',book,config,'completed',400,NULL FROM book_pipelines")
            again = dict(b, reason='另一次核對')
            merged = json.dumps(dict(decisions=[a, again]))
            db.execute("INSERT INTO pipeline_chapters(run,chapter,stage,state,review,audit) VALUES('later',0,'done','completed','review',?)", (merged,))
            db.execute("INSERT INTO requests SELECT 'later-b',job,epoch,unit,snapshot,receipt FROM requests WHERE id='audit'")
            reply = json.dumps(dict(decisions=[again]))
            db.execute("INSERT INTO pipeline_checks VALUES('later-b','later',0,'audit',?,430)", (reply,))
            plan = dict(windows=1, expected_check_ids=[a['id'],b['id']],
                        retained={a['id']:dict(request='audit',decision=a)})
            db.execute("INSERT INTO stage_window_plans VALUES('p','later',0,'audit','review',?)", (json.dumps(plan),))
            db.execute("INSERT INTO stage_tasks VALUES('p',0,NULL,'completed',NULL,?)", (reply,))
            db.execute("INSERT INTO check_window_inputs SELECT 'p',snapshot FROM requests WHERE id='audit'")
        def time_by_run(row):
            return {h['run']:h['created'] for h in row['history'] if h['stage']=='audit'}
        first, second = self.read()['rows']
        self.assertEqual(time_by_run(first), {'r':110, 'later':110})
        self.assertEqual(time_by_run(second), {'r':110, 'later':430})

    def test_candidate_labels_require_matching_votes_and_preserve_selection(self):
        self.book, key, _ = reviewed_pair(self.store)
        db = self.store.db
        saved = db.execute("SELECT * FROM pipeline_chapters WHERE run='r'").fetchone()
        result = json.loads(saved['result'])
        outcome = result['unit_outcomes'][key]
        outcome.update(reason='await_claim', checks_reason='name_conflict')
        review = db.execute("SELECT snapshot,data FROM chapter_reviews WHERE id='review'").fetchone()
        packet = dict(snap=json.loads(review['snapshot']),data=json.loads(review['data']))
        row = {stage:json.loads(saved[stage]) for stage in ('audit','recheck')}
        votes = [v for s in row.values() for v in s['decisions'] if v['id']=='unit:'+key]
        proposal, = [c['text'] for c in packet['data']['candidates'] if c['unit_id']==key]
        for stage,v in zip(('audit','recheck'),votes,strict=True):
            v['target_hash'] = fingerprint(proposal)
            v['target_version'] = check_targets.version(stage,v['id'],proposal,
                                                       packet['snap']['_sources'][key]['source_sha256'])
            v.update(verdict='approved',reason='退回、局修及範圍不符等文字不作判據')
        def label():
            return selection_evidence.candidate_states(self.store,row,result,packet,rounds={}).get(key)
        self.assertEqual(label(),'候選兩輪通過，稱呼待核對')
        votes[-1]['target_version'] = 'another version'
        self.assertEqual(label(),'候選未採用，稱呼待核對')
        outcome['partial_repair'] = dict(kept=1,total=3)
        self.assertEqual(label(),'已保留 1/3 處局修結果，整稿未採用')
        outcome['partial_repair']['kept'] = True
        self.assertEqual(label(),'候選未採用，稱呼待核對')
        outcome['coverage_target'] = 'another draft'
        self.assertIsNone(label())
        self.assertEqual(db.execute("SELECT result FROM pipeline_chapters WHERE run='r'").fetchone()[0],
                         saved['result'])

    def test_candidate_rechecks_draft_and_protection_before_adoption(self):
        self.book, key, corrected = reviewed_pair(self.store)
        with self.store.db:
            self.store.db.execute("""INSERT INTO review_findings(id,review,unit,data,state,candidate)
                SELECT 'link','review',unit,'{}','generated',id FROM revisions WHERE unit=?
                AND id!=(SELECT selected FROM units WHERE id=?)""", (key, key))
        row = self.read()['rows'][1]
        self.assertIn('apply', row['actions'])
        self.assertEqual(row['application'], '候選遭退回，現稿待核對')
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
