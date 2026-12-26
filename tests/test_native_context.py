"""Receipt-only history and resume labels. No provider, worker or user library."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'core'))
import analysis_windows
import desktop_context
import desktop_workflow
from store import Store, dumps, Conflict


class NativeContext(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name)
        self.db = self.store.db
        self.addCleanup(self.db.close)
        analysis_windows.setup(self.store)
        self.db.execute("INSERT INTO jobs(id,book,config,state,created) VALUES('j','book','{}','completed',1)")

    def packet(self, key, *, saved=True, **options):
        render = dict(presentation='markdown', pages=[dict(page=0,text='第一頁'),dict(page=1,text='當時存稿')])
        snap = dict(task='review_chapters',draft_chapters=[dict(chapter=2)],transport_version='review_text.1',
                    _render=render, **options)
        self.db.execute("INSERT INTO requests VALUES(?,'j',0,NULL,?,?)",
                        (key,dumps(snap),dumps(dict(review_id='review')) if saved else None))

    def test_only_saved_original_pages_in_exact_book_and_chapter(self):
        self.packet('saved')
        self.packet('incomplete',saved=False)
        self.packet('legacy')
        self.db.execute("UPDATE requests SET snapshot=json_remove(snapshot,'$._render','$.transport_version') WHERE id='legacy'")
        before = self.db.total_changes
        history = desktop_context.history
        rows = history(self.store,'book',dict(chapter=2))
        self.assertEqual([v['id'] for v in rows['items']], ['legacy','saved'])
        self.assertNotIn('當時存稿',dumps(rows))
        self.assertEqual(history(self.store,'book',dict(chapter=2,request='legacy'))['pages'],0)
        self.assertEqual(history(self.store,'book',dict(chapter=2,request='saved',page=1))['text'],'當時存稿')
        for book, ch, key, page in [('other',2,'saved',0),('book',1,'saved',0),
                                     ('book',2,'incomplete',0),('book',2,'saved',2)]:
            with self.assertRaises(ValueError):
                history(self.store,book,dict(chapter=ch,request=key,page=page))
        self.assertEqual(self.db.total_changes,before)

    def test_historical_page_still_checks_reference_permissions(self):
        self.packet('saved',_reference_pins=[dict(book='elsewhere')])
        with self.assertRaises(Conflict):
            desktop_context.history(self.store,'book',dict(chapter=2,request='saved'))

    def plan(self, indices):
        self.db.execute("INSERT INTO analysis_plans VALUES('p','run',2,'{}',NULL)")
        self.db.execute("INSERT INTO stage_window_plans VALUES('p','run',2,'understand','',?)",
                        (dumps(dict(windows=len(indices),source_ordinals=indices)),))

    def task(self, index, state, packet, job=None):
        result = dumps(dict(review_id='saved')) if state=='completed' else None
        self.db.execute("INSERT INTO stage_tasks VALUES('p',?,?,?,?,?)",
                        (index, dumps(packet) if packet is not None else None, state, job, result))

    def progress(self, **policy):
        before = self.db.total_changes
        result = desktop_workflow._analysis_progress(self.store,'run',2,policy)
        self.assertEqual(self.db.total_changes,before)
        return result

    def test_one_saved_window_before_task_commit_is_local(self):
        self.plan([0])
        self.task(0,'running',{},'j')
        self.assertEqual(self.progress()['remaining_windows'],1)
        self.packet('saved')
        self.assertEqual(self.progress()['phase'],'local')
        self.assertEqual(self.progress()['expected'],'audit')
        self.assertEqual(self.progress(audit=False)['expected'],'recheck')
        self.assertIsNone(self.progress(audit=False,recheck=False)['expected'])

    def test_superseded_window_and_partial_reduction_do_not_mean_complete(self):
        self.plan([2,3,1])
        self.task(0,'superseded',{})
        self.task(1,'completed',{})
        self.task(2,'completed',{})
        self.task(3,'pending',{})
        self.task(4,'pending',None)
        self.assertEqual(self.progress(),dict(source_windows=3,saved_windows=2,remaining_windows=1,
                                             phase='windows',expected='understand'))
        self.db.execute("UPDATE stage_tasks SET state='completed',result=? WHERE ordinal=3",
                        (dumps(dict(review_id='saved')),))
        self.assertEqual(self.progress()['phase'],'synthesis')
        self.task(5,'completed',dict(_analysis_plan='p',_analysis_node=dict(final=False)))
        self.assertEqual(self.progress()['phase'],'synthesis')
        self.task(6,'completed',dict(_analysis_plan='p',_analysis_node=dict(final=True)))
        self.assertEqual(self.progress()['phase'],'local')

    def test_check_receipts_match_active_review_and_respect_partial_coverage(self):
        import book_pipeline
        book_pipeline.setup(self.db)
        self.db.execute("""INSERT INTO pipeline_chapters(run,chapter,stage,state,review)
                        VALUES('run',2,'audit','running','review')""")
        self.db.execute("INSERT INTO stage_window_plans VALUES('p','run',2,'audit','review',?)",
                        (dumps(dict(windows=1)),))
        self.task(0,'running',{},'j')
        self.db.execute("INSERT INTO requests VALUES('check','j',0,NULL,'{}',?)",
                        (dumps(dict(coverage_complete=False)),))
        self.db.execute("INSERT INTO pipeline_checks VALUES('check','run',2,'audit','{}',1)")

        def check(stage):
            before = self.db.total_changes
            result = desktop_workflow._check_progress(self.store,'run',2,stage,{'recheck':True})
            self.assertEqual(before,self.db.total_changes)
            return result

        self.assertEqual(check('audit')['remaining_windows'],1)
        self.db.execute("UPDATE requests SET receipt=?", (dumps(dict(coverage_complete=True)),))
        self.assertEqual(check('audit')['phase'],'local')
        self.assertEqual(check('audit')['expected'],'recheck')
        self.db.execute("UPDATE pipeline_chapters SET review='different'")
        self.assertIsNone(check('audit'))
        self.db.execute("UPDATE pipeline_chapters SET stage='recheck',review='review'")
        self.db.execute("UPDATE stage_window_plans SET stage='recheck',data=?",
                        (dumps(dict(windows=1,coverage=dict(events=[]))),))
        self.db.execute("UPDATE stage_tasks SET state='completed',result='{}'")
        self.assertTrue(check('recheck')['may_expand'])
        self.assertIsNone(check('recheck')['expected'])
