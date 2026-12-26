"""Historical worker and receipt checks. Compiled WPF cases run in native_profiles."""
import json
import queue
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'core'))
import book_pipeline
import local_services as host
import model_reports
import model_routes
import project_state
import providers
import server
from store import Conflict,Store,dumps
from test_local_services import FakeChild
from test_model_roles import profiles,JA,sample
from test_reliable_dispatch import message,transport


def historical_profiles():
    """Pre-retirement renderer cases only. WPF settings must come from its dialog."""
    matrix=json.loads((ROOT/'tests/fixtures/legacy_profiles.json').read_text(encoding='utf8'))
    return [dict(translation=matrix['translation'] | row,
                 understanding=dict(matrix['review'],profile_role='understanding'),
                 audit=dict(matrix['review'],profile_role='audit'),reference=matrix['reference'])
            for row in matrix['cases']]


class ProfileRoundtrip(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        s=self.s=Store(tmp.name)
        self.addCleanup(s.db.close)
        swap=patch.object(server,'store',s)
        swap.start()
        self.addCleanup(swap.stop)

    def send(self,cfg,reply_effort=None):
        bid=self.s.import_book(sample(JA,JA),'ja')
        received=[]
        def respond(request,timeout):
            received.append((request.full_url,json.loads(request.data)))
            text='少女問道，明天要出門嗎？'
            if cfg['output_mode']!='plain':
                text=dumps(dict(translations=[{'id':1,'text':text}],names=[],doubts=[]))
            return transport(dict(message(text),reasoning_effort=reply_effort))
        with patch('providers.urllib.request.build_opener') as opener:
            opener.return_value.open.side_effect=respond
            job=server.start_job(dict(book=bid,scope='chapter',chapter=0,config=cfg,language_overrides={}))['id']
            import time
            deadline=time.monotonic()+5
            while not server.controls[job]['finished'] and time.monotonic()<deadline:
                time.sleep(.01)
        saved=self.s.db.execute('SELECT state,error FROM jobs WHERE id=?',(job,)).fetchone()
        self.assertEqual(saved[0],'completed',saved[1])
        row=self.s.db.execute('SELECT id,receipt FROM requests WHERE job=?',(job,)).fetchone()
        self.assertTrue(row[1])
        self.assertEqual(len(received),1)
        url,wire=received[0]
        self.assertEqual(url,cfg['base_url']+'/chat/completions')
        self.assertEqual(wire['model'],cfg['model'])
        self.assertIs(wire['enable_thinking'],False)
        self.assertEqual('response_format' in wire,cfg['output_mode']=='structured')
        return bid,row[0]

    def test_historical_snapshots_still_route_without_rewriting_them(self):
        self.exercise_profiles(historical_profiles())

    def exercise_profiles(self, configs):
        self.assertEqual(len(configs),7)
        events=[]
        pool=host.Pool()
        def probe(p):
            if not events and host.preset(p):
                return 'offline',[]
            return 'ready',[{'id':p['model']}]
        with patch.object(host,'pool',pool),patch.object(host,'probe',side_effect=probe) as checked,\
             patch.object(host,'launch',side_effect=lambda root,name:FakeChild(name,events)):
            try:
                for settings in configs:
                    bid=self.s.import_book(sample(JA,JA),'ja')
                    project_state.save(self.s,bid,'setup',{'data':{'profiles':settings},'version':0})
                    restored=project_state.get(self.s,bid,'setup')['data']['profiles']
                    self.assertEqual(restored,settings)
                    book_pipeline.validate_profiles(restored,'ja')
                    cfg=restored['translation']
                    self.assertTrue(host.target(cfg))
                    self.assertEqual(host.preset(cfg),'qwen4' if cfg['base_url'].endswith(':11441/v1') else None)
                    _,rid=self.send(cfg)
                    report=model_reports.read(self.s,rid)
                    self.assertEqual(report['verified_model'],cfg['model'])
                    self.assertEqual(report['owner'],'workshop' if host.preset(cfg) else 'external')
                    self.assertEqual(report['sent'],'off')
                    self.assertEqual(report['effort_state'],'unknown')
                    self.assertEqual(project_state.get(self.s,bid,'setup')['data']['profiles'],settings)
                self.assertGreaterEqual(checked.call_count,len(configs))
            finally:
                pool.close()
        self.assertEqual(events,['start qwen4','stop qwen4'])

    def test_custom_endpoint_unavailable_does_not_fall_back(self):
        cfg=dict(profiles()['reference'],profile_role='translation',prompt_template='draft',
                 service_kind='basalt',base_url='http://127.0.0.1:17402/v1')
        with patch.object(host,'probe',return_value=('offline',[])),patch.object(host,'launch') as launch:
            with self.assertRaisesRegex(providers.ProviderError,'自訂端點'):
                with type(host.pool)().hold(ROOT,cfg,threading.Event(),{}):
                    self.fail('should not dispatch')
            launch.assert_not_called()
        with self.assertRaises(ValueError):
            model_routes.validate('translation',dict(cfg,protocol='openai_chat'))
        old=dict(backend='chat',base_url='http://127.0.0.1:11434/v1',output_mode='structured')
        self.assertEqual(model_routes.protocol(old,'audit'),'openai_chat')
        self.assertEqual(model_routes.protocol(dict(old,task='review_chapters')),'openai_chat')

    def test_completed_turn_differs_from_session(self):
        c=object.__new__(providers.Codex)
        c.root=ROOT
        c.reasoning_effort='high'
        c.catalog=lambda:{'models':[dict(id='test',efforts=['low','high'],default_effort='high')]}
        c.events=queue.Queue()
        c.events.put(dict(method='turn/completed',params={'turn':dict(id='turn',status='completed',reasoningEffort='low')}))
        calls=[]
        def invoke(method,params):
            calls.append(method)
            return {'thread/start':dict(thread=dict(id='t'),model='test',reasoningEffort='high'),
                    'mcpServerStatus/list':dict(data=[dict(name='epub',tools={'epub_submit_candidates':{}})]),
                    'turn/start':dict(turn=dict(id='turn',reasoningEffort='high'))}[method]
        c.call=invoke
        with model_reports.observe(dict(backend='codex',model='test',reasoning_effort='high')) as stats:
            c.translate('test','test-rid',threading.Event(),lambda msg:None)
        self.assertEqual(stats['effort_state'],'needs_confirmation')
        self.assertEqual([stats[k] for k in ('selected','sent','session','reported')],['high','high','high','low'])
        self.assertEqual(calls.count('turn/start'),1)

    def test_acknowledge_does_not_touch_usage_or_receipt(self):
        cfg=dict(profiles()['reference'],profile_role='translation',prompt_template='draft')
        with patch.object(host,'probe',return_value=('ready',[{'id':cfg['model']}])):
            bid,rid=self.send(cfg,'on')
        before=self.s.rows('SELECT * FROM model_usage'),self.s.rows('SELECT receipt FROM requests')
        self.assertTrue(before[0])
        history=server.dispatches(bid)
        self.assertFalse(history['pending'])
        row,=history['effort_alerts']
        self.assertTrue(row['saved'])
        self.assertEqual(row['inference']['effort_difference'],dict(sent='off',reported='on'))
        with self.assertRaises(Conflict):
            server.acknowledge_effort('wrong',rid,row)
        with self.assertRaises(Conflict):
            server.acknowledge_effort(bid,rid,dict(updated=0))
        self.assertTrue(server.acknowledge_effort(bid,rid,row)['acknowledged'])
        self.assertFalse(server.dispatches(bid)['effort_alerts'])
        self.assertEqual(model_reports.read(self.s,rid)['effort_state'],'acknowledged')
        self.assertEqual(before,(self.s.rows('SELECT * FROM model_usage'),self.s.rows('SELECT receipt FROM requests')))
        self.assertEqual(len(self.s.rows('SELECT * FROM request_dispatches')),1)

    def test_original_untagged_basalt_profile_is_not_rewritten_by_dispatch(self):
        original=dict(backend='chat',model='qwen4-mtp:128k',local_only=True,
                      base_url='http://127.0.0.1:11441/v1')
        with patch.object(host,'probe',return_value=('ready',[{'id':original['model']}])) as probe, \
             patch.object(host,'launch') as launch:
            for mode in ('legacy','plain','structured'):
                cfg=dict(original,output_mode=mode)
                before=dict(cfg)
                _,rid=self.send(cfg)
                self.assertEqual(cfg,before)
                record=model_reports.read(self.s,rid)
                self.assertEqual(record['protocol'],'basalt_chat')
                self.assertEqual(record['sent'],'off')
                self.assertEqual(record['owner'],'external')
            launch.assert_not_called()
            self.assertGreaterEqual(probe.call_count,3)
