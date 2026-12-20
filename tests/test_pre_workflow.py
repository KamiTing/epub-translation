"""Synthetic PRE-02 cases. No server, external service, model or worker."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'core'))
from test_core import make_epub
from understanding_fixture import fixture
from store import Conflict, Store, dumps
from desktop_workflow import decide, translation_plan_for_start
import book_pipeline as flow
import hierarchy
import paragraph_drafts
import review_state
import segmentation
import translation_plan
import workflow_policy


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.s = Store(self.tmp.name)
        self.addCleanup(lambda: self.s.db.close())
        self.bid = self.s.import_book(make_epub('ja'), 'ja')
        self.rows = hierarchy.paragraphs(self.s, self.bid, 0)['items']
        self.part = self.rows[2]
        self.key = self.part['unit']
        self.selection = dict(revision=hierarchy.tree(self.s, self.bid)['works'][0]['revision'],
                              paragraphs={self.part['chapter']: [self.part['id']]})
        self.profiles = dict(translation=dict(backend='chat', model='original', api_key='private-key'),
                             understanding=dict(backend='chat', model='long', recheck_effort='high'))
        self.policy = dict(adoption='manual', manual_scope='all_units', pause_at=['draft','names'],
                           sampling=dict(percent=25, extra={self.key: '追加核對'}))
        self.body = dict(scope='hierarchy', selection=self.selection, language_overrides={'0':'ja'},
                         profiles=self.profiles, workflow=self.policy)

    def preview(self, **body):
        before = self.s.db.total_changes
        result = decide(self.s, self.bid, body)
        self.assertEqual(before, self.s.db.total_changes)
        self.assertNotIn('private-key', dumps(result))
        for action in result['actions'].values():
            self.assertEqual(action['enabled'], bool(action['body']))
            self.assertEqual(action['enabled'], not bool(action['reason']))
        return result

    def create(self):
        first = self.preview(**self.body)
        command = first['actions']['start']
        self.assertTrue(command['enabled'], command)
        plan = review_state.preview(self.s, self.bid, command['body'])
        self.assertEqual(command['body']['preview_revision'], plan['preview_revision'])
        profiles = dict(self.profiles, workflow=first['workflow'], unit_scope=plan['unit_scope'],
                        chapter_languages=plan['chapter_languages'])
        return flow.create(self.s, self.bid, profiles, plan['chapters'], overrides={'0':'ja'})

    def reopen(self):
        self.s.db.close()
        self.s = Store(self.tmp.name)
        flow.recover(self.s)

    def test_mode_round_trip_preserves_confirmation_sampling_pauses_and_selection(self):
        human = self.preview(**self.body)
        machine = self.preview(**self.body, review_mode='machine')
        self.assertEqual(machine['workflow']['adoption'], 'automatic')
        self.assertNotIn('pause_at', machine['workflow'])
        self.assertEqual(machine['human_workflow'], human['workflow'])
        self.assertEqual(machine['workflow']['sampling'], human['workflow']['sampling'])
        back = self.preview(**dict(self.body, workflow=machine['workflow'], review_mode='human'))
        self.assertEqual(back, human)
        self.assertEqual(back['preview']['unit_scope'], machine['preview']['unit_scope'])
        self.assertNotEqual(back['preview']['preview_revision'], machine['preview']['preview_revision'])
        checks = {k: dict(target_hash='same', verdict='approved') for k in ('audit','recheck')}
        self.assertEqual(workflow_policy.adoption_decision(back['workflow'],'same',checks,
                                                         changed=False)['reason'], 'await_human')

    def test_change_stays_paused_across_reopen_and_resume_ignores_new_setup(self):
        run = self.create()
        old = self.preview(run=run)['actions']['resume']['body']['profiles']
        for mode in ('machine','human'):
            result = self.preview(run=run, review_mode=mode)
            self.assertFalse(result['actions']['resume']['enabled'])
            switch = result['actions']['change_policy']
            self.assertTrue(switch['enabled'], switch)
            with self.assertRaises(Conflict):
                flow.change_policy(self.s, run, dict(switch['body'], preview_revision='old'), True)
            flow.change_policy(self.s, run, switch['body'], True)
            self.reopen()
            self.assertEqual(self.s.db.execute('SELECT state FROM book_pipelines').fetchone()[0], 'paused')
            self.assertFalse(self.s.rows('SELECT id FROM jobs'))
            self.assertFalse(self.s.rows('SELECT id FROM requests'))
            after = self.preview(run=run, scope='book', profiles={'translation':dict(model='next')})
            profiles = after['actions']['resume']['body']['profiles']
            self.assertEqual(profiles['workflow']['review_mode'], mode)
            self.assertEqual(profiles['translation']['model'], 'original')
            for key in ('unit_scope','chapter_languages','understanding'):
                self.assertEqual(profiles[key], old[key])
            with self.assertRaises(Conflict):
                flow.validate_resume(self.s, run, dict(profiles, unit_scope={}))
        self.assertEqual(old['workflow'], profiles['workflow'])
        self.assertEqual(old['translation'], profiles['translation'])

    def test_resume_skips_finished_chapter_and_retains_disabled_checks(self):
        self.bid = self.s.import_book(fixture(long=False), 'ja')
        profiles = dict(self.profiles, workflow=dict(self.policy, recheck=False))
        run = flow.create(self.s, self.bid, profiles, [0,1])
        with self.s.db:
            self.s.db.execute("UPDATE pipeline_chapters SET stage='done',state='completed' WHERE run=? AND chapter=0",
                              (run,))
        self.reopen()
        result = self.preview(run=run, chapters=[0], workflow=dict(recheck=True))
        self.assertFalse(result['workflow']['recheck'])
        self.assertEqual([x['chapter'] for x in result['preview']['execution_plan']], [1])
        self.assertEqual([x['chapter'] for x in result['preview']['chapters']], [0,1])
        machine = self.preview(run=run, review_mode='machine')
        self.assertFalse(machine['workflow']['recheck'])
        self.assertNotIn('sampling', machine['workflow'])
        self.assertEqual(machine['human_workflow'], result['workflow'])

    def test_unknown_after_preview_blocks_switch_and_single_volume_launch(self):
        run = self.create()
        resume = self.preview(run=run)['actions']['resume']['body']
        switch = self.preview(run=run, review_mode='machine')['actions']['change_policy']['body']
        with self.s.db:
            self.s.db.execute("INSERT INTO jobs(id,book,config,state) VALUES('j',?,?,'interrupted')",
                              (self.bid, dumps(dict(_pipeline_id=run))))
            self.s.db.execute("INSERT INTO requests VALUES ('r','j',0,?,'{}',NULL)", (self.key,))
            self.s.db.execute("INSERT INTO request_dispatches VALUES('dispatch','r','started',1,1)")
        for name, body in [('resume',dict(run=run)), ('change_policy',dict(run=run, review_mode='machine')),
                           ('start',dict(self.body, mode='translate'))]:
            self.assertFalse(self.preview(**body)['actions'][name]['enabled'])
        with self.assertRaises(Conflict):
            flow.launch(self.s, run, resume['profiles'], self.fail)
        with self.assertRaises(Conflict):
            flow.change_policy(self.s, run, switch, True)
        self.assertEqual(len(self.s.rows('SELECT id FROM requests')), 1)
        self.assertNotIn(run, flow.RUNTIME)

    def test_partial_both_modes_and_existing_draft_only_missing(self):
        plan = self.preview(**self.body)['preview']
        only = self.preview(**self.body, mode='translate')
        self.assertEqual(only['preview']['unit_scope'], plan['unit_scope'])
        self.assertEqual(only['preview']['counts'], dict(units=1, paragraphs=1))
        command = only['actions']['start']['body']
        config, ids, routes = translation_plan_for_start(self.s, self.bid, command)
        self.assertEqual((ids,routes), ([self.key],{'0':'ja'}))
        self.assertEqual(config['_blocks'], {self.key:[self.part['block']]})
        self.assertTrue(config['_selected_only'])
        self.assertEqual(plan['execution_plan'][0]['obligations']['rows'][0]['blocks'], config['_blocks'][self.key])
        with self.assertRaises(Conflict):
            translation_plan_for_start(self.s, self.bid, dict(command, selection=dict(self.selection, all=True)))
        u = self.s.unit(self.key)
        snap = paragraph_drafts.snapshot(self.s, u, config['_blocks'][self.key], dict(config, backend='convert'), [])
        self.assertEqual(snap['source_text'], u['parts'][1]['source_text'])
        with self.s.db:
            self.s.db.execute("INSERT INTO requests VALUES ('p','test',0,?,?,'{}')", (self.key,dumps(snap)))
            self.assertIsNone(paragraph_drafts.assemble(self.s, u, snap, '已保存。', 'p'))
        self.reopen()
        with self.assertRaises(Conflict):
            translation_plan_for_start(self.s, self.bid, command)
        for mode in ('translate','pipeline'):
            seen = self.preview(**self.body, mode=mode)
            self.assertEqual(seen['preview']['draft_counts']['reuse'], 1)
            self.assertEqual(seen['preview']['draft_counts']['translate'], 0)
        self.assertFalse(self.preview(**self.body, mode='translate')['actions']['start']['enabled'])
        full = self.preview(mode='translate', scope='book', profiles=self.profiles, language_overrides={'0':'ja'})
        self.assertEqual(full['preview']['counts'], dict(units=2, paragraphs=6))
        self.assertEqual(full['preview']['blocks'][self.key], [r['block'] for r in self.rows
                         if r['unit']==self.key and r!=self.part])
        actions = full['preview']['draft_actions']
        self.assertEqual(actions['reuse'], {self.key:[self.part['block']]})
        self.assertEqual(actions['new'][self.key], full['preview']['blocks'][self.key])
        self.assertFalse(actions['redo'])
        self.profiles['translation']['draft_policy'] = 'retranslate'
        redo = self.preview(**self.body, mode='translate')
        self.assertEqual(redo['preview']['blocks'], {self.key:[self.part['block']]})
        self.assertEqual(redo['preview']['draft_actions']['redo'], redo['preview']['blocks'])
        check = self.preview(**self.body)['preview']['execution_plan'][0]
        self.assertEqual(check['draft_actions'], redo['preview']['draft_actions'])

    def test_unlocked_finalized_blocks_retranslation_even_after_preview(self):
        key = self.rows[0]['unit']
        with self.s.db:
            self.s._revision(self.s.unit(key), '第一章', '機器', select=True, expected=0)
        self.assertFalse(self.s.unit(key)['locked'])
        self.profiles['translation']['draft_policy'] = 'retranslate'
        settings = dict(scope='chapter', chapters=[0], profiles=self.profiles, language_overrides={'0':'ja'})
        old = self.preview(**settings, mode='translate')['actions']['start']['body']
        review_state.verify_unit(self.s, key, dict(basis=review_state.projection(self.s,self.bid)['_unit_basis'][key]))
        with self.assertRaises(Conflict):
            translation_plan_for_start(self.s, self.bid, old)
        for mode in ('translate','pipeline'):
            result = self.preview(**settings, mode=mode)
            self.assertEqual(result['preview']['draft_counts']['protected'], 1)
            self.assertEqual(result['preview']['draft_counts']['translate'], 1)
        self.assertFalse(self.s.unit(key)['locked'])
        self.assertEqual(translation_plan.plan(self.s, [key], dict(draft_policy='retranslate'))['protected'], [key])

    def test_standalone_does_not_resend_or_adopt_unselected_candidate(self):
        key = self.rows[0]['unit']
        u = self.s.unit(key)
        packet = dict(task='translate', unit_id=key, source_revision=self.bid,
                      source_text=u['source_text'], source_sha256=u['source_sha256'])
        with self.s.db:
            self.s.db.execute("INSERT INTO jobs(id,book,config,state) VALUES('j',?,'{}','completed')", (self.bid,))
            self.s.db.execute("INSERT INTO requests VALUES ('r','j',0,?,?,NULL)", (key,dumps(packet)))
            rid = self.s.revision(u, '候選標題', 'chat', 'r')
            self.s.db.execute("UPDATE requests SET receipt=? WHERE id='r'",
                              (dumps(dict(saved=True, candidate_id=rid)),))
        self.reopen()
        ids = [key, self.key]
        before = self.s.db.total_changes
        for config in ({}, dict(draft_policy='reuse'), dict(draft_policy='reunderstand')):
            self.assertEqual(translation_plan.plan(self.s, ids, config),
                             dict(translate=[self.key], reuse=[], protected=[key]))
        self.assertEqual(translation_plan.plan(self.s, ids, dict(draft_policy='retranslate'))['translate'], ids)
        self.assertIsNone(self.s.unit(key)['selected'])
        self.assertEqual(before, self.s.db.total_changes)
        with self.s.db:
            self.s.db.execute("INSERT INTO review_findings(id,unit,state,candidate,data) VALUES('f',?,'rejected',?,'{}')",
                              (key, rid))
        self.assertEqual(translation_plan.plan(self.s, ids, {})['translate'], ids)

    def test_only_explicit_retranslation_targets_selected_part_not_neighbors(self):
        original = self.s.unit(self.key)
        with self.s.db:
            self.s._revision(original, original['source_text'], '機器', select=True, expected=0)
        self.assertFalse(self.preview(**self.body, mode='translate')['actions']['start']['enabled'])
        self.profiles['translation']['draft_policy'] = 'retranslate'
        run = self.preview(**self.body, mode='translate')
        config, ids, _ = translation_plan_for_start(self.s, self.bid, run['actions']['start']['body'])
        self.assertEqual(ids, [self.key])
        current = self.s.unit(self.key)
        snap = paragraph_drafts.snapshot(self.s, current, config['_blocks'][self.key], dict(config, backend='convert'), [])
        with self.s.db:
            self.s.db.execute("INSERT INTO requests VALUES ('p','test',0,?,?,'{}')", (self.key,dumps(snap)))
            merged = paragraph_drafts.assemble(self.s, current, snap, '重譯稿。', 'p')
        expected = segmentation.split_parts(original, original['source_text'])
        expected[1] = '重譯稿。'
        self.assertEqual(segmentation.split_parts(current, merged), expected)

    def test_no_implicit_book_or_stale_selection(self):
        for mode in ('translate','pipeline'):
            for changes in (dict(scope='book'), dict(scope='selected'), dict(selection={}),
                            dict(selection=dict(self.selection, revision='stale'))):
                self.assertFalse(self.preview(**dict(self.body, mode=mode, **changes))['actions']['start']['enabled'])
            for field in ('_blocks','_pipeline_stage','_only_units','_selected_only'):
                profiles = dict(self.profiles, translation=dict(self.profiles['translation'], **{field:'x'}))
                bad = self.preview(**dict(self.body, mode=mode, profiles=profiles))
                self.assertFalse(bad['actions']['start']['enabled'])

    def test_local_route_closes_model_settings_and_requires_preview(self):
        self.bid = self.s.import_book(make_epub(), 'zh-Hans')
        req = self.preview(mode='translate', scope='book', language_overrides={'0':'zh-Hans'},
                           profiles=self.profiles)['actions']['start']['body']
        config, ids, _ = translation_plan_for_start(self.s, self.bid, req)
        self.assertEqual(config['backend'], 'convert')
        self.assertFalse(config['model'])
        self.assertNotIn('api_key', config)
        self.assertEqual(len(ids), 2)
        del req['preview_revision']
        with self.assertRaises(Conflict):
            translation_plan_for_start(self.s, self.bid, req)


if __name__ == '__main__':
    unittest.main()
