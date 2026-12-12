"""Kill only a disposable test worker. Exercise an actual loopback HTTP read."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
import server
from store import Store


CHILD=r"""
import sys,os
sys.path[:0]=['tests','core']
from test_reliable_dispatch import Recovery
import http_dispatch,server
path,port,which=sys.argv[1:]
test=Recovery()
test.seed(path)
cfg=test.job(base_url='http://127.0.0.1:'+port+'/v1')
begin=http_dispatch.Journal.begin_http
receive=http_dispatch.Journal.receive
submit=server.submit
def before_send(*a):
    if which=='before_send':os._exit(47)
    return begin(*a)
def on_receive(*a):
    if which=='before_write':os._exit(47)
    result=receive(*a)
    if which=='after_write':os._exit(47)
    return result
def on_submit(*a,**kw):
    result=submit(*a,**kw)
    if which=='after_receipt':os._exit(47)
    return result
http_dispatch.Journal.begin_http=before_send
http_dispatch.Journal.receive=on_receive
server.submit=on_submit
server.worker(test.jid,[test.u['id']],cfg,[])
raise RuntimeError('did not reach expected boundary')
"""


class ExitTests(unittest.TestCase):
    def test_abrupt_process_exit(self):
        posts=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                posts.append(self.path)
                data=json.dumps(dict(choices=[dict(finish_reason='stop',message=dict(content='重啟測試。'))],
                                      usage=dict(prompt_tokens=21,completion_tokens=6))).encode()
                self.send_response(200)
                self.send_header('Content-Type','application/json')
                self.send_header('Content-Length',str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        with HTTPServer(('127.0.0.1',0),Handler) as service:
            task=threading.Thread(target=service.serve_forever,daemon=True)
            task.start()
            try:
                for place in ['before_send','before_write','after_write','after_receipt']:
                    with self.subTest(at=place),tempfile.TemporaryDirectory() as path:
                        posts.clear()
                        result=subprocess.run([sys.executable,'-X','utf8','-B','-c',CHILD,path,
                                      str(service.server_port),place],timeout=35,
                                      cwd=Path(__file__).resolve().parents[1],
                                      env=dict(os.environ,EPUB_DATA_DIR=str(Path(path)/'fixture')),
                                      creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),
                                      capture_output=True,encoding='utf8')
                        self.assertEqual(result.returncode,47,result.stderr)
                        store=Store(path)
                        try:
                            with patch.object(server,'store',store):
                                row=store.db.execute('SELECT id,book,state FROM jobs').fetchone()
                                pending=server.dispatches(row['book'])['pending']
                                if place=='after_receipt':
                                    self.assertEqual(row['state'],'completed')
                                if place in ('before_send','after_receipt'):
                                    self.assertEqual(pending,[])
                                elif place=='before_write':
                                    self.assertEqual(pending[0]['state'],'started')
                                    self.assertEqual(server.recover_dispatches(row['id'])['results'][0]['state'],'unknown')
                                else:
                                    self.assertEqual(pending[0]['state'],'stored')
                                    self.assertEqual(server.recover_dispatches(row['id'])['results'][0]['state'],'recovered')
                                server.recover_dispatches(row['id'])
                                done=int(place in ('after_write','after_receipt'))
                                self.assertEqual(store.db.execute('SELECT done FROM jobs').fetchone()[0],done)
                                self.assertEqual(store.db.execute('SELECT count(*) FROM revisions').fetchone()[0],done)
                                self.assertEqual(store.db.execute('SELECT count(*) FROM requests WHERE receipt IS NOT NULL').fetchone()[0],done)
                                self.assertEqual(posts,[] if place=='before_send' else ['/v1/chat/completions'])
                                self.assertEqual(store.db.execute('SELECT count(*) FROM model_usage').fetchone()[0],len(posts))
                        finally:
                            store.db.close()
            finally:
                service.shutdown()
                task.join()
