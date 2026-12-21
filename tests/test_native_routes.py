"""Synthetic desktop commands and frozen profiles. No provider or live library."""
import tempfile
import unittest
from unittest.mock import Mock

from test_pre_snapshot import create_example
from store import Store, dumps
import book_pipeline as flow
import desktop_contract as desktop
import desktop_work
import desktop_workflow
import model_routes
import native_api
import project_state
import segmentation
import session_schema


def profile(role, backend, mode='structured'):
    cfg = dict(backend=backend, model=backend+'-fixture', base_url=native_api.BASES[backend],
               local_only=False, output_mode=mode, reasoning_effort='auto')
    if role == 'translation':
        cfg.update(task='translate', draft_policy='reuse', conversion_policy='taiwan_phrases')
    else:
        cfg.update(max_source_chars=80000, input_presentation='markdown',
                   instruction_role='system', term_analysis=True)
    cfg.update(model_routes.describe(role, cfg))
    return cfg


class NativeRoutes(unittest.TestCase):
    def test_roles_and_contracts(self):
        for backend, protocol in [('gemini', 'gemini_generate_content'), ('anthropic', 'anthropic_messages')]:
            for role in model_routes.ROLES:
                for mode in ('legacy','structured','plain','sakura','galtransl'):
                    with self.subTest(backend=backend, role=role, mode=mode):
                        cfg = profile(role, backend, mode)
                        self.assertEqual(cfg['protocol'], protocol)
                        settings = dict(profiles={role:cfg})
                        if role == 'reference' or mode not in ('legacy','structured') and (
                                role != 'translation' or mode != 'plain'):
                            self.assertRaises(ValueError, session_schema.validate, 'setup', settings)
                        else:
                            session_schema.validate('setup', settings)
                            model_routes.validate_job(cfg)
                            self.assertEqual(flow.safe_config(cfg), {k:v for k,v in cfg.items() if k!='task'})

    def test_fixed_destination_and_auto_effort(self):
        for backend in native_api.BASES:
            cfg = profile('understanding', backend)
            model_routes.validate_job(dict(cfg, recheck_effort='auto'))
            for override in (dict(base_url='https://example.invalid/v1'), dict(local_only=True),
                             dict(protocol='openai_chat'), dict(service_kind='llama_cpp'),
                             dict(model='../escape'), dict(reasoning_effort='high'), dict(recheck_effort='low')):
                with self.subTest(backend=backend, override=override):
                    self.assertRaises(ValueError, model_routes.validate_job, dict(cfg, **override))
            empty = dict(cfg, model='')
            session_schema.validate('setup', dict(profiles=dict(understanding=empty)))
            self.assertRaises(ValueError, model_routes.validate_job, empty)
            self.assertRaises(ValueError, model_routes.attach_api_key, cfg, 'bad\nkey')
            self.assertNotIn('api_key', cfg)
            self.assertRaises(ValueError, session_schema.validate, 'setup',
                              dict(profiles=dict(understanding=dict(cfg, api_key='temporary'))))


