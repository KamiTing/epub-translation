"""Capture real request bodies without a provider, key, or personal library."""
import json
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
import book_pipeline
import context_plan
import desktop_workflow
import model_reports
import model_routes
import providers
import review_provider
import stage_windows
import test_native_suggestion as suggestions
import test_reliable_dispatch as dispatch
from store import Conflict


def profile(role,backend,effort,**extra):
    cfg=dict(backend=backend,model='gpt-6.3-astra',output_mode='structured',
             base_url='https://api.openai.com/v1',local_only=False,
             reasoning_effort=effort,output_reserve_tokens=8192,**extra)
    return dict(cfg,**model_routes.describe(role,cfg))


def answer(backend,text,reported):
    if backend=='chat':
        return dict(dispatch.message(text),reasoning_effort=reported)
    return dict(status='completed',reasoning=dict(effort=reported),
                output=[dict(type='reasoning',content=None,summary=['private']),
                        dict(type='message',content=[dict(type='output_text',text=text)])])


class OpenAIDelivery(unittest.TestCase):
    def setUp(self):
        mock=patch('providers.urllib.request.build_opener')
        self.http=mock.start().return_value.open
        self.addCleanup(mock.stop)

    def fixture(self,case):
        instance=case()
        self.addCleanup(instance.doCleanups)
        instance.setUp()
        return instance

    def check_body(self,body,backend,level):
        chat=backend=='chat'
        self.assertFalse({'max_tokens','temperature','top_p','logprobs','top_logprobs'} & body.keys())
        self.assertNotIn('reasoning' if chat else 'reasoning_effort',body)
        self.assertEqual(body['max_completion_tokens' if chat else 'max_output_tokens'],8192)
        self.assertIn('response_format' if chat else 'text',body)
        self.assertEqual(body.get('reasoning_effort') if chat else body.get('reasoning',{}).get('effort'),level)

    def test_desktop_freezes_four_levels_and_lookup_turns_keep_their_stage(self):
        worker=self.fixture(dispatch.Recovery)
        for backend in ('chat','responses'):
            with self.subTest(backend=backend):
                levels=dict(translate='low',understand='medium',audit='high',recheck='xhigh')
                configs=desktop_workflow._profiles(dict(
                    translation=profile('translation',backend,'low'),
                    understanding=profile('understanding',backend,'medium',recheck_effort='xhigh'),
                    audit=profile('audit',backend,'high')))
                bid=worker.store.import_book(dispatch.fixture(False),'ja','source')
                run=book_pipeline.create(worker.store,bid,configs,[0])
                _,frozen=book_pipeline.validate_resume(worker.store,run,configs)
                changed=dict(configs,understanding=dict(configs['understanding'],recheck_effort='low'))
                with self.assertRaises(Conflict):
                    book_pipeline.validate_resume(worker.store,run,changed)
                for stage,level in levels.items():
                    cfg=book_pipeline.profile_for_stage(frozen,stage)
                    self.http.reset_mock()
                    snap=dict(task='review_chapters',max_lookup_calls=1,output_contract='JSON',draft_chapters=[])
                    replies=(['{"text":"星霧"}'] if stage=='translate' else
                             ['{"need_source":[{"unit_id":"sample","offset":0}]}','{"done":true}'])
                    self.http.side_effect=[dispatch.transport(answer(backend,text,level)) for text in replies]
                    with model_reports.observe(cfg) as report:
                        if stage=='translate':
                            self.assertEqual(providers.translate_api(cfg,dict(task='translate',source_text='星霧')),'星霧')
                        else:
                            review_provider.review_api(cfg,snap,lambda *_:dict(text='星霧'),lambda _:None,threading.Event())
                    self.assertEqual((report['selected'],report['sent'],report['reported'],report['effort_state']),
                                     (level,level,level,'matched'))
                    self.assertEqual(self.http.call_count,len(replies))
                    for call in self.http.call_args_list:
                        req=call.args[0]
                        self.assertEqual(req.full_url,cfg['base_url']+('/responses' if backend=='responses' else '/chat/completions'))
                        self.check_body(json.loads(req.data),backend,level)
                    if stage!='translate':
                        size=context_plan.size(json.loads(self.http.call_args_list[0].args[0].data))
                        self.assertTrue(stage_windows.fits(snap,dict(cfg,input_budget_tokens=size)))
                        self.assertFalse(stage_windows.fits(snap,dict(cfg,input_budget_tokens=size-1)))
                self.assertEqual(frozen['understanding']['reasoning_effort'],'medium')

    def test_selection_uses_understanding_and_reports_a_different_response(self):
        ui=self.fixture(suggestions.NativeSuggestion)
        ui.spec['profile']=profile('understanding','responses','medium',recheck_effort='max')
        ui.send()
        cfg=json.loads(ui.s.db.execute("SELECT config FROM jobs WHERE id='job'").fetchone()[0])
        self.http.return_value=dispatch.transport(answer('responses','{"text":"小悠"}','low'))
        with model_reports.observe(cfg) as report:
            self.assertEqual(providers.translate_api(cfg,dict(task=cfg['task'],selection=ui.span)),'小悠')
        self.check_body(json.loads(self.http.call_args.args[0].data),'responses','medium')
        self.assertEqual(report['effort_difference'],dict(sent='medium',reported='low'))
        self.assertEqual(report['effort_state'],'needs_confirmation')

    def test_first_draft_restart_replays_identical_wire_without_resending(self):
        for backend in ('chat','responses'):
            worker=self.fixture(dispatch.Recovery)
            cfg=profile('translation',backend,'high')
            text=json.dumps(dict(translations=[dict(id=1,text='星霧之都。')],doubts=[],names=[]))
            rid=worker.interrupt(answer(backend,text,None),**cfg)
            self.check_body(worker.sent[0],backend,'high')
            report=model_reports.read(worker.store,rid)
            self.assertEqual((report['sent'],report['reported'],report['effort_state']),('high',None,'unknown'))
            self.assertEqual(worker.offline()[0]['state'],'recovered')
            self.assertEqual(worker.offline(),[])
            self.assertEqual(len(worker.sent),1)

    def test_unsupported_and_foreign_settings_never_reach_transport(self):
        cfg=profile('understanding','chat','high')
        for extra in (dict(recheck_effort='max'),dict(reasoning_effort='bogus'),
                      dict(model='gpt-4o'),dict(model='gpt-6.3-astra-extra')):
            bad=dict(cfg,**extra)
            with self.assertRaises(ValueError):
                model_routes.validate_job(bad)
            with self.assertRaises(ValueError):
                providers.translate_api(bad,dict(task='rewrite_selection'))
        for url in ('https://api.openai.com.example.org/v1','http://127.0.0.1:8888/v1'):
            bad=dict(cfg,base_url=url)
            with self.assertRaises(ValueError):
                model_routes.validate_job(bad)
            self.assertEqual(providers.wire_request(bad,'chat/completions',{}),('chat/completions',{}))
        self.http.assert_not_called()

    def test_auto_omits_effort_and_explicit_levels_keep_schema_and_limits(self):
        for backend,path in [('chat','chat/completions'),('responses','responses')]:
            cfg=profile('translation',backend,'auto')
            cfg['model']='custom-unlisted'
            self.http.return_value=dispatch.transport(answer(backend,'{"text":"燈塔"}',None))
            providers.translate_api(cfg,dict(task='translate',source_text='灯台'))
            self.check_body(json.loads(self.http.call_args.args[0].data),backend,None)
            cfg.update(model='gpt-5-mini-2025-08-07',reasoning_effort='minimal')
            original=dict(model=cfg['model'],temperature=0,top_p=.1,max_tokens=2000)
            _,body=providers.wire_request(cfg,path,original)
            self.assertEqual(body['max_completion_tokens' if backend=='chat' else 'max_output_tokens'],2000)
            self.assertFalse({'temperature','top_p','max_tokens'} & body.keys())
            self.assertEqual(original['temperature'],0)


if __name__=='__main__':
    unittest.main()
