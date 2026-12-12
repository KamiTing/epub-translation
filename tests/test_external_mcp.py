import json,os,pathlib,subprocess,sys,tempfile,threading,unittest
ROOT=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'core'))
from external_mcp import wait_for_result,tickets
from unittest.mock import Mock,patch

class ExternalTests(unittest.TestCase):
 def test_cleanup_retries_only_transient_windows_sharing_errors(self):
  from external_mcp import remove_ticket
  error=OSError('sharing');error.winerror=32
  path=Mock();path.unlink.side_effect=[error,error,None]
  with patch('external_mcp.time.sleep') as sleep:remove_ticket(path)
  self.assertEqual(path.unlink.call_count,3);self.assertEqual(sleep.call_count,2)
  denied=OSError('denied');denied.winerror=5;path.unlink.side_effect=denied
  with self.assertRaises(OSError):remove_ticket(path)
 def test_ticket_removed_after_timeout(self):
  with tempfile.TemporaryDirectory() as d:
   with self.assertRaises(ValueError):wait_for_result(d,'http://127.0.0.1:1','test-secret','id','translate','translate',threading.Event(),lambda:False,timeout=0)
   self.assertEqual(tickets(d),[])
 def test_ticket_removed_on_cancel(self):
  with tempfile.TemporaryDirectory() as d:
   cancel=threading.Event();cancel.set()
   wait_for_result(d,'http://127.0.0.1:1','test-secret','id','translate','translate',cancel,lambda:False)
   self.assertEqual(list(pathlib.Path(d).iterdir()),[])
 def test_stdio_discovery_without_book_access(self):
  with tempfile.TemporaryDirectory() as d:
   calls=[{'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-06-18'}},{'jsonrpc':'2.0','id':2,'method':'tools/list'},{'jsonrpc':'2.0','id':3,'method':'tools/call','params':{'name':'epub_list_assignments','arguments':{}}},{'jsonrpc':'2.0','id':4,'method':'tools/call','params':{'name':'epub_get_assignment','arguments':{'request_id':'unauthorized'}}}]
   r=subprocess.run([sys.executable,str(ROOT/'core/mcp_bridge.py')],input='\n'.join(map(json.dumps,calls))+'\n',text=True,encoding='utf8',capture_output=True,env={**os.environ,'EPUB_EXTERNAL_QUEUE':d},timeout=10)
   self.assertEqual(r.returncode,0,r.stderr);out=[json.loads(line) for line in r.stdout.splitlines()]
   self.assertEqual(out[0]['result']['protocolVersion'],'2025-06-18')
   self.assertIn('epub_list_assignments',[t['name'] for t in out[1]['result']['tools']])
   self.assertTrue(out[3]['result']['isError']);self.assertNotIn('test-secret',r.stdout)
