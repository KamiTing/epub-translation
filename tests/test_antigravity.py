import pathlib,sys,unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'core'))
from antigravity import permission,options,Antigravity,ACPError

class ACPTests(unittest.TestCase):
 def request(self):return {'toolCall':{'name':'epub_get_assignment','rawInput':{'request_id':'r'}},'options':[{'kind':'allow_once','optionId':'once'}]}
 def test_scoped_permission(self):self.assertEqual(permission(self.request(),'r')['optionId'],'once')
 def test_other_request_denied(self):self.assertEqual(permission(self.request(),'other')['outcome'],'cancelled')
 def test_title_does_not_authorize(self):
  p=self.request();p['toolCall']={'title':'epub_get_assignment','name':'execute','rawInput':{'request_id':'r'}}
  self.assertEqual(permission(p,'r')['outcome'],'cancelled')
 def test_nested_model_options(self):self.assertEqual(options([{'options':[{'value':'m','name':'Model'}]}]),[{'value':'m','name':'Model'}])
 def test_catalog_requires_real_model_list(self):
  c=object.__new__(Antigravity);c.new=lambda:{'sessionId':'s'}
  with self.assertRaises(ACPError):c.catalog()
 def test_catalog_from_session(self):
  c=object.__new__(Antigravity);c.new=lambda:{'configOptions':[{'category':'model','options':[{'value':'m','name':'Model'}]}]}
  self.assertEqual(c.catalog()['models'],[{'id':'m','name':'Model'}])
