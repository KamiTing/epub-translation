"""Synthetic archived decisions, without providers or a live library."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

from test_pre_snapshot import reviewed_pair
import chapter_review
import drafts
import native_review
import repair_groups
import review_alignment
from reuse_evidence import fingerprint
from store import Conflict, Store, dumps

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'experiments' / 'p5e2'))
from retain import retain


class RepairGroups(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = temp.name
        self.store = Store(self.path)
        self.addCleanup(lambda: self.store.db.close())
        self.bid, self.key, _ = reviewed_pair(self.store, dict(review_mode='machine'))
        self.unit = self.store.unit(self.key)
        row = self.store.db.execute("SELECT snapshot,data FROM chapter_reviews WHERE id='review'").fetchone()
        self.snapshot = json.loads(row['snapshot'])
        self.data = json.loads(row['data'])
        self.base = chapter_review.units(self.snapshot)[self.key]['editable_translation']
        self.snapshot['_sources'][self.key]['part_alignment'] = review_alignment.manifest(self.unit, self.base)
        self.candidate, = self.data['candidates']
        first, second = [p['source_text'] for p in self.unit['parts'][:2]]
        patches = [dict(unit_id=self.key, before='風吹過', after='樹搖晃了', evidence=first),
                   dict(unit_id=self.key, before='照下來', after='消失了', evidence=second)]
        self.candidate.update(finding=dict(patches=patches),
                              patch_positions=[self.base.index(p['before']) for p in patches])
        self.pin = fingerprint([self.unit['source_text'], self.base, self.candidate['text']])
        self.fix = dict(key='state', line=2, quote=second, priority='A', action='reuse')
        self.row = self.store.rows("SELECT * FROM pipeline_chapters WHERE run='r'")[0]
        for stage in ('audit', 'recheck'):
            self.row[stage] = json.loads(self.row[stage])
        vote = self.row['recheck']['decisions'][-1]
        vote['evidence']['quote'] = second
        with self.store.db:
            self.store.db.execute("UPDATE pipeline_chapters SET recheck=? WHERE run='r'",
                                  (dumps(self.row['recheck']),))
            self.store.db.execute("UPDATE pipeline_checks SET data=? WHERE stage='recheck'",
                                  (dumps(self.row['recheck']),))
        self.persist()

    def persist(self):
        with self.store.db:
            self.store.db.execute("UPDATE chapter_reviews SET snapshot=?,data=? WHERE id='review'",
                                  (dumps(self.snapshot), dumps(self.data)))

    def save(self, *items):
        return retain(self.store, 'r', self.key, self.pin, items or [self.fix])

    def test_grouped_receipts_keep_draft_across_restart_without_adopting(self):
        initial = self.store.db.total_changes
        before = native_review.handle(self.store, self.bid, dict(chapter=0))['rows'][1]
        self.assertEqual(self.store.db.total_changes, initial)
        audit = next(h for h in before['history'] if h['stage']=='audit')
        self.assertEqual([(g['part'],g['state']) for g in audit['groups']], [(1,'hold'),(2,'review')])
        saved = self.save()
        self.assertEqual((saved['held'],saved['missing']), ([1],['audit','recheck']))
        self.store.db.close()
        self.store = Store(self.path)
        draft = drafts.get(self.store, self.key)
        self.assertEqual(draft['data']['text'], self.base.replace('照下來', '消失了'))
        self.assertEqual(self.store.unit(self.key), self.unit)
        with self.assertRaises(Conflict):
            self.save()
        drafts.discard(self.store, self.key, dict(version=draft['version']))
        with self.assertRaises(Conflict):
            self.save(dict(self.fix, key='renamed'))
        self.assertEqual(self.store.db.execute('SELECT count(*) FROM requests').fetchone()[0],2)
        self.assertEqual(self.store.db.execute('SELECT count(*) FROM human_decisions').fetchone()[0],0)

    def test_low_priority_overlaps_and_missing_receipts_never_write(self):
        for items in ([dict(self.fix, priority='B')], [dict(self.fix, priority='C')],
                      [dict(self.fix, quote='舊稿')], [self.fix, dict(self.fix, key='again')]):
            with self.assertRaises(Conflict):
                self.save(*items)
        with self.store.db:
            self.store.db.execute("UPDATE requests SET receipt=NULL WHERE id='recheck'")
        with self.assertRaises(Conflict):
            self.save()
        self.assertIsNone(drafts.get(self.store, self.key)['data'])
        self.assertEqual(self.store.unit(self.key), self.unit)

    def test_ambiguity_dependencies_and_changed_version_hold_whole_unit(self):
        self.data['text_dependencies'] = [dict(unit_id=self.key)]
        self.persist()
        self.assertEqual({g['state'] for g in repair_groups.archived(self.store,self.row)[self.key]['groups']},
                         {'hold'})
        with self.assertRaises(Conflict):
            self.save()
        self.data.pop('text_dependencies')
        self.candidate['patch_positions'][1] += 1
        self.persist()
        self.assertIn('group_reason',repair_groups.archived(self.store,self.row)[self.key])
        with self.assertRaises(Conflict):
            self.save()
        self.candidate['patch_positions'][1] -= 1
        self.persist()
        self.row['audit']['decisions'][-1]['target_version']='older'
        self.assertIn('group_reason',repair_groups.archived(self.store,self.row)[self.key])
        self.store.edit(self.key, self.base+'手改', self.unit['version'])
        with self.assertRaises(Conflict):
            self.save()
        self.assertIsNone(drafts.get(self.store, self.key)['data'])


if __name__ == '__main__':
    unittest.main()
