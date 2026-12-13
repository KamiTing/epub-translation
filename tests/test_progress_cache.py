import tempfile
import unittest
from unittest.mock import patch

from progress_benchmark import measure, seed, Store, review_state
import progress_cache


class ProgressTest(unittest.TestCase):
    def setUp(self):
        root=tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.store=Store(root.name)
        self.addCleanup(self.store.db.close)
        seed(self.store,'a',9,3)
        self.peer=Store(root.name)
        self.addCleanup(self.peer.db.close)

    def projection(self):
        return review_state.projection(self.store,'a')

    def test_two_books_real_projection(self):
        results=measure()
        for label in ('warm','other_event','other_edit','warm_again'):
            self.assertEqual(results[label]['projections'],0)
            self.assertEqual(results[label]['chapter_rebuilds'],0)
        for label in ('own_edit','own_decision'):
            self.assertEqual(results[label]['chapter_rebuilds'],1)
            self.assertEqual(results[label]['missing'],2000)
        self.assertEqual(results['own_decision']['finalized'],1)

    def test_rollback_and_same_connection_second_write(self):
        db=self.store.db
        p=self.projection()
        with self.assertRaises(RuntimeError):
            with self.store.atomic_write():
                db.execute("UPDATE units SET selected='uncommitted' WHERE ordinal=2")
                self.assertEqual(self.projection()['missing'],8)
                with self.assertRaises(ValueError):
                    with self.store.atomic_write():
                        db.execute("UPDATE units SET selected='aborted' WHERE ordinal=5")
                        self.assertEqual(self.projection()['missing'],7)
                        raise ValueError()
                self.assertEqual(self.projection()['missing'],8)
                self.assertTrue(db.in_transaction)
                raise RuntimeError()
        self.assertEqual(self.projection(),p)
        with self.store.atomic_write():
            db.execute("UPDATE units SET locked=1 WHERE ordinal=2")
        self.assertEqual(self.projection()['missing'],9)
        self.assertEqual(self.projection(),review_state.build(self.store,'a'))
        self.assertNotEqual(p['status_revision'],self.projection()['status_revision'])

    def test_reader_observes_one_snapshot_then_next_commit(self):
        original=progress_cache._chapter
        def interleave(s,bid,cid,*args):
            if cid==0:
                with self.peer.db:
                    self.peer.db.execute("UPDATE units SET selected='new' WHERE ordinal=7")
            return original(s,bid,cid,*args)
        with patch.object(progress_cache,'_chapter',interleave):
            self.assertEqual(self.projection()['missing'],9)
        self.assertEqual(self.projection()['missing'],8)
        self.assertEqual(self.projection(),review_state.build(self.store,'a'))

    def test_shared_ledger_and_aggregate_only_change(self):
        s=self.peer
        p=self.projection()
        with s.db:
            s.db.execute("INSERT INTO book_pipelines VALUES('r','a','{}','running',0,NULL)")
            s.db.execute("INSERT INTO pipeline_chapters(run,chapter,state,stage) VALUES('r',1,'running','draft')")
        self.assertEqual(self.projection()['chapters'][1]['pipeline_stage'],'draft')
        with s.db:
            s.db.execute("UPDATE book_pipelines SET state='paused' WHERE id='r'")
        with patch.object(progress_cache,'_chapter',side_effect=AssertionError('extra checks')):
            self.assertEqual(self.projection()['chapters'][1]['run_state'],'paused')
        with s.db:
            s.db.execute("INSERT INTO terms VALUES('t','a','窓','窗','人物','[]','',1)")
        self.assertNotEqual(p['_unit_basis'],self.projection()['_unit_basis'])
        self.assertEqual(self.projection(),review_state.build(self.store,'a'))
