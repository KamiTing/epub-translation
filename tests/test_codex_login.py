import os,pathlib,sys,tempfile,unittest
from unittest.mock import patch,Mock
ROOT=pathlib.Path(__file__).resolve().parent.parent;sys.path.insert(0,str(ROOT/'core'))
import codex_location as locator
from providers import Codex

class LocationTests(unittest.TestCase):
 def test_explicit_native_path_with_spaces(self):
  with tempfile.TemporaryDirectory(prefix='codex path ') as d:
   p=pathlib.Path(d)/'codex.exe';p.touch()
   with patch.dict(os.environ,{'EPUB_CODEX_PATH':str(p)}):self.assertEqual(locator.resolve_codex(),str(p))
 def test_invalid_explicit_path_is_not_silently_replaced(self):
  with patch.dict(os.environ,{'EPUB_CODEX_PATH':r'C:\missing\codex.exe'}):
   with self.assertRaises(ValueError):locator.resolve_codex()
 @unittest.skipUnless(os.name=='nt','Windows desktop discovery')
 def test_registered_store_install_without_path(self):
  with tempfile.TemporaryDirectory() as d:
   root=pathlib.Path(d);p=root/'app/resources/codex.exe';p.parent.mkdir(parents=True);p.touch()
   with patch.dict(os.environ,{'EPUB_CODEX_PATH':'','PATH':'','LOCALAPPDATA':''}),patch.object(locator,'registered_windows_roots',return_value=(root,)):
    self.assertEqual(locator.resolve_codex(),str(p))
 @unittest.skipUnless(os.name=='nt','Windows desktop discovery')
 def test_no_current_directory_executable_search(self):
  with tempfile.TemporaryDirectory() as d:
   p=pathlib.Path(d)/'codex.exe';p.touch()
   with patch.dict(os.environ,{'EPUB_CODEX_PATH':'','PATH':d,'LOCALAPPDATA':''}),patch.object(pathlib.Path,'cwd',return_value=pathlib.Path(d)),patch.object(locator,'registered_windows_roots',return_value=()):
    with self.assertRaises(ValueError):locator.resolve_codex()
 def test_app_server_pins_openai_without_changing_user_config(self):
  with tempfile.TemporaryDirectory() as d:
   proc=Mock();proc.poll.return_value=None
   with patch('providers.resolve_codex',return_value='codex.exe'),patch('providers.subprocess.Popen',return_value=proc) as launch,patch('providers.threading.Thread'),patch.object(Codex,'call',return_value={}):
    c=Codex(d)
    args=launch.call_args.args[0]
    self.assertIn('model_provider="openai"',args)
    self.assertIn('model_reasoning_effort="medium"',args)
    self.assertEqual(args[1],'app-server')
    c.close()
 def test_turn_error_preserves_reason_and_redacts_credentials(self):
  from providers import codex_error_text
  self.assertEqual(codex_error_text({'message':'{"error":{"message":"Unsupported reasoning.effort"}}'}),'Unsupported reasoning.effort')
  self.assertNotIn('secret',codex_error_text({'message':'Bearer secret sk-secret'}))
  self.assertEqual(codex_error_text(None),'failed')
 def test_logged_out_catalog_does_not_request_models(self):
  client=object.__new__(Codex);client.call=Mock(return_value={'account':None})
  self.assertEqual(client.catalog(),{'logged_in':False,'models':[]});client.call.assert_called_once_with('account/read',{'refreshToken':False})

if __name__=='__main__':unittest.main()
