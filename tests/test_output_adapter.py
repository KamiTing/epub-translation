import unittest,sys,pathlib,json
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'core'))
import providers,output_adapter,session_schema,book_pipeline,draft_signals

class OutputTests(unittest.TestCase):
 def setUp(self):
  self.config={'backend':'chat','model':'test','base_url':'http://localhost:1234/v1','output_mode':'structured'}
  self.assignment={'task':'translate','source_language':'ja','source_text':'第一行[[1234abcd:0]]第二行','segmentation':{'boundary_tokens':['[[1234abcd:0]]']},'draft_signals_requested':True,'output_contract':draft_signals.CONTRACT}
 def response(self,text,finish='stop'):return {'choices':[{'message':{'content':text},'finish_reason':finish}],'usage':{'total_tokens':10}}
 def test_structured_request(self):
  with patch('providers.api_call',return_value=self.response('{"text":"譯文","names":[],"doubts":[]}')) as call:
   providers.translate_api(self.config,self.assignment)
  self.assertEqual(call.call_args.args[2]['response_format']['type'],'json_schema')
 def test_basalt_initial_profile_applies_request_settings_only_to_its_endpoint(self):
  import basalt_draft
  config=dict(self.config,base_url=basalt_draft.BASE,model=basalt_draft.MODEL,local_only=True,
              output_reserve_tokens=2048,context_window_tokens=32768)
  session_schema.validate('setup',{'profiles':{'translation':config}})
  with patch('providers.api_call',return_value=self.response('{"text":"譯文","names":[],"doubts":[]}')) as call:
   providers.translate_api(config,self.assignment)
   body=call.call_args.args[2]
   self.assertEqual(body['max_tokens'],2048)
   self.assertFalse(body['enable_thinking'])
   self.assertEqual(body['response_format']['type'],'json_schema')
   providers.translate_api(dict(config,base_url='http://localhost:1234/v1'),self.assignment)
   self.assertNotIn('enable_thinking',call.call_args.args[2])
 def test_basalt_discards_only_unverifiable_optional_evidence(self):
  unit={'source_text':'春人が来た。','mapping':{}}
  response=json.dumps({'text':'春人來了。','doubts':[],'names':[
   {'source':'春人','target':'春人','evidence':'春人が来た。'},
   {'source':'春人','target':'某人','evidence':'春人は旅をした。'}]})
  with self.assertRaises(ValueError):draft_signals.parse(response,unit)
  translated,signals=draft_signals.parse(response,unit,discard_ungrounded=True)
  self.assertEqual(translated,'春人來了。')
  self.assertEqual([name['target'] for name in signals['names']],['春人'])
  self.assertEqual(signals['discarded_ungrounded'],1)
 def test_legacy_unchanged(self):
  with patch('providers.api_call',return_value=self.response('{"text":"譯文"}')) as call:
   providers.translate_api(dict(self.config,output_mode='legacy'),self.assignment)
  self.assertNotIn('response_format',call.call_args.args[2])
 def test_invalid_json_never_plain_fallback(self):
  with patch('providers.api_call',return_value=self.response('這是譯文')):
   with self.assertRaisesRegex(providers.ProviderError,'JSON 語法'):providers.translate_api(self.config,self.assignment)
 def test_plain_boundary_and_unreported_signals(self):
  with patch('providers.api_call',return_value=self.response('第一譯行\n第二譯行')):
   result=providers.translate_api(dict(self.config,output_mode='plain'),self.assignment)
  value=json.loads(result);self.assertEqual(value,{'text':'第一譯行[[1234abcd:0]]第二譯行'})
 def test_plain_bad_lines_and_markers(self):
  for response in ('合併行','第一譯行[[1234abcd:1]]\n第二譯行'):
   with patch('providers.api_call',return_value=self.response(response)):
    with self.assertRaises(providers.ProviderError):providers.translate_api(dict(self.config,output_mode='plain'),self.assignment)
 def test_plain_rejects_other_tasks_without_call(self):
  for task in ('review_chapters','extract_catalog','understand_chapters','proofread','rewrite_selection'):
   with patch('providers.api_call') as call:
    with self.assertRaises(providers.ProviderError):providers.translate_api(dict(self.config,output_mode='plain'),dict(self.assignment,task=task))
    call.assert_not_called()
 def test_truncation_and_empty(self):
  for reply in (self.response('{"text":"截斷"}','length'),self.response(''),{'choices':[]}):
   with patch('providers.api_call',return_value=reply):
    with self.assertRaises(providers.ProviderError):providers.translate_api(self.config,self.assignment)
 def test_responses_schema(self):
  config=dict(self.config,backend='responses')
  with patch('providers.api_call',return_value={'output':[{'content':[{'type':'output_text','text':'{"text":"譯文"}'}]}]}) as call:
   providers.translate_api(config,self.assignment)
  self.assertEqual(call.call_args.args[2]['text']['format']['type'],'json_schema')
 def test_native_ollama_thinking_and_schema(self):
  config=dict(self.config,base_url='http://127.0.0.1:11434/v1')
  with patch('providers.api_call',return_value={'done':True,'done_reason':'stop','message':{'content':'{"text":"譯文"}'},'prompt_eval_count':10,'eval_count':5}) as call:
   providers.translate_api(config,self.assignment)
  body=call.call_args.args[2];self.assertFalse(body['think']);self.assertEqual(body['format']['type'],'object');self.assertEqual(call.call_args.args[1],'chat')
 def test_profile_roundtrip(self):
  c=book_pipeline.safe_config(self.config);self.assertEqual(c['output_mode'],'structured')
  session_schema.validate('setup',{'profiles':{'translation':c}})
  with self.assertRaises(ValueError):session_schema.validate('setup',{'profiles':{'translation':dict(c,output_mode='unknown')}})
 def test_review_json_object_and_reject_plain(self):
  p=output_adapter.constrain({},self.config,{'task':'review_chapters'});self.assertEqual(p['response_format'],{'type':'json_object'})
  with self.assertRaises(ValueError):output_adapter.constrain({},dict(self.config,output_mode='plain'),{'task':'review_chapters'})
 def test_gal_remote_rejected(self):
  with patch('providers.api_call') as call:
   with self.assertRaises(providers.ProviderError):providers.translate_api(dict(self.config,output_mode='galtransl',base_url='https://example.org/v1'),self.assignment)
   call.assert_not_called()
 def test_gal_inline_and_approved_spelling(self):
  a=dict(self.assignment,source_text='[[1234abcd:2]]名前[[1234abcd:3]]',segmentation={},terms=[{'source':'名前','target':'干凈','name_forms':[]}])
  r={'done_reason':'stop','response':'干凈说话。','prompt_eval_count':10,'eval_count':10}
  with patch('providers.api_call',return_value=r):
   value=json.loads(providers.translate_api(dict(self.config,output_mode='galtransl',base_url='http://127.0.0.1:11434/v1'),a))
  self.assertEqual(value['text'],'[[1234abcd:2]]干凈說話。[[1234abcd:3]]')
 def test_native_oversize_never_sent(self):
  with patch('providers.api_call') as call:
   with self.assertRaises(providers.ProviderError):providers.translate_api(dict(self.config,base_url='http://localhost:11434/v1'),dict(self.assignment,source_text='漢'*7000))
   call.assert_not_called()
 def test_gal_inline_fragments_never_expose_tokens(self):
  source='甲[[1234abcd:2]]乙[[1234abcd:3]]丙'
  replies=[{'done_reason':'stop','response':text,'prompt_eval_count':2,'eval_count':1} for text in ('甲譯','乙譯','丙譯')]
  a=dict(self.assignment,source_text=source,segmentation={})
  with patch('providers.api_call',side_effect=replies) as call:
   result=json.loads(providers.translate_api(dict(self.config,output_mode='galtransl',base_url='http://127.0.0.1:11434/v1'),a))
  self.assertEqual(result['text'],'甲譯[[1234abcd:2]]乙譯[[1234abcd:3]]丙譯')
  self.assertEqual(call.call_count,3)
  self.assertTrue(all('[[1234abcd:' not in c.args[2]['prompt'] for c in call.call_args_list))

if __name__=='__main__':unittest.main()
