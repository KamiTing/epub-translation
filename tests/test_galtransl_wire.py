import sys,pathlib,unittest,re
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'core'))
import galtransl_wire as wire
from providers import ProviderError

class Batches(unittest.TestCase):
 def test_saved_ollama_profile_runs_on_llama_with_same_format(self):
  from llama_draft import migrate_profile
  saved={'backend':'chat','base_url':'http://127.0.0.1:11434/v1',
         'model':'epub-galtransl-test:q6','output_mode':'galtransl'}
  config=migrate_profile(saved)
  self.assertEqual(saved['model'],'epub-galtransl-test:q6')
  def call(base,endpoint,body,*args,**kwargs):
   self.assertEqual((base,endpoint),('http://127.0.0.1:18081','completion'))
   self.assertIn('第一',body['prompt'])
   return {'content':'譯一\n譯二','stop_type':'eos','timings':{'prompt_n':2,'predicted_n':3}}
  text,usage=wire.translate(config,{},'指示',['第一','第二'],call,re.compile('unused'))
  self.assertEqual(text,'譯一\n譯二')
  self.assertEqual(usage['total_tokens'],5)
 def test_long_body_is_complete_and_bounded(self):
  lines=['日文句子'+str(i)+'。'*45 for i in range(100)]
  a={'machine_reviewed_context':[{'graph':'人'*20000}],'previous_source':'先'*4000}
  result=wire.batches('指示',a,lines)
  self.assertGreater(len(result),1)
  self.assertEqual([line for b in result for line in b['lines']],lines)
  self.assertTrue(all(len(b['prompt'].encode())<=wire.LIMIT for b in result))
 def test_required_human_guidance_not_silently_dropped(self):
  with self.assertRaises(ProviderError):wire.batches('指示',{'book_guidance':'人'*4000},['文'])
  with self.assertRaises(ProviderError):wire.batches('指示',{'human_checked_context':'人'*4000},['文'])
 def test_reference_tokens_removed_body_tokens_preserved(self):
  result=wire.batches('指示',{'previous_source':'前[[1234abcd:0]]文'},['字[[abcd1234:1]]'])
  self.assertNotIn('[[1234abcd:0]]',result[0]['prompt'])
  self.assertIn('[[abcd1234:1]]',result[0]['prompt'])
 def test_invalid_batch_never_returns_partial_result(self):
  calls=[]
  def call(*args,**kwargs):
   calls.append(args);return {'done_reason':'stop','response':'合併了' if len(calls)==1 else '', 'prompt_eval_count':1,'eval_count':1}
  with self.assertRaises(ProviderError):wire.translate({'model':'x','base_url':'http://localhost:11434/v1'},{},'指示',['第一','第二'],call,re.compile('unused'))
  self.assertEqual(len(calls),2)
 def test_mismatch_splits_only_failed_batch_and_counts_attempts(self):
  calls=[]
  def call(*args,**kwargs):
   body=args[2];calls.append(body)
   lines=body['prompt'].split('正文：\n')[1].split('<|im_end|>')[0].splitlines()
   text='合併' if len(lines)>1 else '譯'+lines[0]
   return {'done_reason':'stop','response':text,'prompt_eval_count':2,'eval_count':1}
  text,usage=wire.translate({'model':'x','base_url':'http://localhost:11434/v1'},{},'指示',['第一','第二'],call,re.compile('unused'))
  self.assertEqual(text,'譯第一\n譯第二')
  self.assertEqual(len(calls),3)
  self.assertEqual(usage['total_tokens'],9)

if __name__=='__main__':unittest.main()
