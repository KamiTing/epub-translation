"""The native view reads one book, one precise selection, and durable receipts."""
import tempfile
import threading
import unittest

from test_pre_snapshot import Store, create_example, dumps, save_parts, snapshot
import desktop_contract
import desktop_work
import desktop_workflow


class NativeWorkTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(folder.name)
        self.addCleanup(lambda: self.store.db.close())
        self.book, _, self.ids, self.pick = create_example(self.store)

    def test_opt_in_text_preserves_the_second_piece_without_promoting_a_unit(self):
        save_parts(self.store, [1])
        with self.assertRaises(ValueError):
            desktop_contract.query_args(dict(chapter=0, include_text=1))
        summary = snapshot(self.store, self.book, dict(chapter=0))
        self.assertNotIn('source', summary['paragraphs'][1])
        page = snapshot(self.store, self.book, dict(chapter=0, include_text=True))
        rows = page['paragraphs']
        self.assertEqual([row['partial_text'] for row in rows], [None, '雲擋住了陽光。', None])
        self.assertEqual(rows[1]['source'], '云挡住了阳光。')
        self.assertFalse(any(row['target'] for row in rows))
        self.assertEqual(page['missing'], self.ids[::2])

    def test_pause_requires_a_checkpoint_and_restart_cannot_force_overwrite(self):
        save_parts(self.store, [1])
        all_three = dict(revision=self.pick['revision'], all=True)
        profile = dict(backend='chat', model='sample', draft_policy='retranslate')
        config = dict(backend='convert', task='translate', _desktop_selection=all_three,
                      _desktop_languages={'0':'zh-Hans'}, _desktop_profile=profile)
        db = self.store.db
        with db:
            db.execute("INSERT INTO jobs VALUES(?,?,?,'paused',0,1,0,NULL,2)",
                       ('job', self.book, dumps(config)))
        control = dict(pause=threading.Event(), finished=False)
        control['pause'].set()
        def read():
            return desktop_work.current(self.store, self.book, {'job':control})
        self.assertFalse(read()['safe_to_close'])
        control['at_boundary'] = True
        self.assertTrue(read()['safe_to_close'])
        self.assertEqual(read()['saved_paragraphs'], 1)
        self.assertEqual(read()['selected_units'], 0)
        control['finished'] = True
        with db:
            db.execute("UPDATE jobs SET state='interrupted',error='authorization: secret' WHERE id='job'")
        before = db.total_changes
        status = read()
        self.assertNotIn('secret', dumps(status))
        spec = status['restart_spec']
        self.assertEqual(spec['profiles']['translation']['draft_policy'], 'reuse')
        preview = desktop_workflow.decide(self.store, self.book, spec)['preview']
        actions = preview['draft_actions']
        self.assertEqual(sum(map(len, actions['new'].values())), 2)
        self.assertEqual(sum(map(len, actions['reuse'].values())), 1)
        self.assertEqual(db.total_changes, before)
        with db:
            db.execute("INSERT INTO desktop_commands_v1 VALUES(?,?,?,?,3)",
                       (self.book, 'unknown', 'launch', dumps(dict(state='unknown'))))
        self.assertIsNone(read()['restart_spec'])
        self.assertEqual(read()['unknown_command_id'], 'unknown')
