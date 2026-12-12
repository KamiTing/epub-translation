import pathlib,sys,threading,unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'core'))
from reasoning import choose
from providers import Codex
from book_pipeline import safe_config

class ReasoningTests(unittest.TestCase):
 def models(self):return [{'id':'sample','efforts':[{'reasoningEffort':'low'},{'reasoningEffort':'high'}],'default_effort':'low'}]
 def test_default_comes_from_model(self):self.assertEqual(choose(self.models(),'sample'),'low')
 def test_explicit_supported_choice(self):self.assertEqual(choose(self.models(),'sample','high'),'high')
 def test_unsupported_choice_is_rejected(self):
  with self.assertRaises(ValueError):choose(self.models(),'sample','medium')
 def test_unknown_model_is_not_guessed(self):
  with self.assertRaises(ValueError):choose(self.models(),'other','high')
 def test_choice_is_saved_in_pipeline_profile(self):self.assertEqual(safe_config({'reasoning_effort':'high','api_key':'secret'}),{'reasoning_effort':'high'})
 def test_choice_reaches_thread_and_turn(self):
  c=object.__new__(Codex);c.root=pathlib.Path('.');c.reasoning_effort='high';c.catalog=lambda:{'models':self.models()};calls=[]
  def call(method,p):
   calls.append((method,p))
   if method=='thread/start':return {'thread':{'id':'thread'}}
   if method=='mcpServerStatus/list':return {'data':[{'name':'epub','tools':{'epub_submit_candidates':{}}}]}
   if method=='turn/start':raise StopIteration()
  c.call=call
  with self.assertRaises(StopIteration):c.translate('sample','request',threading.Event(),lambda _:None)
  self.assertEqual(calls[0][1]['config']['model_reasoning_effort'],'high')
  self.assertEqual(calls[-1][1]['effort'],'high')
