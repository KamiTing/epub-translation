"""P4 and V01 collection is preparatory. These tests never judge a model."""
import json
from pathlib import Path
import tempfile
import unittest

import review_scorecard
import volume_observation


class Evidence(unittest.TestCase):
    def test_volume_observer_uses_the_real_read_only_volume_view(self):
        from store import Store, dumps
        with tempfile.TemporaryDirectory() as folder:
            s=Store(folder)
            try:
                chapters=[dict(id=n,source_section='s'+str(n),title='隱藏書名',parents=[])
                          for n in range(20)]
                s.db.execute("INSERT INTO books VALUES('b','Web','ja','',?,1)",(dumps(chapters),))
                s.db.commit()
                before=s.db.total_changes
                s.db.execute('PRAGMA query_only=ON')
                pairs=volume_observation.from_completed_work(s,'b')
                self.assertEqual(len(pairs),19)
                self.assertEqual(s.db.total_changes,before)
                self.assertNotIn('隱藏',json.dumps(pairs,ensure_ascii=False))
                self.assertEqual(volume_observation.summarize(pairs)['eligible'],0)
            finally:
                s.db.close()

    def test_unjudged_or_unpaired_never_appears_as_zero_loss(self):
        with tempfile.TemporaryDirectory() as t:
            key,rows=review_scorecard.forms(Path(t)/'blind')
            self.assertNotIn('group',rows[0])
            cohorts={(key[r['blind']]['scene'],r['position']):review_scorecard.COHORTS[r['position']-1] for r in rows}
            report=review_scorecard.compare(key,rows,cohorts)
            self.assertFalse(report['complete'])
            self.assertIsNone(report['additional']['major'])
            self.assertTrue(report['hold_full_check'])
            with self.assertRaises(ValueError):
                review_scorecard.compare(key,rows[:-1],cohorts)
            with self.assertRaises(ValueError):
                review_scorecard.compare(key,rows+[rows[0]],cohorts)
            for r in rows:
                r.update(major=0,omitted=0,name=0,speaker=0,translation='統計測試',fix_seconds=1)
            clean=review_scorecard.compare(key,rows,cohorts)
            self.assertTrue(clean['complete'])
            self.assertEqual(clean['blockers'],['small_sample'])
            self.assertTrue(clean['hold_full_check'])
            for arm in ('A','B'):
                # Same total rate but a different wrong name in each arm.
                i=1 if arm=='A' else 3
                next(r for r in rows if key[r['blind']]['group']==arm and r['position']==i)['name']=1
            report=review_scorecard.compare(key,rows,cohorts)
            self.assertEqual(report['additional']['name'],1)
            self.assertTrue(report['hold_full_check'])
            self.assertEqual(report['metrics']['B']['unsampled']['errors']['name'],1)

    def test_unknown_usage_and_stage_attribution_are_never_zero_filled(self):
        report=review_scorecard.stage_metrics([dict(stage='audit',recovered=1,input_tokens=123),
                                               dict(stage='audit',recovered=0),
                                               dict(stage='recheck',introduced=1)])
        self.assertEqual(report['audit']['input_tokens'],dict(known_sum=123,unknown=1))
        self.assertEqual(report['audit']['recovered'],dict(known_sum=1,unknown=0))
        self.assertEqual(report['recheck']['input_tokens'],dict(known_sum=None,unknown=1))
        self.assertEqual(report['recheck']['introduced']['known_sum'],1)
        self.assertIsNone(report['resolve']['output_tokens']['known_sum'])

    def test_volume_pairs_ignore_source_titles_missing_evidence_and_existing_starts(self):
        chapters=[{'id':i,'title':'私人題名'} for i in range(6)]
        chapters[-1]['role']='afterword'
        signals={n:dict(ending=('arc_closed','私有證據'),opening=('new_arc','私有證據')) for n in range(4)}
        signals[1]['ending']=('cliffhanger','私有證據')
        rows=volume_observation.observe(chapters,signals,[dict(at='chapter:3')])
        self.assertEqual(len(rows),4)
        self.assertNotIn('私',json.dumps(rows,ensure_ascii=False))
        self.assertEqual([r['suggested'] for r in rows],[True,False,False,False])
        self.assertEqual([r['eligible'] for r in rows],[True,True,False,False])
        result=volume_observation.summarize(rows)
        self.assertIsNone(result['false_cuts'])
        self.assertEqual(result['cliffhangers'],1)
        self.assertEqual(result['pending'],1)
        rows[0].update(decision='accept',correct_boundary=False)
        result=volume_observation.summarize(rows)
        self.assertEqual(result['accepted'],1)
        self.assertEqual(result['false_cuts'],1)


if __name__=='__main__':
    unittest.main()
