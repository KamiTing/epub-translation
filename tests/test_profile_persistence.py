import pathlib,sys,tempfile,unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'core'))
from store import Store
from understanding_fixture import fixture
import project_state

class ProfilePersistenceTests(unittest.TestCase):
 def test_new_backend_and_effort_survive_reopen(self):
  with tempfile.TemporaryDirectory() as d:
   s=Store(d);book=s.import_book(fixture(),'ja','source')
   for backend in ('antigravity','external','codex'):
    profiles={'translation':{'backend':'chat','model':'epub-galtransl-test:q6','base_url':'http://127.0.0.1:11434/v1','reasoning_effort':'auto','output_mode':'galtransl','draft_policy':'reuse'},'understanding':{'backend':backend,'model':'gemini-4-neon' if backend=='antigravity' else 'test','reasoning_effort':'high','max_source_chars':80000,'input_presentation':'markdown','term_analysis':True,'local_only':False}}
    profiles['audit']={'backend':'codex','model':'audit-test','reasoning_effort':'high'}
    old=project_state.get(s,book,'setup')
    project_state.save(s,book,'setup',{'version':old['version'],'data':{'profiles':profiles}})
    s.db.close();s=Store(d)
    self.assertEqual(project_state.get(s,book,'setup')['data']['profiles'],profiles)
   s.db.close()
 def test_untrusted_fields_and_credentials_still_rejected(self):
  for field in ('api_key','access_token','unrecognized'):
   with self.subTest(field=field),self.assertRaises(ValueError):project_state.validate({'profiles':{'translation':{field:'secret'}}},'setup')
 def test_bad_effort_shape_rejected_but_future_provider_value_allowed(self):
  for value in (None,True,[],{},'', 'bad value','x'*101):
   with self.subTest(value=value),self.assertRaises(ValueError):project_state.validate({'profiles':{'understanding':{'reasoning_effort':value}}},'setup')
  project_state.validate({'profiles':{'understanding':{'reasoning_effort':'provider_future_level'}}},'setup')
