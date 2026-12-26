import json,pathlib,sys,threading,unittest
from types import SimpleNamespace
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'core'))
from antigravity import permission,options,Antigravity,ACPError

class ACPTests(unittest.TestCase):
 def request(self):return {'toolCall':{'name':'epub_get_assignment','rawInput':{'request_id':'r'}},'options':[{'kind':'allow_once','optionId':'once'}]}
 def wrapped(self,**fields):
  raw=dict(ServerName='epub',ToolName='epub_get_review_text',Arguments={'request_id':'r','page':0})
  raw.update(fields)
  return dict(self.request(),sessionId='s',toolCall={'name':'call_mcp_tool','rawInput':raw})
 def test_scoped_permission(self):self.assertEqual(permission(self.request(),'r')['optionId'],'once')
 def test_other_request_denied(self):self.assertEqual(permission(self.request(),'other')['outcome'],'cancelled')
 def test_title_does_not_authorize(self):
  p=self.request();p['toolCall']={'title':'epub_get_assignment','name':'execute','rawInput':{'request_id':'r'}}
  self.assertEqual(permission(p,'r')['outcome'],'cancelled')
 def test_wrapped_and_native_tools_only_choose_single_use(self):
  native=self.request()
  native['toolCall']['name']='mcp_epub_epub_get_assignment'
  for p in (native,self.wrapped(),self.wrapped(ToolName='epub_submit_candidates',Arguments={'request_id':'r','text':'test'})):
   p['options'].insert(0,{'kind':'allow_always','optionId':'always'})
   self.assertEqual(permission(p,'r','s'),{'outcome':'selected','optionId':'once'})
 def test_wrapper_must_identify_exactly_one_scoped_epub_tool(self):
  for fields in [
     dict(ServerName='other'),dict(ServerName='EPUB'),dict(ToolName='epub_list_assignments'),
     dict(ToolName='execute'),dict(ToolName='call_mcp_tool'),dict(ToolName='mcp_epub_epub_get_assignment'),
     dict(ToolName=[]),dict(Arguments={}),dict(Arguments='{"request_id":"r"}'),dict(Arguments=['r']),
     dict(Arguments={'request_id':'other'}),dict(request_id='r'),dict(arguments={'request_id':'r'})]:
   with self.subTest(fields=fields):
    self.assertEqual(permission(self.wrapped(**fields),'r','s'),{'outcome':'cancelled'})
  for missing in ('ServerName','ToolName','Arguments'):
   p=self.wrapped()
   del p['toolCall']['rawInput'][missing]
   self.assertEqual(permission(p,'r','s'),{'outcome':'cancelled'})
 def test_malformed_or_inactive_permissions_fail_closed(self):
  for p in [None,[],{},dict(self.request(),toolCall=None),dict(self.request(),toolCall={'name':[],'rawInput':{}}),
            dict(self.request(),toolCall={'name':'epub_get_context','rawInput':'r'}),dict(self.wrapped(),sessionId='other')]:
   self.assertEqual(permission(p,'r','s'),{'outcome':'cancelled'})
  for rid in (None,'',' ',True,[]):
   self.assertEqual(permission(self.wrapped(Arguments={'request_id':rid}),rid,'s'),{'outcome':'cancelled'})
 def test_ambiguous_or_invalid_permission_options_are_denied(self):
  grant={'kind':'allow_once','optionId':'once'}
  for choices in (None,{},[],[None,grant],[{},grant],[{'kind':'allow_always','optionId':'always'}],
                  [{'kind':'allow_once'}],[dict(grant,optionId=' ')],[dict(grant,optionId=1)],
                  [grant,dict(grant,optionId='also')],[grant,dict(grant,kind='allow_always')]):
   with self.subTest(choices=choices):
    self.assertEqual(permission(dict(self.wrapped(),options=choices),'r','s'),{'outcome':'cancelled'})
 def test_reader_binds_permissions_to_active_session(self):
  c=object.__new__(Antigravity)
  c.pending={};c.session='s';c.request_id='r'
  params=[dict(self.wrapped(),sessionId='other'),None,self.wrapped()]
  c.proc=SimpleNamespace(stdout=[json.dumps(dict(method='session/request_permission',id=i,params=p)) for i,p in enumerate(params)])
  replies=[];c.send=replies.append
  c.read()
  self.assertEqual([reply['result']['outcome']['outcome'] for reply in replies],['cancelled','cancelled','selected'])
 def test_nested_model_options(self):self.assertEqual(options([{'options':[{'value':'m','name':'Model'}]}]),[{'value':'m','name':'Model'}])
 def test_catalog_requires_real_model_list(self):
  c=object.__new__(Antigravity);c.new=lambda:{'sessionId':'s'}
  with self.assertRaises(ACPError):c.catalog()
 def test_catalog_from_session(self):
  c=object.__new__(Antigravity);c.new=lambda:{'configOptions':[{'category':'model','options':[{'value':'m','name':'Model'}]}]}
  self.assertEqual(c.catalog()['models'],[{'id':'m','name':'Model'}])

class PromptTests(unittest.TestCase):
 def client(self,fail=False):
  c=object.__new__(Antigravity)
  c.root=pathlib.Path('.')
  def new(mcp):
   self.assertIsNone(c.request_id)
   c.session='s'
   c.state={'models':{'currentModelId':'m','availableModels':[{'modelId':'m'}]}}
  prompts=[]
  def call(method,params,**kwargs):
   self.assertEqual(method,'session/prompt')
   self.assertEqual(c.request_id,'r')
   prompts.append(params['prompt'][0]['text'])
   if fail:raise ACPError('offline')
   return {'stopReason':'end_turn'}
  c.new=new;c.call=call
  return c,prompts
 def test_prompt_only_requests_pages_for_this_task(self):
  for task in ('review_chapters','understand_chapters','translate','extract_catalog',None):
   with self.subTest(task=task):
    c,prompts=self.client()
    c.translate('m','r','base','ephemeral',threading.Event(),lambda _:None,task=task)
    self.assertIsNone(c.request_id)
    prompt,=prompts
    for phrase in ('request_id=r','epub_get_assignment','epub_get_context','paged_result=true','payload_id',
                   'epub_get_tool_page','total_pages-1','json_text','epub_submit_candidates','output_contract','saved=true'):
     self.assertIn(phrase,prompt)
    for phrase in ('draft_pages-1','epub_get_review_text','render_hash'):
     self.assertEqual(phrase in prompt,task in (None,'review_chapters'))
    for phrase in ('source_pages-1','epub_get_analysis_text'):
     self.assertEqual(phrase in prompt,task in (None,'understand_chapters'))
    self.assertNotIn('ephemeral',prompt)
 def test_failed_prompt_revokes_scope_without_resending(self):
  c,prompts=self.client(fail=True)
  with self.assertRaisesRegex(ACPError,'offline'):
   c.translate('m','r','base','ephemeral',threading.Event(),lambda _:None)
  self.assertEqual(len(prompts),1)
  self.assertIsNone(c.request_id)
