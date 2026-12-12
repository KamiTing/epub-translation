import pathlib,sys,tempfile,unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parent.parent/'core'))
from store import Store,Conflict
import project_state
from understanding_fixture import fixture

class SessionTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.s=Store(self.tmp.name);self.bid=self.s.import_book(fixture(),'ja')
 def tearDown(self):self.s.db.close();self.tmp.cleanup()
 def test_restore_and_conflict(self):
  data={'chapter':1,'unit':'test','navOpen':False,'position':{'id':'test','start':123,'end':123,'top':0}}
  saved=project_state.save(self.s,self.bid,'workspace',{'version':0,'data':data})
  self.assertEqual(saved['version'],1)
  self.s.db.close();self.s=Store(self.tmp.name)
  self.assertEqual(project_state.get(self.s,self.bid,'workspace')['data'],data)
  with self.assertRaises(Conflict):project_state.save(self.s,self.bid,'workspace',{'version':0,'data':{}})
 def test_credentials_and_unknown_book_rejected(self):
  with self.assertRaises(ValueError):project_state.save(self.s,self.bid,'setup',{'version':0,'data':{'profiles':[{'api_key':'secret'}]}})
  with self.assertRaises(ValueError):project_state.get(self.s,'missing','workspace')
  with self.assertRaises(ValueError):project_state.get(self.s,self.bid,'other')
 def test_sessions_are_independent(self):
  project_state.save(self.s,self.bid,'workspace',{'version':0,'data':{'chapter':2}})
  self.assertEqual(project_state.get(self.s,self.bid,'reader')['version'],0)
  self.assertEqual(project_state.get(self.s,self.bid,'setup')['data'],{})
 def test_context_budget_settings_roundtrip_and_clear_to_defaults(self):
  import server
  from unittest.mock import patch
  profile={'backend':'codex','model':'test','input_budget_tokens':9000,'output_reserve_tokens':2000,'context_window_tokens':10000,'max_total_input_tokens':24000}
  saved=project_state.save(self.s,self.bid,'setup',{'version':0,'data':{'profiles':{'understanding':profile}}})
  restored=project_state.get(self.s,self.bid,'setup')['data']['profiles']['understanding']
  with patch.object(server,'api_call',side_effect=AssertionError('budget preview must not call a model')):
   preview=server.context_budget(restored)
  self.assertEqual(preview['effective_input_budget_tokens'],8000)
  self.assertEqual(preview['max_total_input_tokens'],24000)
  cleared={k:v for k,v in restored.items() if k not in ('input_budget_tokens','output_reserve_tokens','context_window_tokens','max_total_input_tokens')}
  project_state.save(self.s,self.bid,'setup',{'version':saved['version'],'data':{'profiles':{'understanding':cleared}}})
  default=server.context_budget(project_state.get(self.s,self.bid,'setup')['data']['profiles']['understanding'])
  self.assertIsNone(default['model_context_tokens'])
  self.assertEqual(default['output_reserve_tokens'],4096)

 def test_state_shape_and_endpoint_secrets_rejected(self):
  bad=[('workspace',{'navOpen':'false'}),('workspace',{'unexpected':1}),('workspace',{'position':123}),('setup',{'profiles':{'translation':{'base_url':'https://user:password@example.com/v1'}}}),('setup',{'profiles':{'translation':{'base_url':'https://example.com/v1?api_key=secret'}}}),('reader',{'prefs':{'size':999}})]
  for kind,data in bad:
   with self.subTest(kind=kind,data=data),self.assertRaises(ValueError):project_state.save(self.s,self.bid,kind,{'version':0,'data':data})
  self.assertEqual(project_state.get(self.s,self.bid,'setup')['version'],0)
