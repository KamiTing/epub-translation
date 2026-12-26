"""Native recovery contract. All writes use isolated SQLite libraries."""
import sqlite3
import tempfile
import unittest

from test_pre_snapshot import create_example, save_parts
import desktop_contract as api
import drafts
import manual_review
import native_review
import review_state
from store import Conflict, Store, dumps


class DesktopDrafts(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = temp.name
        self.s = Store(self.folder)
        self.addCleanup(lambda: self.s.db.close())
        self.bid, _, self.ids, _ = create_example(self.s)
        self.key = self.s.units(self.bid)['items'][0]['id']

    def call(self, operation, **body):
        return api.handle(self.s,self.bid,operation,dict(api_version=1,**body))['data']

    def card(self):
        return self.call('snapshot',query=dict(chapter=0))['snapshot']['units'][0]

    def prepare(self, *, copy=True, active=True):
        save_parts(self.s,[0,1,2])
        self.base = self.s.revisions(self.key)[0]['text']
        self.active = self.base.replace('雲','白雲')
        self.late = self.base.replace('樹梢','林間')
        if active:
            drafts.save(self.s,self.key,dict(version=0,data=dict(version=1,text=self.active)))
        if copy:
            saved = drafts.save(self.s,self.key,dict(version=0,data=dict(version=int(active),text=self.late)))
            self.recovery = saved['recovery']

    def plan(self, index=0, action='adopt_draft'):
        card = self.card()
        item = card['draft_items'][index]
        spec = dict(chapter=0,unit_id=self.key,item_id=item['id'],item_version=item['version'],
                    **{k:card[k] for k in ('version','selected','draft_version','source_sha256')})
        view = self.call('draft',spec=spec)
        cmd = dict(spec=spec,preview_revision=view['preview_revision'],action=action,command_id='draft-test')
        return view, cmd

    def state(self):
        return {table:self.s.rows(f'SELECT * FROM {table} ORDER BY rowid')
                for table in ('units','revisions','workspace_drafts','draft_watermarks','draft_copies',
                              'paragraph_drafts','human_decisions','desktop_commands_v1','events','request_dispatches')}

    def restart(self):
        self.s.db.close()
        self.s = Store(self.folder)

    def protected(self, reason):
        before = self.state()
        for i in range(len(self.card()['draft_items'])):
            view,cmd = self.plan(i)
            self.assertEqual((view['adopt_blocked'],view['discard_blocked']),(reason,reason))
            for action in ('adopt_draft','discard_draft'):
                self.assertRaises(Conflict,self.call,'confirm',**dict(cmd,action=action))
        self.assertEqual(before,self.state())

    def test_all_active_and_late_copies_visible_read_only_then_one_revision_and_replay(self):
        self.prepare()
        self.assertEqual(len(drafts.copies(self.s,self.bid)),1)  # Old route filters fresh drafts.
        before = self.state()
        initial = self.s.db.total_changes
        view, cmd = self.plan()
        self.assertEqual(view['item_id'],'active')
        self.assertIn('白雲',view['text'])
        self.assertNotIn('[[',view['text'])
        self.assertEqual(self.plan(1)[0]['item_id'],self.recovery['id'])
        self.assertEqual(initial,self.s.db.total_changes)
        result = self.call('confirm',**cmd)
        self.restart()
        self.assertEqual(result,self.call('receipt',command_id='draft-test'))
        self.assertEqual(dict(result,replayed=True),self.call('confirm',**cmd))
        self.assertRaises(Conflict,self.call,'confirm',**dict(cmd,action='discard_draft'))
        self.assertRaises(Conflict,self.call,'confirm',**dict(cmd,command_id='second-click'))
        now = self.state()
        self.assertEqual(now['revisions'][:-1],before['revisions'])
        self.assertEqual(now['revisions'][-1]['author'],'人工')
        self.assertEqual(now['revisions'][-1]['text'],self.active)
        self.assertEqual(now['draft_copies'],before['draft_copies'])
        self.assertFalse(now['workspace_drafts'])
        self.assertEqual(now['paragraph_drafts'],before['paragraph_drafts'])
        self.assertEqual(len(now['desktop_commands_v1']),1)
        self.assertNotIn('白雲',dumps(result))
        self.assertTrue(all(self.card()['actions'][k]['enabled'] for k in ('edit','confirm')))

    def test_adopting_identical_copy_retains_unspecified_active_draft(self):
        self.prepare()
        drafts.save(self.s,self.key,dict(version=1,data=dict(version=1,text=self.late)))
        _,cmd = self.plan(1)
        self.call('confirm',**cmd)
        self.restart()
        self.assertEqual(drafts.get(self.s,self.key)['data']['text'],self.late)
        self.assertEqual(self.plan()[0]['adopt_blocked'],'same_text')
        self.assertEqual(self.card()['actions']['edit']['reason'],'working_copy')
        self.assertEqual([i['id'] for i in self.card()['draft_items']],['active'])

    def test_discard_one_of_two_copies_only_then_replay(self):
        self.prepare()
        drafts.save(self.s,self.key,dict(version=0,data=dict(version=1,text=self.late+'。')))
        before = self.state()
        _,cmd = self.plan(1,'discard_draft')
        result = self.call('confirm',**cmd)
        self.restart()
        self.assertEqual(result,self.call('receipt',command_id='draft-test'))
        self.assertTrue(self.call('confirm',**cmd)['replayed'])
        now = self.state()
        for table in ('units','workspace_drafts','draft_watermarks','revisions','paragraph_drafts'):
            self.assertEqual(before[table],now[table])
        self.assertEqual([i for i in before['draft_copies'] if i['id']!=result['item_id']],now['draft_copies'])
        self.assertEqual(self.card()['actions']['confirm']['reason'],'working_copy')

    def test_receipt_failure_rolls_back_both_actions_and_events(self):
        self.prepare()
        before = self.state()
        for index in (0,1):
            for action in ('adopt_draft','discard_draft'):
                with self.subTest(index=index,action=action):
                    _,cmd = self.plan(index,action)
                    self.s.db.execute("""CREATE TEMP TRIGGER reject_receipt BEFORE INSERT ON desktop_commands_v1
                        BEGIN SELECT RAISE(ABORT,'receipt failure'); END""")
                    self.assertRaisesRegex(sqlite3.IntegrityError,'receipt failure',self.call,'confirm',**cmd)
                    self.restart()
                    self.assertEqual(self.state(),before)
                    self.assertEqual(self.call('receipt',command_id='draft-test')['state'],'not_found')

    def test_other_window_new_draft_or_new_copy_while_comparing(self):
        self.prepare()
        other = Store(self.folder)
        self.addCleanup(other.db.close)
        for index in (1,0):
            _,cmd = self.plan(index)
            extra = dict(recovery=self.recovery) if index else {}
            drafts.save(other,self.key,dict(version=1,data=dict(version=1,text=self.late+'新'),**extra))
            before = self.state()
            for action in ('discard_draft','adopt_draft'):
                self.assertRaises(Conflict,self.call,'confirm',**dict(cmd,action=action))
            self.assertEqual(before,self.state())

    def test_stale_selected_origin_or_forged_item_and_text(self):
        self.prepare()
        _,cmd = self.plan(1)
        before = self.state()
        for change in (dict(version=True),dict(item_version=True),dict(draft_version=0),
                       dict(item_id='active'),dict(unit_id='another'),dict(source_sha256='other'),
                       dict(selected='another'),dict(text='forged')):
            with self.subTest(change=change):
                self.assertRaises(ValueError,self.call,'confirm',**dict(cmd,spec=dict(cmd['spec'],**change)))
        self.assertRaises(Conflict,self.call,'confirm',**dict(cmd,preview_revision='stale'))
        self.assertRaises(ValueError,self.call,'confirm',**dict(cmd,api_keys={'translation':'unused'}))
        self.assertEqual(before,self.state())
        self.s.edit(self.key,self.base+'。',1)
        self.assertRaises(Conflict,self.call,'confirm',**cmd)
        with self.s.atomic_write():
            self.s.db.execute("UPDATE workspace_drafts SET data=json_set(data,'$.sourceHash','other')")
        view, other = self.plan()
        self.assertEqual(view['adopt_blocked'],'source_changed')
        self.assertRaises(Conflict,self.call,'confirm',**dict(other,action='discard_draft'))

    def test_protection_changes_without_a_selection_change(self):
        self.prepare(active=False)
        _,cmd = self.plan()
        basis = self.card()['verification_basis']
        manual_review.save(self.s,self.key,dict(action='hold',basis=basis))
        self.protected('manual_hold')
        previous = manual_review.decision(self.s,self.s.unit(self.key))
        manual_review.save(self.s,self.key,dict(action='release',basis=basis,previous=previous['id']))
        self.assertRaises(Conflict,self.call,'confirm',**cmd)
        _,cmd = self.plan()
        review_state.verify_unit(self.s,self.key,dict(basis=self.card()['verification_basis']))
        self.assertRaises(Conflict,self.call,'confirm',**cmd)
        self.protected('finalized')

    def test_reopen_needs_reason_and_never_modifies_working_copies_or_other_units(self):
        self.prepare(copy=False,active=False)
        review_state.verify_unit(self.s,self.key,dict(basis=self.card()['verification_basis']))
        for text in (self.active,self.late):
            drafts.save(self.s,self.key,dict(version=0,data=dict(version=1,text=text)))
        self.protected('finalized')
        row = native_review.handle(self.s,self.bid,dict(chapter=0))['rows'][0]
        self.assertEqual(row['actions'],['reopen'])
        body = dict(chapter=0,unit=self.key,paragraphs=self.ids,revision=row['revision'],note='',
                    action='reopen',command_id='reopen-unit')
        self.assertRaises(Conflict,native_review.handle,self.s,self.bid,body)
        before = self.state()
        native_review.handle(self.s,self.bid,dict(body,note='需要逐段重新核對'))
        self.restart()
        after = self.state()
        for table in ('units','revisions','draft_watermarks','workspace_drafts','draft_copies','paragraph_drafts'):
            self.assertEqual(after[table],before[table])
        self.assertEqual(after['human_decisions'][:-1],before['human_decisions'])
        self.assertEqual(self.card()['finalization'],'reopened')
        self.assertEqual(self.card()['actions']['edit']['reason'],'working_copy')

    def test_release_is_explicit_and_scoped_even_for_a_rejection_with_an_active_draft(self):
        self.prepare(copy=False,active=False)
        for decision in ('hold','reject'):
            with self.subTest(decision=decision):
                basis = self.card()['verification_basis']
                manual_review.save(self.s,self.key,dict(action=decision,basis=basis,note='留待核對'))
                mark = self.card()['draft_version']
                for text in (self.active,self.late):
                    drafts.save(self.s,self.key,dict(version=mark,data=dict(version=1,text=text)))
                self.protected('manual_'+decision)
                def preview():
                    return native_review.handle(self.s,self.bid,dict(chapter=0))['rows'][0]
                row = preview()
                self.assertEqual(row['actions'],['release'])
                body = dict(chapter=0,unit=self.key,paragraphs=self.ids,revision=row['revision'],note='',
                            action='release',command_id='release-'+decision)
                self.assertRaises(Conflict,manual_review.save,self.s,self.key,
                                  dict(action='release',previous=row['previous'],basis=basis))
                self.assertRaises(Conflict,native_review.handle,self.s,self.bid,dict(body,action='finalize'))
                with self.s.atomic_write():
                    self.s.db.execute("INSERT INTO jobs VALUES(?,?,'{}','queued',0,0,1,NULL,2)",(decision,self.bid))
                self.assertEqual(preview()['actions'],[])
                self.assertRaises(Conflict,native_review.handle,self.s,self.bid,body)
                with self.s.atomic_write():
                    self.s.db.execute("UPDATE jobs SET state='interrupted' WHERE id=?",(decision,))
                drafts.save(self.s,self.key,dict(version=mark+1,data=dict(version=1,text=self.active+'。')))
                self.assertRaises(Conflict,native_review.handle,self.s,self.bid,body)
                before = self.state()
                native_review.handle(self.s,self.bid,dict(body,revision=preview()['revision']))
                self.restart()
                self.assertIsNone(manual_review.decision(self.s,self.s.unit(self.key)))
                self.assertEqual(self.card()['actions']['edit']['reason'],'working_copy')
                self.assertIsNone(self.plan()[0]['adopt_blocked'])
                after = self.state()
                for table in ('units','revisions','workspace_drafts','draft_copies','paragraph_drafts'):
                    self.assertEqual(before[table],after[table])
                drafts.discard(self.s,self.key,dict(version=mark+2))

    def test_locked_running_and_unresolved_even_with_working_copy(self):
        self.prepare()
        _,cmd = self.plan()
        with self.s.atomic_write():
            self.s.db.execute('UPDATE units SET locked=1')
        self.protected('locked_nonhuman')
        with self.s.atomic_write():
            self.s.db.execute('UPDATE units SET locked=0')
            self.s.db.execute("INSERT INTO book_pipelines VALUES ('run',?,'{}','running',1,NULL)",(self.bid,))
        self.protected('pipeline_active')
        self.assertRaises(Conflict,self.call,'confirm',**cmd)
        with self.s.atomic_write():
            self.s.db.execute("UPDATE book_pipelines SET state='completed'")
            self.s.db.execute("INSERT INTO jobs VALUES('pending',?,'{}','queued',0,0,1,NULL,2)",(self.bid,))
        self.protected('pipeline_active')
        with self.s.atomic_write():
            self.s.db.execute("UPDATE jobs SET state='interrupted' WHERE id='pending'")
            self.s.db.execute("INSERT INTO requests VALUES('unknown','pending',0,?,'{}',NULL)",(self.key,))
            self.s.db.execute("INSERT INTO request_dispatches VALUES('open','unknown','started',1,1)")
        self.protected('unresolved_request')

    def test_invalid_markup_can_be_inspected_without_exposing_generated_markers(self):
        self.prepare(copy=False)
        drafts.save(self.s,self.key,dict(version=1,data=dict(version=1,text='未完成[[abcdef01:0]]')))
        view,cmd = self.plan()
        self.assertEqual(view['text'],'未完成')
        self.assertEqual(view['adopt_blocked'],'invalid_text')
        self.assertRaises(Conflict,self.call,'confirm',**cmd)
        self.assertTrue(drafts.get(self.s,self.key)['data'])

    def test_partial_work_never_consumed(self):
        save_parts(self.s,[1])
        drafts.save(self.s,self.key,dict(version=0,data=dict(version=0,text='暫存稿')))
        self.protected('partial_draft')
        self.restart()
        self.assertEqual(self.state()['paragraph_drafts'][0]['text'],'雲擋住了陽光。')