class NativeCommands(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = tmp.name
        self.store = Store(tmp.name)
        self.addCleanup(lambda: self.store.db.close())
        self.bid, _, self.ids, self.pick = create_example(self.store, language='ja')
        self.profiles = dict(translation=profile('translation','gemini','plain'),
                             understanding=profile('understanding','anthropic'),
                             audit=profile('audit','gemini','legacy'))
        self.spec = dict(mode='pipeline', scope='book', language_overrides={'0':'ja'}, profiles=self.profiles)
        self.keys = {role:'temporary-'+role for role in self.profiles}
        self.launchers = {}

    def call(self, operation, **params):
        return desktop.handle(self.store, self.bid, operation, dict(api_version=1, **params),
                              launchers=self.launchers)['data']

    def command(self, spec, action):
        view = self.call('workflow', spec=spec)
        self.assertNotIn('api_key', dumps(view))
        target = view['actions'][action]
        self.assertTrue(target['enabled'], target['reason'])
        return dict(command_id='command-'+action, action=action, preview_revision=view['preview_revision'], spec=spec)

    def assert_clean(self):
        self.assertNotIn('temporary-', '\n'.join(self.store.db.iterdump()))
        self.assertNotIn('api_key', dumps(self.spec))

    def test_start_reopen_and_resume_with_fresh_role_keys(self):
        settings = project_state.get(self.store, self.bid, 'setup')
        settings['data']['profiles'] = self.profiles
        project_state.save(self.store, self.bid, 'setup', settings)
        def create(bid, args):
            profiles = dict(args['profiles'], workflow=args['workflow'], chapter_languages={'0':'ja'})
            self.assertEqual({k:profiles[k]['api_key'] for k in self.keys}, self.keys)
            return dict(id=flow.create(self.store, bid, profiles, [0], overrides={'0':'ja'}))
        self.launchers['pipeline'] = create
        cmd = self.command(self.spec, 'start')
        rid = self.call('confirm', **cmd, api_keys=self.keys)['run_id']
        self.addCleanup(flow.RUNTIME.pop, rid, None)
        self.assert_clean()
        self.store.db.close()
        self.store = Store(self.path)
        flow.recover(self.store)
        self.assertEqual(project_state.get(self.store, self.bid, 'setup')['data']['profiles'], self.profiles)
        self.assertTrue(self.call('confirm', **cmd)['replayed'])
        frozen = {k:flow.safe_config(v) for k,v in self.profiles.items()}
        status = desktop_work.current(self.store, self.bid, {})
        self.assertEqual(status['state'], 'paused')
        for role in self.profiles:
            self.assertEqual(status['config'][role], frozen[role])
        changed = dict(translation=profile('translation','anthropic','plain'))
        bad = self.command(dict(run=rid, profiles=changed), 'resume')
        with self.assertRaises(ValueError):
            self.call('confirm', **bad, api_keys=dict(translation='temporary-wrong-provider'))
        fresh = {k:v+'-fresh' for k,v in self.keys.items()}
        seen = []
        def stop(run, row, profiles):
            seen.append([flow.profile_for_stage(profiles, stage)['api_key']
                         for stage in ('translate','understand','audit','recheck','resolve')])
            flow.action(self.store, rid, 'pause')
            return False
        def resume(bid, key, args):
            flow.launch(self.store, key, args['profiles'], stop)
            return dict(saved=True)
        self.launchers['resume'] = resume
        cmd = dict(self.command(dict(run=rid), 'resume'), command_id='resume-fresh')
        self.call('confirm', **cmd, api_keys=fresh)
        flow.RUNTIME[rid]['thread'].join(5)
        self.assertNotIn('profiles', flow.RUNTIME[rid])
        self.assertEqual(seen, [[fresh[k] for k in ('translation','understanding','audit','understanding','understanding')]])
        self.assertTrue(self.call('confirm', **cmd)['replayed'])
        self.assert_clean()

    def test_translation_only_uses_frozen_destination(self):
        start = self.launchers['translate'] = Mock(return_value=dict(id='job'))
        cmd = self.command(dict(self.spec, mode='translate'), 'start')
        for role in ('understanding','reference'):
            with self.assertRaises(ValueError):
                self.call('confirm', **dict(cmd,command_id='blocked-'+role), api_keys={role:'temporary-other'})
        local = self.command(dict(self.spec,mode='translate',language_overrides={'0':'zh-Hant'}),'start')
        with self.assertRaises(ValueError):
            self.call('confirm', **dict(local,command_id='blocked-local'), api_keys=dict(translation='temporary-local'))
        start.assert_not_called()
        self.call('confirm', **cmd, api_keys=dict(translation=self.keys['translation']))
        config, _, _ = desktop_workflow.translation_plan_for_start(self.store, self.bid, start.call_args.args[0])
        self.assertEqual((config['backend'],config['api_key']), ('gemini',self.keys['translation']))
        self.assert_clean()

    def test_suggestion_uses_only_understanding_key(self):
        start = self.launchers['translate'] = Mock(return_value=dict(id='job'))
        unit = self.store.unit(self.store.units(self.bid,0)['items'][0]['id'])
        text = segmentation.join_parts(unit,['樹搖晃了。','𠮷野的悠也叫悠。','下雨了。'])
        selected = self.store.revision(unit,text,'fixture',select=True)
        spec = dict(query=dict(chapter=0,selection=self.pick), paragraph_id=self.ids[1], selected=selected,
                    version=1, draft_version=0, range_utf16=[7,8], before='悠', instruction='',
                    profile=self.profiles['understanding'])
        plan = self.call('suggestion',spec=spec)
        self.assertEqual(plan['endpoint'], native_api.BASES['anthropic'])
        cmd = dict(action='suggest', spec=spec, preview_revision=plan['preview_revision'])
        with self.assertRaises(ValueError):
            self.call('confirm', **cmd, command_id='blocked-role', api_keys=dict(translation='temporary-other'))
        start.assert_not_called()
        self.call('confirm', **cmd, command_id='suggestion-1', api_keys=dict(understanding=self.keys['understanding']))
        cfg = start.call_args.args[0]['config']
        self.assertEqual((cfg['backend'],cfg['api_key']), ('anthropic',self.keys['understanding']))
        self.assert_clean()
