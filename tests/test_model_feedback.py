import io,json,os,pathlib,sys,unittest,urllib.error
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'core'))
from mcp_errors import tool_failure
from usage import normalize
class ModelFeedbackTests(unittest.TestCase):
 def error(self,code,body):return urllib.error.HTTPError('http://localhost/mcp/call',code,'Rejected',{},io.BytesIO(body))
 def message(self,e):return json.loads(tool_failure(e)['content'][0]['text'])
 def test_validation_reason_reaches_model(self):
  r=self.message(self.error(400,json.dumps({'error':'初譯線索缺少本區塊原文依據'}).encode()));self.assertEqual(r['message'],'初譯線索缺少本區塊原文依據');self.assertEqual(r['http_status'],400)
 def test_secret_and_path_redaction(self):
  with patch.dict(os.environ,{'EPUB_SCOPE_TOKEN':'abc-secret-xyz'}):r=self.message(self.error(409,json.dumps({'error':'abc-secret-xyz Bearer xyz token=leak C:\\private\\book.epub'}).encode()))
  for word in ('abc-secret-xyz','Bearer xyz','token=leak','private'):self.assertNotIn(word,r['message'])
 def test_untrusted_html_and_oversize_are_not_echoed(self):
  for raw in (b'<html>private stack trace</html>',b'x'*9000):self.assertEqual(self.message(self.error(400,raw))['message'],'核心拒絕請求。')
 def test_server_failure_does_not_echo_body(self):self.assertNotIn('secret',self.message(self.error(500,b'{"error":"secret"}'))['message'])
 def test_stdio_bridge_returns_reason_then_accepts_success(self):
  import http.server,threading,subprocess
  class Handler(http.server.BaseHTTPRequestHandler):
   calls=0
   def log_message(self,*a):pass
   def do_POST(self):
    self.rfile.read(int(self.headers['Content-Length']));type(self).calls+=1
    self.send_response(400 if self.calls==1 else 200);self.end_headers();self.wfile.write(json.dumps({'error':'初譯線索缺少本區塊原文依據'} if self.calls==1 else {'saved':True}).encode())
  server=http.server.HTTPServer(('127.0.0.1',0),Handler);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
  try:
   messages=[{'jsonrpc':'2.0','id':i,'method':'tools/call','params':{'name':'epub_submit_candidates','arguments':{'request_id':'test','text':'test'}}} for i in (1,2)]
   p=subprocess.run([sys.executable,str(pathlib.Path(__file__).resolve().parents[1]/'core/mcp_bridge.py')],input=''.join(json.dumps(m)+'\n' for m in messages),capture_output=True,text=True,encoding='utf8',env={**os.environ,'EPUB_CORE_URL':f'http://127.0.0.1:{server.server_port}','EPUB_SCOPE_TOKEN':'test-only'},timeout=10)
   self.assertEqual(p.returncode,0,p.stderr);rows=[json.loads(x) for x in p.stdout.splitlines()];self.assertTrue(rows[0]['result']['isError']);self.assertIn('初譯線索缺少本區塊原文依據',rows[0]['result']['content'][0]['text']);self.assertFalse(rows[1]['result'].get('isError',False));self.assertEqual(Handler.calls,2)
  finally:server.shutdown();server.server_close();thread.join()
 def test_details_all_provider_shapes(self):
  values=[{'total':{'inputTokens':100,'outputTokens':30,'cachedInputTokens':80,'reasoningOutputTokens':20}}, {'input_tokens':100,'output_tokens':30,'input_tokens_details':{'cached_tokens':80},'output_tokens_details':{'reasoning_tokens':20}},{'prompt_tokens':100,'completion_tokens':30,'prompt_tokens_details':{'cached_tokens':80},'completion_tokens_details':{'reasoning_tokens':20}}]
  for v in values:r=normalize(v);self.assertEqual((r['cached_input_tokens'],r['reasoning_output_tokens']),(80,20));self.assertEqual(r['input_tokens'],100)
 def test_missing_and_invalid_details_are_unknown(self):
  for v in (None,{}, {'input_tokens':100,'output_tokens':30,'cachedInputTokens':101,'reasoningOutputTokens':True}):r=normalize(v);self.assertIsNone(r['cached_input_tokens']);self.assertIsNone(r['reasoning_output_tokens'])
if __name__=='__main__':unittest.main()
