import unittest,pathlib,sys,json
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'core'))
import providers,sakura_wire,session_schema,book_pipeline

class SakuraTests(unittest.TestCase):
 def setUp(self):
  self.c={'backend':'chat','model':'epub-sakura-14b-test:q6','base_url':'http://127.0.0.1:11434/v1','output_mode':'sakura','local_only':True}
  self.a={'task':'translate','source_language':'ja','source_text':'ミナ[[1234abcd:0]]春人','segmentation':{'boundary_tokens':['[[1234abcd:0]]']},'terms':[{'source':'ミナ','target':'米娜','aliases':['妹'],'name_forms':[]}],'draft_signals_requested':True}
 def reply(self,text):return {'done':True,'done_reason':'stop','response':text,'prompt_eval_count':3,'eval_count':2}
 def test_official_prompt_and_format(self):
  with patch('providers.api_call',return_value=self.reply('米娜\n春人')) as call:
   result=json.loads(providers.translate_api(self.c,self.a))
  self.assertEqual(result,{'text':'米娜[[1234abcd:0]]春人'})
  prompt=call.call_args.args[2]['prompt']
  self.assertIn('ミナ->米娜',prompt);self.assertNotIn('妹->',prompt)
  self.assertNotIn('<|im_start|>system',prompt);self.assertNotIn('[[1234abcd:',prompt)
 def test_profile_persists(self):
  session_schema.validate('setup',{'profiles':{'translation':book_pipeline.safe_config(self.c)}})
 def test_endpoint_and_task_guards(self):
  for c,a in [(dict(self.c,base_url='https://example.com/v1'),self.a),(dict(self.c,backend='responses'),self.a),(self.c,dict(self.a,source_language='zh')),(self.c,dict(self.a,task='proofread'))]:
   with patch('providers.api_call') as call:
    with self.assertRaises(ValueError):providers.translate_api(c,a)
    call.assert_not_called()
 def test_inline_tokens_hidden_and_restored(self):
  a=dict(self.a,source_text='ミナ[[1234abcd:2]]春人[[1234abcd:3]]',segmentation={})
  with patch('providers.api_call',side_effect=[self.reply('米娜'),self.reply('春人')]) as call:
   result=json.loads(providers.translate_api(self.c,a))
  self.assertEqual(result['text'],'米娜[[1234abcd:2]]春人[[1234abcd:3]]');self.assertEqual(call.call_count,2)
 def test_long_inline_ruby_region_restores_original_structure(self):
  source='「'+('あいうえお'*900)+'[[1234abcd:2]]なまえ[[1234abcd:3]]'+('かきくけこ'*900)+'」'
  a=dict(self.a,source_text=source,segmentation={},terms=[])
  prompts=[]
  def echo(*args,**kwargs):
   prompt=args[2]['prompt'];prompts.append(prompt)
   text=prompt.split('将下面的日文文本翻译成中文：',1)[1].split('<|im_end|>',1)[0]
   return self.reply(text)
  with patch('providers.api_call',side_effect=echo):result=json.loads(providers.translate_api(self.c,a))
  self.assertEqual(result['text'],source)
  self.assertGreater(len(prompts),3)
  self.assertTrue(all('[[1234abcd:' not in p for p in prompts))
  self.assertTrue(all(len(p.encode('utf8'))<=sakura_wire.LIMIT for p in prompts))
 def test_bad_output_never_saved(self):
  for r in [dict(self.reply('甲'),done_reason='length'),self.reply(''),self.reply('<think>思考'),self.reply('甲[[1234abcd:8]]')]:
   with patch('providers.api_call',return_value=r):
    with self.assertRaises(ValueError):providers.translate_api(self.c,dict(self.a,source_text='甲'))
 def test_bounded_split_usage(self):
  usage=[]
  with patch('providers.api_call',side_effect=[self.reply('合併'),self.reply('米娜'),self.reply('春人')]) as call:
   providers.translate_api(dict(self.c,_usage_callback=usage.append),self.a)
  self.assertEqual(call.call_count,3);self.assertEqual(usage[0]['total_tokens'],15)
 def test_oversize_mandatory_guidance_not_sent(self):
  with patch('providers.api_call') as call:
   with self.assertRaises(ValueError):providers.translate_api(self.c,dict(self.a,book_guidance='必要要求'*5001))
   call.assert_not_called()
 def test_approved_target_not_normalized(self):
  a=dict(self.a,source_text='ミナ',terms=[{'source':'ミナ','target':'干凈','name_forms':[]}])
  with patch('providers.api_call',return_value=self.reply('干凈说话')):
   self.assertEqual(json.loads(providers.translate_api(self.c,a))['text'],'干凈說話')
 def test_visible_raw_adapted_and_converted_outputs_are_distinct(self):
  records=[];config=dict(self.c,api_key='never-log-this',_artifact_callback=lambda k,v:records.append((k,v)))
  a=dict(self.a,source_text='ミナ',terms=[],previous_source='未送入的前文')
  with patch('providers.api_call',return_value=self.reply('  她说话  ')):
   result=json.loads(providers.translate_api(config,a))
  data={k:v for k,v in records}
  self.assertEqual(data['raw_output']['text'],'  她说话  ')
  self.assertEqual(data['adapted_output']['text'],'她说话')
  self.assertEqual(data['converted_output']['text'],result['text'])
  self.assertIn('previous_source',data['provider_input']['unsupported_fields'])
  self.assertNotIn('never-log-this',str(records))
  self.assertEqual(data['source_plan']['mapping'][0]['text'],'ミナ')

 def test_long_single_line_keeps_only_proven_alignment_for_current_draft(self):
  import sqlite3
  from types import SimpleNamespace
  from provider_projection import save
  from review_alignment import saved_manifest
  store=SimpleNamespace(db=sqlite3.connect(':memory:'))
  source='  '+('春人が言った。'*950)+'  '
  assignment=dict(self.a,unit_id='u',source_text=source,segmentation={},terms=[])
  unit={'id':'u','mapping':{},'source_text':source}
  try:
   config=dict(self.c,_artifact_callback=lambda k,v:save(store,'req',k,v))
   def echo(base,route,body,*args,**kwargs):
    lines=body['prompt'].split('将下面的日文文本翻译成中文：')[-1].split('<|im_end|>')[0]
    return self.reply(lines.replace('春人が言った。','春人说。'))
   with patch('providers.api_call',side_effect=echo):
    text=json.loads(providers.translate_api(config,assignment))['text']
   revision={'request':'req','text':text}
   alignment=saved_manifest(store,unit,revision)
   self.assertGreater(len(alignment['spans']),3)
   for field,value in [('source_cp',source),('draft_cp',text),('editable_cp',text)]:
    spans=[s[field] for s in alignment['spans']]
    self.assertEqual(''.join(value[a:b] for a,b in spans),value)
   self.assertIsNone(saved_manifest(store,unit,dict(revision,text=text+'。')))
  finally:store.db.close()

 def test_llama_server_completion_and_usage(self):
  c=dict(self.c,base_url='http://127.0.0.1:8080/v1',model='sakura-14b-v2-nvfp4-fp8attn-q8embd.gguf')
  usage=[]
  reply={'content':'米娜\n春人','stop':True,'stopped_eos':True,'stopped_limit':False,'tokens_evaluated':12,'tokens_predicted':6}
  with patch('providers.api_call',return_value=reply) as call:
   result=json.loads(providers.translate_api(dict(c,_usage_callback=usage.append),self.a))
  self.assertEqual(result,{'text':'米娜[[1234abcd:0]]春人'})
  self.assertEqual(call.call_args.args[0],'http://127.0.0.1:8080')
  self.assertEqual(call.call_args.args[1],'completion')
  self.assertIn('n_predict',call.call_args.args[2])
  self.assertEqual(usage[0]['prompt_tokens'],12);self.assertEqual(usage[0]['completion_tokens'],6);self.assertEqual(usage[0]['total_tokens'],18)

 def test_llama_server_truncation_splits_safely(self):
  c=dict(self.c,base_url='http://127.0.0.1:8080/v1',model='sakura-14b-v2-nvfp4-fp8attn-q8embd.gguf')
  replies=[
   {'content':'截斷','stop':True,'stopped_limit':True,'tokens_evaluated':10,'tokens_predicted':5},
   {'content':'米娜','stop':True,'stopped_eos':True,'stopped_limit':False,'tokens_evaluated':6,'tokens_predicted':3},
   {'content':'春人','stop':True,'stopped_eos':True,'stopped_limit':False,'tokens_evaluated':6,'tokens_predicted':3},
  ]
  with patch('providers.api_call',side_effect=replies) as call:
   result=json.loads(providers.translate_api(c,self.a))
  self.assertEqual(result,{'text':'米娜[[1234abcd:0]]春人'});self.assertEqual(call.call_count,3)

if __name__=='__main__':unittest.main()
