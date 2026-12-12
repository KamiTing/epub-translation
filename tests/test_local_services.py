"""Deterministic service ownership, queue and cancellation. No real weights."""
import contextlib
import json
from pathlib import Path
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
import local_services as host
import model_checks
import model_routes
import server
from providers import ProviderError
from test_model_roles import profiles


class FakeChild:
    def __init__(self,name,events):
        self.code=None
        self.name=name
        self.events=events
        events.append('start '+name)
    def poll(self):
        return self.code
    def terminate(self):
        self.events.append('stop '+self.name)
        self.code=-1
    def wait(self,timeout=None):
        return self.code


@contextlib.contextmanager
def service(model):
    calls=[]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def respond(self,data):
            body=json.dumps(data).encode()
            self.send_response(200)
            self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        def do_GET(self):
            calls.append(('GET',self.path))
            if self.path=='/health':self.respond({'status':'ok'})
            else:self.respond({'data':[{'id':model}]})
        def do_POST(self):
            payload=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            calls.append(('POST',self.path))
            if self.path=='/completion' and 'prompt' in payload:
                self.respond({'content':'今天天氣真好。','stop_type':'eos','tokens_predicted':6,'tokens_evaluated':13})
            else:self.send_error(400)
    http=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=http.serve_forever,daemon=True)
    thread.start()
    try:yield f'http://127.0.0.1:{http.server_port}/v1',calls
    finally:http.shutdown();thread.join(timeout=3);http.server_close()


