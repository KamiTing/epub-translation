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

 def test_state_shape_and_endpoint_secrets_rejected(self):
  bad=[('workspace',{'navOpen':'false'}),('workspace',{'unexpected':1}),('workspace',{'position':123}),('setup',{'profiles':{'translation':{'base_url':'https://user:password@example.com/v1'}}}),('setup',{'profiles':{'translation':{'base_url':'https://example.com/v1?api_key=secret'}}}),('reader',{'prefs':{'size':999}})]
  for kind,data in bad:
   with self.subTest(kind=kind,data=data),self.assertRaises(ValueError):project_state.save(self.s,self.bid,kind,{'version':0,'data':data})
  self.assertEqual(project_state.get(self.s,self.bid,'setup')['version'],0)
