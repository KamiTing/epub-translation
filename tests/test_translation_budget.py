import pathlib,sys,unittest,json
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'core'))
import providers,context_plan,output_adapter
from input_integrity import InputBlocked

class TranslationBudgetTests(unittest.TestCase):
 def setUp(self):
  self.assignment={'task':'translate','source_language':'ja','source_text':'あいうえお','terms':[]}
  self.config={'backend':'chat','base_url':'http://localhost:11434/v1','model':'local'}
 def test_every_initial_api_adapter_blocks_before_dispatch(self):
  for mode in ('legacy','structured','plain','sakura','galtransl'):
   with self.subTest(mode=mode),patch('providers.api_call') as call:
    events=[]
    with self.assertRaises(InputBlocked):
     providers.translate_api(dict(self.config,output_mode=mode,input_budget_tokens=10,_dispatch_callback=lambda *a:events.append(a)),self.assignment)
    call.assert_not_called();self.assertEqual(events,[])
 def test_budget_preview_matches_runtime_local_defaults_and_explicit_values(self):
  import server
  for mode,adapter in [('sakura','sakura'),('galtransl','galtransl'),('structured','ollama_structured')]:
   for overrides in ({},{'context_window_tokens':4096},{'input_budget_tokens':1500,'output_reserve_tokens':800,'max_total_input_tokens':5000}):
    cfg=dict(self.config,output_mode=mode,**overrides)
    # GalTransl's output reserve already occupies a 4096 context; rejecting
    # that impossible configuration is intentional in preview and runtime.
    if mode=='galtransl' and overrides=={'context_window_tokens':4096}:
     with self.assertRaises(InputBlocked):context_plan.initial_budget_config(cfg)
     with self.assertRaises(InputBlocked):server.context_budget(dict(overrides,local_adapter=adapter))
     continue
    expected=context_plan.budgets(context_plan.initial_budget_config(cfg))
    with patch('providers.api_call') as call:preview=server.context_budget(dict(overrides,local_adapter=adapter))
    call.assert_not_called()
    for key in ('effective_input_budget_tokens','max_total_input_tokens','output_reserve_tokens','model_context_tokens'):
     self.assertEqual(preview[key],expected[key])
    saved=context_plan.build(dict(self.assignment,unit_id='u'),cfg)
    self.assertEqual(saved['budget'],expected)
 def test_local_budget_includes_full_body_and_applies_explicit_reserve(self):
  cfg=dict(self.config,context_window_tokens=3000,output_reserve_tokens=1000,input_budget_tokens=1800)
  payload=context_plan.local_payload(cfg,'あ'*400,4096,2048)
  self.assertEqual(payload['options']['num_ctx'],3000)
  self.assertEqual(payload['options']['num_predict'],1000)
  size=context_plan.size(payload)
  self.assertTrue(context_plan.local_fits(dict(cfg,input_budget_tokens=size),payload['prompt'],4096,2048,5000))
  self.assertFalse(context_plan.local_fits(dict(cfg,input_budget_tokens=size-1),payload['prompt'],4096,2048,5000))
  with self.assertRaises(InputBlocked):context_plan.local_payload(dict(cfg,output_reserve_tokens=3000),'本文',4096,2048)
 def test_multi_fragment_calls_share_cumulative_budget_and_keep_wire_artifact(self):
  records=[];calls=[]
  source='[[1234abcd:0]]'.join(['あいうえお']*10)
  def reply(*args,**kwargs):
   calls.append(args[2]);return {'done':True,'done_reason':'stop','response':'あいうえお'}
  cfg=dict(self.config,output_mode='sakura',max_total_input_tokens=1500,_artifact_callback=lambda k,v:records.append((k,v)))
  with patch('providers.api_call',side_effect=reply),self.assertRaises(InputBlocked):
   providers.translate_api(cfg,dict(self.assignment,source_text=source))
  self.assertGreater(len(calls),0);self.assertLess(len(calls),10)
  actual=[v for k,v in records if k=='provider_wire_input']
  self.assertEqual(len(actual),len(calls))
  self.assertEqual(actual[-1]['cumulative_input_proxy'],sum(context_plan.size(p) for p in calls))
  self.assertLessEqual(actual[-1]['cumulative_input_proxy'],1500)
  self.assertEqual(actual[0]['payload'],calls[0])
 def test_structured_ollama_enforces_schema_and_full_wire_size(self):
  content='あ'*100
  cfg=dict(self.config,output_mode='structured',context_window_tokens=800,output_reserve_tokens=100)
  calls=[]
  def reply(*args,**kwargs):calls.append(args[2]);return {'done':True,'done_reason':'stop','message':{'content':'{"text":"譯文"}'}}
  output_adapter.structured_local(cfg,self.assignment,content,reply)
  self.assertEqual(calls[0]['options']['num_ctx'],800)
  self.assertEqual(calls[0]['options']['num_predict'],100)
  self.assertLessEqual(context_plan.size(calls[0]),700)
  with self.assertRaises(InputBlocked):output_adapter.structured_local(dict(cfg,input_budget_tokens=400),self.assignment,content,reply)
  self.assertEqual(len(calls),1)

if __name__=='__main__':unittest.main()