class Services(unittest.TestCase):
    def setUp(self):
        self.p=profiles()
        self.q=self.p['reference']
        self.s=self.p['translation']
        self.pool=host.Pool(ttl=20,timeout=3)
        self.addCleanup(self.pool.close)
        self.events=[]
        self.failures=[]

    def wait(self,condition):
        start=time.monotonic()
        while not condition():
            if time.monotonic()-start>4:self.fail('wait timeout: '+str(self.events))
            time.sleep(.01)

    def _mock(self):
        def launch(root,name):
            self.assertIsNone(self.pool.child)
            return FakeChild(name,self.events)
        def probe(p):
            if self.pool.child is not None and self.pool.child.poll() is None:
                return 'ready',[]
            return 'offline',[]
        return patch.multiple(host,launch=launch,probe=probe)

    def _thread(self,profile,name,cancel,stats):
        def worker():
            try:
                with self.pool.hold(Path.cwd(),profile,cancel,stats,release=True):
                    self.events.append(name)
            except Exception as e:self.failures.append(e)
        t=threading.Thread(target=worker)
        t.start()
        return t

    def test_concurrent_roles_release_only_after_first_holder_saved(self):
        with self._mock():
            stats={}
            with self.pool.hold(Path.cwd(),self.q,threading.Event(),{},release=True):
                t=self._thread(self.s,'translate',threading.Event(),stats)
                self.wait(lambda:len(self.pool.queue)==1)
                self.assertEqual(self.events,['start qwen4'])
                self.events.append('saved')
            t.join(4)
            self.assertFalse(t.is_alive())
            self.assertEqual(self.failures,[])
            self.assertEqual(self.events,['start qwen4','saved','stop qwen4','start sakura','translate','stop sakura'])
            self.assertTrue(all(stats.get(k) is not None for k in ('load_ms','queue_ms','release_ms','total_ms')))
            self.assertIsNone(stats['first_token_ms'])

    def test_repeated_model_queues_share_one_process_and_cancel_other_role(self):
        with self._mock():
            cancel=threading.Event()
            with self.pool.hold(Path.cwd(),self.s,threading.Event(),{}):
                first=self._thread(self.q,'unexpected',cancel,{})
                second=self._thread(self.s,'second',threading.Event(),{})
                self.wait(lambda:len(self.pool.queue)==2)
                cancel.set()
                first.join(2)
                self.assertFalse(first.is_alive())
                self.assertEqual(self.events,['start sakura'])
            second.join(3)
            self.assertEqual(self.events,['start sakura','second','stop sakura'])
            self.assertEqual(len(self.failures),1)
            self.assertIn('取消',str(self.failures[0]))

    def test_shutdown_releases_owned_service_even_in_an_active_lease(self):
        with self._mock():
            with self.pool.hold(Path.cwd(),self.s,threading.Event(),{}):
                self.pool.close()
                self.assertIsNone(self.pool.child)
            self.assertEqual(self.events,['start sakura','stop sakura'])
            with self.assertRaisesRegex(Exception,'取消'):
                with self.pool.hold(Path.cwd(),self.s,threading.Event(),{}):
                    self.fail('closed pool granted a lease')

    def test_cancel_while_loading_and_child_crash(self):
        for crash in [False,True]:
            self.events.clear()
            cancel=threading.Event()
            def launch(root,name):
                child=FakeChild(name,self.events)
                if crash:child.code=2
                else:cancel.set()
                return child
            with patch.object(host,'launch',side_effect=launch),patch.object(host,'probe',return_value=('offline',[])):
                with self.assertRaisesRegex(ProviderError,'結束' if crash else '取消'):
                    with self.pool.hold(Path.cwd(),self.s,cancel,{}):self.fail('sent while loading')
            self.assertIsNone(self.pool.child)
            self.assertFalse(self.pool.busy)
            self.assertEqual(self.events,['start sakura'] if crash else ['start sakura','stop sakura'])

    def test_service_list_does_not_load_and_reference_never_restarts_an_idle_host(self):
        with patch.object(host,'launch',side_effect=AssertionError()),patch.object(host,'probe',return_value=('offline',[])):
            for profile in (self.q,self.s):
                self.assertEqual(server.models(profile)['status'],'offline')
        with patch.object(host,'launch',side_effect=AssertionError()),patch.object(host,'probe',return_value=('idle',[])):
            with self.assertRaisesRegex(ProviderError,'原程式'):
                with self.pool.hold(None,self.q,threading.Event(),{}):self.fail()

    def test_low_memory_and_other_busy_service_do_not_spawn(self):
        with patch.object(host,'_available',return_value=64),patch.object(host,'_occupied',return_value=False):
            with self.assertRaisesRegex(ProviderError,'記憶體'):host.check_start('sakura')
        with patch.object(host,'_occupied',side_effect=[False,True]),patch.object(host,'_get',return_value={'status':'ok'}):
            with self.assertRaisesRegex(ProviderError,'不會停止'):host.check_start('qwen4')
        with patch.object(host,'_occupied',return_value=True):
            with self.assertRaisesRegex(ProviderError,'連接埠'):host.check_start('qwen4')

    def test_custom_port_verified_external_stays_alive_no_private_data(self):
        with service(self.s['model']) as (address,calls),patch.object(host,'launch',side_effect=AssertionError()):
            p=dict(self.s,base_url=address)
            self.assertEqual(server.models(p)['status'],'ready')
            self.assertTrue(all(verb=='GET' for verb,path in calls))
            stats={}
            model_checks.run(None,p,threading.Event(),stats,lambda _:None)
            self.assertEqual(stats['owner'],'external')
            self.assertIsNotNone(stats['first_byte_ms'])
            self.assertIn(('POST','/completion'),calls)
            self.assertNotIn('天氣',json.dumps(stats,ensure_ascii=False))
            self.assertEqual(server.models(p)['status'],'ready')
            self.assertEqual(len([c for c in calls if c[0]=='POST']),1)

    def test_wrong_service_gets_no_prompt(self):
        with service('unknown') as (address,calls),patch.object(host,'launch',side_effect=AssertionError()):
            for p in (self.s,self.q):
                with self.assertRaisesRegex(ProviderError,'不符'):
                    model_checks.run(None,dict(p,base_url=address),threading.Event(),{},lambda _:None)
            self.assertTrue(all(v=='GET' for v,path in calls))

    def test_reference_never_inherits_an_unverified_thinking_level(self):
        def probe(config,thinking,cancel):
            return {'reported':None,'reasoning_tokens':None,'reasoning_visible':bool(thinking)}
        with patch.object(host,'probe',return_value=('ready',[])),patch.object(model_checks,'_json_probe',side_effect=probe):
            result=model_checks.run(None,self.q,threading.Event(),{},lambda _:None)
            self.assertEqual(result['efforts'],[])
            self.assertIn('服務預設',result['message'])

    def test_streaming_probe_ignores_reasoning_and_requires_a_final_event(self):
        import io,probe_stream,model_reports
        def stream(packets):
            data=b''.join(b'data: '+json.dumps(p).encode()+b'\n\n' for p in packets)
            return probe_stream.read(io.BytesIO(data[1:]),data[:1],time.perf_counter(),'chat/completions',9999)
        thought={'choices':[dict(delta={'reasoning_content':'sentinel-private'})]}
        stop={'choices':[dict(delta={},finish_reason='stop')]}
        with model_reports.observe(self.q) as stats:
            r=stream([thought,stop])
            self.assertIsNone(stats['first_token_ms'])
            self.assertNotIn('sentinel',json.dumps(r))
            text={'choices':[dict(delta={'content':'42'})]}
            self.assertEqual(stream([thought,text,stop])['choices'][0]['message']['content'],'42')
            self.assertIsNotNone(stats['first_token_ms'])
            with self.assertRaises(ProviderError):
                stream([text])
        self.assertFalse(probe_stream.active())

    def test_idle_model_is_released_even_without_a_following_job(self):
        self.pool.ttl=.04
        with self._mock():
            with self.pool.hold(Path.cwd(),self.s,threading.Event(),{}):pass
            self.wait(lambda:len(self.events)==2)
            self.assertEqual(self.events,['start sakura','stop sakura'])
