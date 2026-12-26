import json,pathlib,sys,tempfile,time,threading,unittest
from unittest.mock import patch
ROOT=pathlib.Path(__file__).resolve().parent.parent;sys.path.insert(0,str(ROOT/'core'))
import server,book_pipeline as flow,chapter_review as review,review_provider,understanding
from store import Store,dumps,Conflict
from understanding_fixture import fixture,fixture_translation

class PipelineTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.old=server.store;self.store=Store(self.tmp.name);server.store=self.store;flow.recover(self.store)
  self.bid=self.store.import_book(fixture(),'ja','source');self.chapters=[c['id'] for c in understanding.chapter_index(self.store,self.bid) if c['title'] in ('出発','真相')]
  self.profiles={'translation':{'backend':'chat','model':'small'},'understanding':{'backend':'chat','model':'long','max_source_chars':80000}}
  self.calls=[];self.fail_once=False;self.reject_units=False;self.uncertain_entities=False
 def tearDown(self):
  for r in list(flow.RUNTIME.values()):
   r['stop'].set();r['thread'].join(5)
  server.store=self.old;self.store.db.close();self.tmp.cleanup()
 def test_remaining_pause_resume_and_legacy_ollama_review_never_reopen_finalized_chapter(self):
  import review_state
  from test_model_roles import sample,JA
  self.bid=self.store.import_book(sample('花。',JA),'ja','source')
  first=self.store.units(self.bid,0)['items'][0]['id']
  self.store.edit(first,'已定案的花。',0)
  review_state.verify_unit(self.store,first,{'basis':review_state.projection(self.store,self.bid)['_unit_basis'][first]})
  original=self.store.unit(first)
  second=self.store.units(self.bid,1)['items'][0]['id']
  for role in ('understanding','audit'):
   self.profiles[role]=dict(backend='chat',model='old-'+role,local_only=True,
                           output_mode='structured',base_url='http://127.0.0.1:11434/v1')
  body=dict(scope='remaining',profiles=self.profiles,language_overrides={})
  plan=server.pipeline_preview(self.bid,body)
  self.assertEqual(plan['chapters'],[1])
  self.assertNotIn('已定案的花',dumps(plan))
  def initial(cfg,snap):
   self.assertEqual(snap['unit_id'],second)
   self.assertNotIn('已定案的花',dumps(snap))
   flow.action(self.store,cfg['_pipeline_id'],'pause')
   # A raw echo would itself trigger possible_omission and require human review.
   self.assertEqual(snap['source_text'],JA)
   result=json.loads(self.initial(cfg,snap))
   result['text']='初稿：「明天要出發嗎？」少女問道。庭院裡的白花輕輕搖曳。'
   return dumps(result)
  def audit(base,route,payload,*args,**kw):
   self.assertEqual((base,route),('http://127.0.0.1:11434/v1','chat/completions'))
   self.assertNotIn('已定案的花',dumps(payload))
   return self.model(base,route,payload,*args,**kw)
  with patch.object(server,'translate_api',side_effect=initial),patch.object(review_provider,'api_call',side_effect=audit):
   rid=server.pipeline_start(self.bid,dict(body,preview_revision=plan['preview_revision']))['id']
   before=self.wait(rid)
   self.assertEqual(before['state'],'paused',before.get('error'))
   self.assertEqual(self.calls,[('translate',second)])
   server.pipeline_action(self.bid,rid,dict(action='resume',profiles=before['config']))
   after=self.wait(rid)
   self.assertEqual(after['state'],'completed',after.get('error'))
  self.assertEqual([k for k,_ in self.calls],['translate','understand','audit','recheck'])
  self.assertEqual(self.store.unit(first),original)
  self.assertEqual(server.pipeline_remaining(self.bid,body)['chapters'],[])

 def test_distinct_audit_model_reaches_provider(self):
  self.profiles['audit']={'backend':'chat','model':'independent-audit','reasoning_effort':'high'}
  seen=[]
  def capture(base,route,payload,*args,**kwargs):
   snap=json.loads(payload['messages'][-1]['content'].rsplit('\n',1)[-1])
   seen.append((snap.get('check_stage','understand'),payload['model']))
   return self.model(base,route,payload,*args,**kwargs)
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=capture):
   run=self.launch([self.chapters[0]]);self.wait(run)
  self.assertEqual(seen,[('understand','long'),('audit','independent-audit'),('recheck','long')])
  saved=json.loads(self.store.db.execute('select config from book_pipelines where id=?',(run,)).fetchone()[0])
  self.assertEqual(saved['audit']['model'],'independent-audit')
 def test_partial_audit_receipt_pauses_and_resumes_only_remaining_checks(self):
  observed=[];first=[True]
  def model(base,route,payload,*args,**kwargs):
   snap=json.loads(payload['messages'][-1]['content'].rsplit('\n',1)[-1])
   response=self.model(base,route,payload,*args,**kwargs)
   if snap.get('check_stage')=='audit':
    ids=[i['id'] for i in snap['check_items']];observed.append(ids)
    if first[0]:
     first[0]=False
     value=json.loads(response['choices'][0]['message']['content'])
     value['decisions']=value['decisions'][:1];value['remaining_ids']=ids[1:]
     response['choices'][0]['message']['content']=dumps(value)
     active=self.store.db.execute("SELECT id FROM book_pipelines WHERE state='running'").fetchone()[0]
     flow.action(self.store,active,'pause')
   return response
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=model):
   run=self.launch([self.chapters[0]]);first_result=self.wait(run)
   self.assertEqual(first_result['state'],'paused',first_result.get('error'))
   self.assertEqual(first_result['chapters'][0]['progress']['windows']['remaining'],1)
   self.assertEqual(first_result['chapters'][0]['progress']['windows']['check_completed'],1)
   self.assertEqual(first_result['chapters'][0]['progress']['windows']['check_remaining'],len(observed[0])-1)
   receipt=json.loads(self.store.db.execute("SELECT r.receipt FROM requests r JOIN pipeline_checks c ON c.request=r.id WHERE c.stage='audit'").fetchone()[0])
   self.assertFalse(receipt['coverage_complete']);self.assertEqual(receipt['remaining_check_ids'],observed[0][1:])
   flow.launch(self.store,run,self.profiles,server.pipeline_execute);result=self.wait(run)
  self.assertEqual(result['state'],'completed',result.get('error'))
  self.assertEqual(observed[1],observed[0][1:]);self.assertEqual(len(observed),2)
  merged=json.loads(self.store.db.execute('SELECT audit FROM pipeline_chapters WHERE run=?',(run,)).fetchone()[0])
  self.assertEqual([d['id'] for d in merged['decisions']],observed[0])
 def test_truncated_audit_window_is_replaced_without_accepting_partial_output(self):
  observed=[];first=[True]
  def model(base,route,payload,*args,**kwargs):
   snap=json.loads(payload['messages'][-1]['content'].rsplit('\n',1)[-1])
   response=self.model(base,route,payload,*args,**kwargs)
   if snap.get('check_stage')=='audit':
    observed.append([i['id'] for i in snap['check_items']])
    if first[0]:first[0]=False;response['choices'][0]['finish_reason']='length'
   return response
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=model):
   result=self.wait(self.launch([self.chapters[0]]))
  self.assertEqual(result['state'],'completed',result.get('error'))
  self.assertEqual(len(observed),3)
  self.assertEqual(observed[1]+observed[2],observed[0])
  self.assertTrue(all(len(ids)<len(observed[0]) for ids in observed[1:]))
  superseded=self.store.db.execute("SELECT t.job FROM stage_tasks t JOIN stage_window_plans p ON p.id=t.plan WHERE p.stage='audit' AND t.state='superseded'").fetchone()[0]
  self.assertIsNone(self.store.db.execute('SELECT receipt FROM requests WHERE job=?',(superseded,)).fetchone()[0])
  self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM pipeline_checks c JOIN requests r ON c.request=r.id WHERE r.job=?',(superseded,)).fetchone()[0],0)
  import stage_windows
  progress=stage_windows.progress(self.store,result['id'],self.chapters[0],'audit')
  self.assertEqual(progress['replanned'],1);self.assertEqual(progress['total'],2);self.assertEqual(progress['completed'],2)
 def test_worker_resumes_local_fragment_tree_in_same_logical_run(self):
  import providers
  unit=next(u for u in self.store.units(self.bid)['items'] if u['source_text'].startswith('春人は星霧'))
  source=unit['source_text'];calls=[];fail=[True]
  def reply(base,route,payload,*args,**kwargs):
   text=payload['prompt'].split('将下面的日文文本翻译成中文：',1)[1].split('<|im_end|>',1)[0]
   calls.append(text)
   if text==source:return {'done':True,'done_reason':'length','response':'半成品'}
   if len(calls)==3 and fail[0]:fail[0]=False;raise providers.ProviderError('known HTTP 503')
   return {'done':True,'done_reason':'stop','response':text,'prompt_eval_count':2,'eval_count':1}
  def work(jid):
   cfg={'backend':'chat','model':'local','base_url':'http://localhost:11434/v1','output_mode':'sakura','language':'ja','task':'translate','_pipeline_id':'same-logical-run'}
   with self.store.db:self.store.db.execute('INSERT INTO jobs(id,book,config,state,total,created) VALUES(?,?,?,?,?,?)',(jid,self.bid,dumps(cfg),'queued',1,time.time()))
   server.controls[jid]={'cancel':threading.Event(),'pause':threading.Event(),'finished':False}
   server.worker(jid,[unit['id']],cfg,[])
   return self.store.db.execute('SELECT state,error FROM jobs WHERE id=?',(jid,)).fetchone()
  with patch.object(providers,'api_call',side_effect=reply):
   first=work('fragment-first');self.assertEqual(first['state'],'failed',first['error'])
   self.assertIsNone(self.store.unit(unit['id'])['selected'])
   count=len(calls);self.assertEqual(count,3)
   second=work('fragment-second');self.assertEqual(second['state'],'completed',second['error'])
  self.assertEqual(len(calls),4);self.assertEqual(calls.count(source),1)
  self.assertEqual(calls.count(calls[1]),1)
  receipt=self.store.db.execute('SELECT receipt FROM requests WHERE job=?',('fragment-second',)).fetchone()[0]
  self.assertIsNotNone(receipt)
  measured=json.loads(self.store.db.execute('SELECT data FROM model_usage WHERE job=?',('fragment-second',)).fetchone()[0])
  self.assertEqual(measured['calls'],1);self.assertEqual(measured['reused_fragments'],1)
 def test_unknown_analysis_dispatch_resume_does_not_create_or_call_again(self):
  calls=[]
  def timeout(base,route,payload,*args,**kwargs):
   calls.append(payload)
   kwargs['dispatch']('started')
   raise TimeoutError('response lost after send')
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=timeout):
   run=self.launch([self.chapters[0]]);first=self.wait(run)
   self.assertEqual(first['state'],'paused',first.get('error'))
   self.assertEqual(first['chapters'][0]['dispatch_state'],'delivery_unknown')
   jobs=self.store.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0]
   requests=self.store.db.execute('SELECT COUNT(*) FROM requests').fetchone()[0]
   thread=flow.RUNTIME[run]['thread']
   with self.assertRaisesRegex(Conflict,'派送仍未確認'):
    flow.launch(self.store,run,self.profiles,server.pipeline_execute)
   self.assertIs(flow.RUNTIME[run]['thread'],thread)
   second=flow.snapshot(self.store,self.bid)[0]
  self.assertEqual(len(calls),1)
  self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0],jobs)
  self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM requests').fetchone()[0],requests)
  self.assertEqual(second['chapters'][0]['dispatch_state'],'delivery_unknown')
  self.assertEqual(second['state'],'paused')
  self.assertEqual(second['chapters'][0]['stage'],'understand')
  self.assertEqual(server.pipeline_detail(self.bid,run,self.chapters[0])['dispatch_state'],'delivery_unknown')
 def test_unknown_audit_dispatch_resume_does_not_repeat(self):
  calls=[]
  def timeout(base,route,payload,*args,**kwargs):
   snap=json.loads(payload['messages'][-1]['content'].rsplit('\n',1)[-1])
   if snap.get('check_stage')=='audit':
    calls.append(payload);kwargs['dispatch']('started');raise TimeoutError('audit response lost')
   return self.model(base,route,payload,*args,**kwargs)
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=timeout):
   run=self.launch([self.chapters[0]]);first=self.wait(run)
   self.assertEqual(first['chapters'][0]['dispatch_state'],'delivery_unknown')
   jobs=self.store.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0]
   thread=flow.RUNTIME[run]['thread']
   with self.assertRaisesRegex(Conflict,'派送仍未確認'):
    flow.launch(self.store,run,self.profiles,server.pipeline_execute)
   self.assertIs(flow.RUNTIME[run]['thread'],thread)
   resumed=flow.snapshot(self.store,self.bid)[0]
  self.assertEqual(len(calls),1)
  self.assertEqual(resumed['state'],'paused')
  self.assertEqual(resumed['chapters'][0]['stage'],'audit')
  self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0],jobs)
 def test_audit_windows_pause_resume_without_repeating_completed_calls(self):
  self.profiles['audit']={'backend':'chat','model':'audit','max_source_chars':12000}
  seen=[];pause_once=[True]
  def model(base,route,payload,*args,**kwargs):
   snap=json.loads(payload['messages'][-1]['content'].rsplit('\n',1)[-1])
   result=self.model(base,route,payload,*args,**kwargs)
   if snap.get('check_stage')=='audit':
    seen.append([i['id'] for i in snap['check_items']])
    if pause_once[0]:
     pause_once[0]=False;active=self.store.db.execute("SELECT id FROM book_pipelines WHERE state='running'").fetchone()[0]
     flow.action(self.store,active,'pause')
   return result
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=model):
   run=self.launch([self.chapters[0]]);paused=self.wait(run)
   self.assertEqual(paused['state'],'paused',paused.get('error'))
   self.assertEqual(paused['chapters'][0]['progress']['windows']['completed'],1)
   self.assertGreater(paused['chapters'][0]['progress']['windows']['remaining'],0)
   counts=dict(self.store.db.execute("SELECT t.state,COUNT(*) FROM stage_tasks t JOIN stage_window_plans p ON p.id=t.plan WHERE p.stage='audit' GROUP BY t.state").fetchall())
   self.assertEqual(counts.get('completed'),1);self.assertGreater(counts.get('pending',0),0)
   # Simulate a shutdown after the MCP/API receipt committed but before the
   # scheduler recorded completion. The receipt must prevent redispatch.
   with self.store.db:
    saved=self.store.db.execute("SELECT t.job FROM stage_tasks t JOIN stage_window_plans p ON p.id=t.plan WHERE p.stage='audit' AND t.state='completed'").fetchone()[0]
    self.store.db.execute("UPDATE stage_tasks SET state='running',result=NULL WHERE job=?",(saved,))
    self.store.db.execute("UPDATE jobs SET state='failed' WHERE id=?",(saved,))
   flow.launch(self.store,run,self.profiles,server.pipeline_execute);result=self.wait(run)
   self.assertEqual(result['state'],'completed',result.get('error'))
   ids=[key for window in seen for key in window]
   self.assertEqual(len(ids),len(set(ids)));self.assertGreater(len(seen),1)
   self.calls.clear();seen.clear();result=self.wait(self.launch([self.chapters[0]]))
   self.assertEqual(result['state'],'completed',result.get('error'));self.assertEqual(self.calls,[]);self.assertEqual(seen,[])
 def test_analysis_windows_pause_resume_preserves_candidates_and_receipts(self):
  self.analysis_windows_roundtrip(False)
 def test_long_output_truncation_replaces_only_failed_window_and_resumes(self):
  root=[True];pause=[True];attempts=[];successful=[];syntheses=[]
  def model(base,route,payload,*args,**kwargs):
   snap=json.loads(payload['messages'][-1]['content'].rsplit('\n',1)[-1])
   if snap.get('check_stage'):return self.model(base,route,payload,*args,**kwargs)
   if snap.get('analysis_reports'):syntheses.append(snap)
   else:
    ids=list(review.units(snap));attempts.append(ids)
    if root[0]:
     root[0]=False
     return {'choices':[{'message':{'content':'截斷半成品'},'finish_reason':'length'}]}
    successful.append(ids)
    if pause[0]:
     pause[0]=False
     active=self.store.db.execute("SELECT id FROM book_pipelines WHERE state='running'").fetchone()[0]
     flow.action(self.store,active,'pause')
   value={'contract_version':'entity-relations-v3','outline':'','chapters':[{'chapter':c['chapter'],'summary':''} for c in snap['draft_chapters']],
          'entities':[],'aliases':[],'relations':[],'uncertainties':[],'evidence':[],'claims':[],'summary_sentences':[],'patches':[]}
   if snap.get('analysis_reports'):value['analysis_coverage']=[]
   return {'choices':[{'message':{'content':dumps(value)},'finish_reason':'stop'}]}
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=model):
   run=self.launch([self.chapters[0]]);paused=self.wait(run)
   self.assertEqual(paused['state'],'paused',paused.get('error'))
   self.assertEqual(paused['chapters'][0]['progress']['windows']['replanned'],1)
   self.assertEqual(len(successful),1)
   flow.launch(self.store,run,self.profiles,server.pipeline_execute);result=self.wait(run)
  self.assertEqual(result['state'],'completed',result.get('error'))
  self.assertEqual(successful[0]+successful[1],attempts[0]);self.assertEqual(len(attempts),3)
  self.assertEqual(len(syntheses),1)
  final=json.loads(self.store.db.execute('SELECT snapshot FROM chapter_reviews WHERE id=?',(result['chapters'][0]['review'],)).fetchone()[0])
  self.assertEqual(list(review.units(final)),attempts[0])
  metadata=json.loads(self.store.db.execute("SELECT data FROM stage_window_plans WHERE stage='understand'").fetchone()[0])
  saved=json.loads(self.store.db.execute('SELECT data FROM chapter_reviews WHERE id=?',(result['chapters'][0]['review'],)).fetchone()[0])
  self.assertEqual(metadata['source_ordinals'],saved['analysis_provenance']['node']['leaves'])
  self.assertNotIn(0,metadata['source_ordinals'])
  old=self.store.db.execute("SELECT job FROM stage_tasks WHERE state='superseded'").fetchone()[0]
  self.assertIsNone(self.store.db.execute('SELECT receipt FROM requests WHERE job=?',(old,)).fetchone()[0])
 def test_hierarchical_analysis_preserves_candidates_and_reuses_completed_work(self):
  self.analysis_windows_roundtrip(True)
 def test_hierarchy_deferred_claims_remain_pending_without_retranslating(self):
  self.analysis_windows_roundtrip(True,True)
 def test_pipeline_uses_selected_markdown_and_each_stage_contract(self):
  import review_transport
  self.profiles['understanding']['input_presentation']='markdown'
  observed=[]
  def model(base,route,payload,*args,**kwargs):
   request=self.store.db.execute('SELECT snapshot FROM requests ORDER BY rowid DESC LIMIT 1').fetchone()
   snap=json.loads(request[0]);observed.append(snap.get('check_stage','understand'))
   self.assertTrue(review_transport.enabled(snap))
   self.assertIn(snap['output_contract'],payload['messages'][0]['content'])
   self.assertIn('資料頁',payload['messages'][1]['content'])
   return self.model(base,route,dict(payload,messages=[{'content':dumps(review.public(snap))}]),*args,**kwargs)
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=model):
   result=self.wait(self.launch([self.chapters[0]]))
  self.assertEqual(result['state'],'completed',result.get('error'))
  self.assertEqual(observed,['understand','audit','recheck'])
  for row in self.store.db.execute('SELECT snapshot,id FROM requests'):
   snap=json.loads(row['snapshot'])
   if snap.get('task')==review.TASK:self.assertTrue(review_transport.complete(self.store,row['id'],snap))
 def analysis_windows_roundtrip(self,hierarchical,deferred=False):
  self.profiles['understanding']['max_source_chars']=12000 if hierarchical else 16000
  seen=[];syntheses=[];pause=[True]
  def model(base,route,payload,*args,**kwargs):
   snap=json.loads(payload['messages'][-1]['content'].rsplit('\n',1)[-1])
   if snap.get('check_stage'):return self.model(base,route,payload,*args,**kwargs)
   if snap.get('analysis_reports'):
    syntheses.append(snap)
    value={'patches':[],'analysis_coverage':[]}
   else:
    seen.append(list(review.units(snap)))
    response=self.model(base,route,payload,*args,**kwargs)
    value=json.loads(response['choices'][0]['message']['content'])
    if pause[0]:
     pause[0]=False
     flow.action(self.store,run_holder[0],'pause')
   value.update(contract_version='entity-relations-v3',outline='',
      chapters=[{'chapter':c['chapter'],'summary':''} for c in snap['draft_chapters']],
      entities=[],aliases=[],relations=[],uncertainties=[],evidence=[],claims=[],summary_sentences=[])
   if hierarchical and not snap.get('analysis_reports'):value['uncertainties']=['待核對。'*700]
   if deferred:
    if snap.get('analysis_reports'):
     value['analysis_coverage']=[{'source_claim_id':c['id'],'disposition':'deferred','claim_refs':[],'reason':'缺乏跨窗依據'} for r in snap['analysis_reports'] for c in r['claims']]
    else:
     u=next(iter(review.units(snap).values()));quote=u['source_text']
     value['evidence']=[{'id':'ev','unit_id':u['unit_id'],'start_cp':0,'end_cp':len(quote),'quote':quote}]
     value['claims']=[{'id':'event','kind':'event','subject':'scene','object':'event','statement':'此段敘事需確認','certainty':'contextual','evidence_refs':['ev']}]
   return {'choices':[{'message':{'content':dumps(value)}}],'usage':{'prompt_tokens':100,'completion_tokens':50}}
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=model):
   run=flow.create(self.store,self.bid,self.profiles,[self.chapters[0]]);run_holder=[run]
   flow.launch(self.store,run,self.profiles,server.pipeline_execute);paused=self.wait(run)
   self.assertEqual(paused['state'],'paused',paused.get('error'));self.assertEqual(len(seen),1)
   self.assertGreater(paused['chapters'][0]['progress']['windows']['remaining'],0)
   with self.store.db:
    saved=self.store.db.execute("SELECT job FROM stage_tasks WHERE state='completed'").fetchone()[0]
    self.store.db.execute("UPDATE stage_tasks SET state='running',result=NULL WHERE job=?",(saved,))
    self.store.db.execute("UPDATE jobs SET state='failed' WHERE id=?",(saved,))
   flow.launch(self.store,run,self.profiles,server.pipeline_execute);result=self.wait(run)
   self.assertEqual(result['state'],'completed_with_issues' if deferred else 'completed',result.get('error'))
   self.assertGreater(len(seen),1)
   if hierarchical:
    self.assertGreater(len(syntheses),1)
    self.assertGreater(syntheses[-1]['analysis_window']['level'],1)
   else:self.assertEqual(len(syntheses),1)
   ids=[key for packet in seen for key in packet];self.assertEqual(len(ids),len(set(ids)))
   final=self.store.db.execute('SELECT snapshot,data FROM chapter_reviews WHERE id=?',(result['chapters'][0]['review'],)).fetchone()
   final_snap,data=json.loads(final['snapshot']),json.loads(final['data'])
   self.assertEqual(set(review.units(final_snap)),set(ids))
   self.assertEqual(len(data['candidates']),len(seen))
   self.assertEqual(sorted(data['analysis_provenance']['node']['leaves']),list(range(len(seen))))
   if deferred:
    self.assertEqual(len(data['analysis_deferred']),len(seen))
    self.assertEqual(len(result['chapters'][0]['result']['pending_relationships']),len(seen))
    import review_state
    self.assertTrue(any(i['reason']=='缺乏跨窗依據' for i in review_state.projection(self.store,self.bid)['issues']))
   seen.clear();syntheses.clear();self.calls.clear()
   again=self.wait(self.launch([self.chapters[0]]))
   self.assertEqual(again['state'],'completed_with_issues' if deferred else 'completed',again.get('error'))
   self.assertEqual(seen,[]);self.assertEqual(syntheses,[]);self.assertEqual(self.calls,[])
 def test_v3_rejected_fact_and_summary_do_not_reach_next_chapter(self):
  observed=[]
  def model(base,route,payload,*args,**kwargs):
   snap=json.loads(payload['messages'][-1]['content'].rsplit('\n',1)[-1])
   result=self.model(base,route,payload,*args,**kwargs)
   value=json.loads(result['choices'][0]['message']['content'])
   if snap.get('check_stage','understand')=='understand':
    observed.append(snap.get('machine_reviewed_context',[]))
    chapter=snap['draft_chapters'][0]['chapter'];u=next(iter(review.units(snap).values()));quote=u['source_text']
    value.update(contract_version='entity-relations-v3',entities=[],aliases=[],relations=[],
      evidence=[{'id':'ev','unit_id':u['unit_id'],'start_cp':0,'end_cp':len(quote),'quote':quote}],
      claims=[{'id':'bad','kind':'event','subject':'scene','object':'forest','statement':'無依據的森林選擇','certainty':'contextual','evidence_refs':['ev']}],
      summary_sentences=[{'id':'s','chapter':chapter,'text':'無依據的森林選擇','claim_refs':['bad']}],
      outline='無依據的森林選擇',chapters=[{'chapter':chapter,'summary':'無依據的森林選擇'}])
   else:
    for d in value['decisions']:
     if d['id']=='claims:bad':d.update(verdict='rejected',reason='原文沒有支持這項事實')
   result['choices'][0]['message']['content']=dumps(value);return result
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=model):
   result=self.wait(self.launch())
  self.assertIn(result['state'],('completed','completed_with_issues'),result.get('error'))
  self.assertEqual(len(observed),2)
  # Empty, rejected graphs are retained internally but never fill an
  # unrelated first packet just because there is room.
  self.assertEqual(observed,[[],[]])
  internal=flow.memory(self.store,self.bid)
  self.assertTrue(internal)
  for memory in internal:
   self.assertEqual(memory['facts']['claims'],[])
   self.assertEqual(memory['facts']['summary_sentences'],[])
   self.assertEqual(memory['graph']['claims'],[])
  self.assertTrue(all(c['result']['pending_relationships'] for c in result['chapters']))
 def test_full_reuse_preserves_fact_lineage_across_same_text_revision_and_rejection(self):
  import fact_memory
  def model(base,route,payload,*args,**kwargs):
   snap=json.loads(payload['messages'][-1]['content'].rsplit('\n',1)[-1])
   result=self.model(base,route,payload,*args,**kwargs)
   if not snap.get('check_stage'):
    value=json.loads(result['choices'][0]['message']['content']);chapter=snap['draft_chapters'][0]['chapter']
    u=next(iter(review.units(snap).values()));quote=u['source_text']
    value.update(contract_version='entity-relations-v3',entities=[],aliases=[],relations=[],
     evidence=[{'id':'ev','unit_id':u['unit_id'],'start_cp':0,'end_cp':len(quote),'quote':quote}],
     claims=[{'id':'c','kind':'event','subject':'scene','object':'opening','statement':'本章開始','certainty':'explicit','evidence_refs':['ev']}],
     summary_sentences=[{'id':'s','chapter':chapter,'text':'本章開始','claim_refs':['c']}],outline='本章開始',chapters=[{'chapter':chapter,'summary':'本章開始'}])
    result['choices'][0]['message']['content']=dumps(value)
   return result
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=model):
   first=self.wait(self.launch([self.chapters[0]]));self.assertEqual(first['state'],'completed',first.get('error'))
   origin=first['chapters'][0]['review']
   unit=next(u for u in self.store.units(self.bid)['items'] if u['chapter']==self.chapters[0])
   self.store.revision(unit,unit['translation'],'模型',select=True,expected=unit['version'])
   self.calls.clear();second=self.wait(self.launch([self.chapters[0]]))
   self.assertEqual(second['state'],'completed',second.get('error'));self.assertEqual(self.calls,[])
   self.assertEqual(second['chapters'][0]['review'],origin)
   memory=flow.memory(self.store,self.bid)[0]
   self.assertEqual([c['id'] for c in memory['graph']['claims']],['c'])
   self.assertEqual([c['id'] for c in memory['facts']['claims']],['c'])
   with self.store.db:fact_memory.reject(self.store,origin,{'c'})
   self.assertEqual(flow.memory(self.store,self.bid)[0]['graph']['claims'],[])
   third=self.wait(self.launch([self.chapters[0]]))
   self.assertEqual(self.calls,[]);self.assertEqual(third['chapters'][0]['review'],origin)
   self.assertEqual(flow.memory(self.store,self.bid)[0]['graph']['claims'],[])
 def test_v3_approved_name_is_projected_into_later_same_chapter_assignment(self):
  def model(base,route,payload,*args,**kwargs):
   snap=json.loads(payload['messages'][-1]['content'].rsplit('\n',1)[-1])
   result=self.model(base,route,payload,*args,**kwargs)
   value=json.loads(result['choices'][0]['message']['content'])
   if snap.get('check_stage','understand')=='understand':
    entity=value['entities'][0];ev=entity['evidence'];raw=snap['_sources'][ev['unit_id']]['text'] if '_sources' in snap else review.units(snap)[ev['unit_id']]['source_text']
    start=raw.index(ev['quote']);chapter=snap['draft_chapters'][0]['chapter'];entity['claim_refs']=['c1']
    value.update(contract_version='entity-relations-v3',
      evidence=[{'id':'ev','unit_id':ev['unit_id'],'start_cp':start,'end_cp':start+len(ev['quote']),'quote':ev['quote']}],
      claims=[{'id':'c1','kind':'identity','subject':'e1','object':'春人','statement':'人物名為春人','certainty':'explicit','evidence_refs':['ev']}],
      summary_sentences=[{'id':'s','chapter':chapter,'text':'人物名為春人。','claim_refs':['c1']}],
      outline='人物名為春人。',chapters=[{'chapter':chapter,'summary':'人物名為春人。'}])
   result['choices'][0]['message']['content']=dumps(value);return result
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=model):
   result=self.wait(self.launch([self.chapters[0]]))
  self.assertEqual(result['state'],'completed',result.get('error'))
  later=max((u for u in self.store.units(self.bid)['items'] if u['chapter']==self.chapters[0] and '春人' in u['source_text']),key=lambda u:u['ordinal'])
  u=self.store.unit(later['id']);assignment=server.assignment('',0,u,{'language':'ja','task':'translate','backend':'chat'},[])
  forms=assignment['person_context']['name_forms']
  self.assertEqual([(f['source'],f['target'],f['approval']) for f in forms],[('春人','春人','machine_checked')])
  self.assertNotIn('machine_reviewed_context',assignment)
  import name_consistency
  self.assertTrue(name_consistency.check(self.store,u,'錯誤姓名走了。'))
 def test_legacy_stage_mapping_and_audit_validation(self):
  self.assertEqual(flow.profile_for_stage(self.profiles,'audit')['model'],'long')
  self.profiles['audit']={'backend':'chat','model':'audit','output_mode':'plain'}
  with self.assertRaises(ValueError):flow.validate_profiles(self.profiles,'ja')
 def test_optional_check_combinations_execute_and_apply(self):
  for audit,recheck in ((False,False),(False,True),(True,False),(True,True)):
   with self.subTest(audit=audit,recheck=recheck):
    self.profiles['workflow']={'audit':audit,'recheck':recheck}
    self.profiles['translation']['draft_policy']='retranslate'
    self.calls.clear()
    with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):
     result=self.wait(self.launch([self.chapters[0]]))
    self.assertIn(result['state'],('completed','completed_with_issues'),result.get('error'))
    self.assertEqual([s for s,_ in self.calls if s!='translate'],['understand']+(['audit'] if audit else [])+(['recheck'] if recheck else []))
    chapter=result['chapters'][0]
    self.assertTrue(chapter['result']['applied'])
    self.assertFalse(chapter['result']['pending_units'])
 def test_disabled_audit_does_not_require_model(self):
  self.profiles.update(workflow={'audit':False},audit={})
  flow.validate_profiles(self.profiles,'ja')
 def test_disabling_checks_repeatedly_never_launders_rejected_candidate(self):
  self.reject_units=True
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):
   self.wait(self.launch([self.chapters[0]]))
   self.reject_units=False;self.profiles['workflow']={'audit':False,'recheck':False}
   for _ in range(2):
    result=self.wait(self.launch([self.chapters[0]]))
    self.assertEqual(result['state'],'completed_with_issues')
    self.assertTrue(result['chapters'][0]['result']['pending_units'])
    self.assertFalse(result['chapters'][0]['result']['applied'])
 def test_enabling_missing_check_preserves_applied_analysis_and_only_runs_missing_stage(self):
  import review_state
  for old,new,expected in (({'audit':True,'recheck':False},{'audit':True,'recheck':True},['recheck']),({'audit':False,'recheck':True},{'audit':True,'recheck':True},['audit']),({'audit':False,'recheck':False},{'audit':True,'recheck':True},['audit','recheck'])):
   with self.subTest(old=old):
    self.profiles['workflow']=old;self.profiles['translation']['draft_policy']='retranslate'
    with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):
     self.wait(self.launch([self.chapters[0]]))
    originals=[tuple(r) for r in self.store.db.execute('SELECT id,snapshot,data FROM chapter_reviews')]
    selected=[tuple(r) for r in self.store.db.execute('SELECT id,selected,version FROM units ORDER BY id')]
    self.profiles['workflow']=new;self.profiles['translation']['draft_policy']='reuse';self.calls.clear()
    before=self.store.db.total_changes
    preview=review_state.preview(self.store,self.bid,{'profiles':self.profiles,'scope':'selected','chapters':[self.chapters[0]]})
    self.assertEqual(before,self.store.db.total_changes)
    with patch.object(review_provider,'api_call',side_effect=self.model):result=self.wait(self.launch([self.chapters[0]]))
    self.assertIn(result['state'],('completed','completed_with_issues'),result.get('error'))
    self.assertEqual([s for s,_ in self.calls],expected)
    self.assertEqual(selected,[tuple(r) for r in self.store.db.execute('SELECT id,selected,version FROM units ORDER BY id')])
    for original in originals:self.assertEqual(original,tuple(self.store.db.execute('SELECT id,snapshot,data FROM chapter_reviews WHERE id=?',(original[0],)).fetchone()))
 def test_automatic_to_full_manual_does_not_reanalyse_already_applied_text(self):
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):self.wait(self.launch([self.chapters[0]]))
  self.profiles['workflow']={'adoption':'manual','manual_scope':'all_units'};self.calls.clear()
  with patch.object(review_provider,'api_call',side_effect=AssertionError('should only ask human')):
   result=self.wait(self.launch([self.chapters[0]]))
  self.assertEqual(result['state'],'completed_with_issues',result.get('error'))
  self.assertTrue(result['chapters'][0]['result']['pending_units']);self.assertEqual(self.calls,[])
 def test_remaining_uses_actual_obligations_not_any_policy_change(self):
  import review_state
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):self.wait(self.launch([self.chapters[0]]))
  self.profiles['workflow']={'audit':True,'recheck':False}
  fewer=review_state.preview(self.store,self.bid,{'profiles':self.profiles,'scope':'remaining'})
  self.assertNotIn(self.chapters[0],fewer['chapters'])
  self.profiles['workflow']={'adoption':'manual','manual_scope':'all_units'}
  manual=review_state.preview(self.store,self.bid,{'profiles':self.profiles,'scope':'remaining'})
  self.assertIn(self.chapters[0],manual['chapters'])
  chapter=next(p for p in manual['execution_plan'] if p['chapter']==self.chapters[0])
  self.assertEqual(chapter['long_calls'],0)
 def test_mismatched_saved_recheck_target_only_rechecks_affected_unit(self):
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):
   old=self.wait(self.launch([self.chapters[0]]))
  row=self.store.db.execute('SELECT recheck FROM pipeline_chapters WHERE run=?',(old['id'],)).fetchone()
  check=json.loads(row['recheck']);decision=next(d for d in check['decisions'] if d['id'].startswith('unit:'))
  decision['target_hash']='different-target'
  with self.store.db:
   self.store.db.execute('UPDATE pipeline_chapters SET recheck=? WHERE run=?',(dumps(check),old['id']))
   self.store.db.execute("UPDATE pipeline_checks SET data=? WHERE run=? AND stage='recheck'",(dumps(check),old['id']))
  self.calls.clear()
  with patch.object(review_provider,'api_call',side_effect=self.model):result=self.wait(self.launch([self.chapters[0]]))
  self.assertIn(result['state'],('completed','completed_with_issues'),result.get('error'))
  self.assertEqual([s for s,_ in self.calls],['recheck'])
 def test_completed_optional_checks_reused_without_model_calls(self):
  for audit,recheck in ((False,False),(False,True),(True,False)):
   with self.subTest(audit=audit,recheck=recheck):
    self.profiles['workflow']={'audit':audit,'recheck':recheck}
    self.profiles['translation']['draft_policy']='retranslate'
    with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):
     self.wait(self.launch([self.chapters[0]]))
    self.profiles['translation']['draft_policy']='reuse';self.calls.clear()
    with patch.object(review_provider,'api_call',side_effect=AssertionError('should reuse')):
     result=self.wait(self.launch([self.chapters[0]]))
    self.assertIn(result['state'],('completed','completed_with_issues'),result.get('error'))
    self.assertTrue(result['chapters'][0]['result']['reused_units']);self.assertEqual(self.calls,[])
 def test_manual_wait_can_be_recreated_without_analysis(self):
  self.profiles['workflow']={'adoption':'manual','manual_scope':'all_units'}
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):
   self.wait(self.launch([self.chapters[0]]))
  self.calls.clear()
  with patch.object(review_provider,'api_call',side_effect=AssertionError('manual wait must not reanalyse')):
   result=self.wait(self.launch([self.chapters[0]]))
  self.assertEqual(result['state'],'completed_with_issues',result.get('error'))
  self.assertTrue(result['chapters'][0]['result']['pending_units']);self.assertEqual(self.calls,[])
 def test_no_check_manual_issue_resolution_reuses_only_under_same_obligations(self):
  import review_state,human_reuse
  self.profiles['workflow']={'audit':False,'recheck':False,'adoption':'manual'}
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):self.wait(self.launch([self.chapters[0]]))
  item=next(i for i in review_state.projection(self.store,self.bid)['issues'] if i['kind']=='translation')
  review_state.decide(self.store,self.bid,item['id'],{'action':'resolve','basis':item['basis'],'decision_version':item['decision_version']})
  evidence=human_reuse.human_evidence(self.store,self.bid,self.chapters[0],self.profiles['workflow'])
  self.assertIn(item['unit_id'],evidence)
  self.assertNotIn(item['unit_id'],human_reuse.human_evidence(self.store,self.bid,self.chapters[0],{'audit':True,'recheck':False}))
 def test_full_manual_requires_whole_unit_confirmation_then_reuses(self):
  import review_state
  self.profiles['workflow']={'adoption':'manual','manual_scope':'all_units'}
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):
   self.wait(self.launch([self.chapters[0]]))
  issues=[i for i in review_state.projection(self.store,self.bid)['issues'] if i['kind']=='translation']
  self.assertTrue(issues)
  item=issues[0]
  self.assertTrue(item['requires_unit_approval'])
  review_state.decide(self.store,self.bid,item['id'],{'action':'dismiss','basis':item['basis'],'decision_version':item['decision_version']})
  now=next(i for i in review_state.projection(self.store,self.bid)['issues'] if i['id']==item['id'])
  self.assertEqual(now['state'],'open')
  for item in issues:
   stamp=review_state.projection(self.store,self.bid)['_unit_basis'][item['unit_id']]
   review_state.verify_unit(self.store,item['unit_id'],{'basis':stamp})
  self.assertFalse([i for i in review_state.projection(self.store,self.bid)['issues'] if i['kind']=='translation'])
  self.calls.clear()
  with patch.object(review_provider,'api_call',side_effect=AssertionError('confirmed units must not reanalyse')):
   result=self.wait(self.launch([self.chapters[0]]))
  self.assertIn(result['state'],('completed','completed_with_issues'),result.get('error'))
  self.assertEqual(self.calls,[])
 def test_optional_stages_resume_after_saved_receipt_without_repeating_model(self):
  for audit,recheck in ((False,False),(False,True),(True,False),(True,True)):
   sequence=['understand']+(['audit'] if audit else [])+(['recheck'] if recheck else [])
   for breakpoint in sequence:
    with self.subTest(audit=audit,recheck=recheck,breakpoint=breakpoint):
     self.profiles['workflow']={'audit':audit,'recheck':recheck}
     self.profiles['translation']['draft_policy']='retranslate';self.calls.clear()
     def interrupt(run,row,profiles):
      value=server.pipeline_execute(run,row,profiles)
      if row['stage']==breakpoint:raise ValueError('simulate exit after receipt')
      return value
     with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):
      run=flow.create(self.store,self.bid,self.profiles,[self.chapters[0]])
      flow.launch(self.store,run,self.profiles,interrupt)
      self.assertEqual(self.wait(run)['state'],'paused')
      flow.launch(self.store,run,self.profiles,server.pipeline_execute)
      result=self.wait(run)
     self.assertIn(result['state'],('completed','completed_with_issues'),result.get('error'))
     self.assertEqual([s for s,_ in self.calls if s!='translate'],sequence)
 def test_resume_rejects_changed_workflow(self):
  self.profiles['workflow']={'audit':False,'recheck':True}
  run=flow.create(self.store,self.bid,self.profiles,[self.chapters[0]])
  self.profiles['workflow']['audit']=True
  with self.assertRaises(Conflict):flow.launch(self.store,run,self.profiles,server.pipeline_execute)
 def test_manual_all_holds_unchanged_units_without_stalling_next_chapter(self):
  self.profiles['workflow']={'audit':False,'recheck':False,'adoption':'manual','manual_scope':'all_units'}
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):
   result=self.wait(self.launch())
  self.assertEqual(result['state'],'completed_with_issues')
  for chapter in result['chapters']:
   self.assertEqual(chapter['stage'],'done')
   self.assertFalse(chapter['result']['applied'])
   self.assertTrue(chapter['result']['pending_units'])
 def initial(self,config,snap):
  self.calls.append(('translate',snap['unit_id']));config['_usage_callback']({'input_tokens':15,'output_tokens':10})
  if self.fail_once:self.fail_once=False;raise ValueError('測試中斷')
  return dumps({'text':'初稿：'+fixture_translation(snap['source_text'])})
 def model(self,base,route,payload,*args,**kwargs):
  snap=json.loads(payload['messages'][-1]['content'].rsplit('\n',1)[-1]);stage=snap.get('check_stage','understand');self.calls.append((stage,None));drafts=review.units(snap)
  if stage=='understand':
   id=next(iter(drafts));quote=drafts[id]['source_text'][:20]
   entities=[]
   for k,u in drafts.items():
    if '春人' in u['source_text']:
     entities=[{'id':'e1','kind':'person','canonical_source':'春人','target':'春人','description':'測試人物','evidence':{'unit_id':k,'quote':u['source_text']}}];break
   value={'contract_version':'entity-relations-v2','outline':'測試大綱','chapters':[{'chapter':c['chapter'],'summary':'摘要'} for c in snap['draft_chapters']],'entities':entities,'aliases':[],'relations':[],'uncertainties':[],'patches':[{'unit_id':id,'before':'初稿：','after':'修正：','reason':'測試修正','evidence':quote}]}
   if '初稿：' not in drafts[id]['editable_translation']:value['patches']=[]
  else:
   rows=[]
   for i in snap['check_items']:
    id=i.get('unit_id') or i['value']['evidence']['unit_id']
    readonly={u['unit_id']:u for c in snap.get('readonly_context',[]) for u in c['units']}
    quote=(drafts.get(id) or readonly[id])['source_text'][:20] if i['kind']=='unit' else i['value']['evidence']['quote'][:20]
    verdict='uncertain' if self.uncertain_entities and i['kind']!='unit' else 'rejected' if self.reject_units and stage=='recheck' and i['kind']=='unit' else 'approved'
    rows.append({'id':i['id'],**({'target_version':i['target_version']} if 'target_version' in i else {}),'verdict':verdict,'reason':'合成測試判斷','evidence':{'unit_id':id,'quote':quote}})
   value={'decisions':rows}
  return {'choices':[{'message':{'content':dumps(value)}}],'usage':{'prompt_tokens':100,'completion_tokens':50}}
 def launch(self,chapters=None):
  id=flow.create(self.store,self.bid,self.profiles,chapters or self.chapters)
  flow.launch(self.store,id,self.profiles,server.pipeline_execute);return id
 def wait(self,id):
  flow.RUNTIME[id]['thread'].join(15);self.assertFalse(flow.RUNTIME[id]['thread'].is_alive());return flow.snapshot(self.store,self.bid)[0]
 def test_cancel_then_reselect_preserves_saved_translation(self):
  u=next(u for u in self.store.units(self.bid)['items'] if u['chapter']==self.chapters[0])
  self.store.edit(u['id'],u['source_text'],u['version'])
  selected=self.store.unit(u['id'])['selected']
  original=flow.create(self.store,self.bid,self.profiles,self.chapters)
  flow.action(self.store,original,'cancel')
  replacement=flow.create(self.store,self.bid,self.profiles,[self.chapters[-1]])
  self.assertEqual(self.store.unit(u['id'])['selected'],selected)
  self.assertEqual(self.store.db.execute('select state from book_pipelines where id=?',(original,)).fetchone()[0],'cancelled')
  self.assertEqual([r[0] for r in self.store.db.execute('select chapter from pipeline_chapters where run=?',(replacement,))],[self.chapters[-1]])
  self.assertEqual(self.store.db.execute('select count(*) from jobs').fetchone()[0],0)
 def test_external_mcp_initial_draft_uses_scoped_submission(self):
  from external_mcp import tickets
  from types import SimpleNamespace
  self.profiles['translation'].update(backend='external',model='antigravity')
  self.profiles['understanding'].update(backend='external',model='antigravity')
  root=pathlib.Path(self.tmp.name)
  with patch.object(server,'ROOT',root),patch.object(review_provider,'api_call',side_effect=self.model):
   # This services every local MCP ticket and page, not a network timeout.
   # Keep the consumer alive through the whole chapter on slower test hosts.
   run=self.launch([self.chapters[0]]);deadline=time.monotonic()+30;seen=set()
   while flow.RUNTIME[run]['thread'].is_alive() and time.monotonic()<deadline:
    for ticket in tickets(root/'.runtime/external-mcp'):
     rid=ticket['request_id']
     if rid in seen:continue
     request=SimpleNamespace(state=SimpleNamespace(scope=server.scopes[ticket['token']]))
     with self.assertRaises(ValueError):server.mcp_call({'name':'epub_get_assignment','arguments':{'request_id':'wrong'}},request)
     snap=server.mcp_call({'name':'epub_get_assignment','arguments':{'request_id':rid}},request)
     if snap.get('paged_result'):
      with self.assertRaises(ValueError):server.mcp_call({'name':'epub_submit_candidates','arguments':{'request_id':rid,'text':'{}'}},request)
      snap=json.loads(''.join(server.mcp_call({'name':'epub_get_tool_page','arguments':{'request_id':rid,'payload_id':snap['payload_id'],'page':page}},request)['json_text'] for page in range(snap['total_pages'])))
     if snap['task']=='review_chapters':
      with self.assertRaises(ValueError):server.mcp_call({'name':'epub_submit_candidates','arguments':{'request_id':rid,'text':'{}'}},request)
      for page in range(snap['draft_pages']):server.mcp_call({'name':'epub_get_review_text','arguments':{'request_id':rid,'page':page}},request)
      saved=json.loads(self.store.db.execute('SELECT snapshot FROM requests WHERE id=?',(rid,)).fetchone()[0])
      text=self.model('','',{'messages':[{'content':dumps(review.public(saved))}]})['choices'][0]['message']['content']
     else:text=dumps({'text':'初稿：'+fixture_translation(snap['source_text'])})
     server.mcp_call({'name':'epub_submit_candidates','arguments':{'request_id':rid,'text':text}},request)
     seen.add(rid)
    time.sleep(.05)
   result=self.wait(run)
  self.assertEqual(result['state'],'completed',result.get('error'));self.assertTrue(seen)
  self.assertEqual(tickets(root/'.runtime/external-mcp'),[])
 def test_new_run_resumes_saved_analysis(self):
  self.check_new_run_checkpoint('audit',['audit','recheck'])
 def test_new_run_resumes_saved_audit(self):
  self.check_new_run_checkpoint('recheck',['recheck'])
 def check_new_run_checkpoint(self,stop_stage,expected):
  for stop_stage,expected in [(stop_stage,expected)]:
   with self.subTest(stop_stage=stop_stage):
    def execute(run,row,profiles):
     if row['stage']==stop_stage:raise ValueError('停在下一階段前')
     return server.pipeline_execute(run,row,profiles)
    self.profiles['translation']['draft_policy']='reunderstand'
    with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):
     old=flow.create(self.store,self.bid,self.profiles,[self.chapters[0]])
     flow.launch(self.store,old,self.profiles,execute);self.assertEqual(self.wait(old)['state'],'paused')
     flow.action(self.store,old,'cancel');self.profiles['translation']['draft_policy']='reuse';self.calls.clear()
     result=self.wait(self.launch([self.chapters[0]]))
    self.assertEqual(result['state'],'completed')
    self.assertEqual([stage for stage,_ in self.calls],expected)
 def test_reunderstand_preserves_drafts_but_runs_three_long_stages(self):
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):
   self.wait(self.launch([self.chapters[0]]));self.calls.clear()
   self.profiles['translation']['draft_policy']='reunderstand'
   result=self.wait(self.launch([self.chapters[0]]))
  self.assertEqual(result['state'],'completed')
  self.assertEqual([stage for stage,_ in self.calls],['understand','audit','recheck'])
 def test_reuse_preview_is_read_only_and_zero_long_calls(self):
  import review_state
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):self.wait(self.launch([self.chapters[0]]))
  before=self.store.db.total_changes
  preview=review_state.preview(self.store,self.bid,{'profiles':self.profiles,'chapters':[self.chapters[0]]})
  self.assertEqual(self.store.db.total_changes,before)
  self.assertEqual(preview['long_calls_minimum'],0)
  self.assertEqual(preview['execution_plan'][0]['next_stage'],'done')
 def test_reuse_approved_chapter_makes_no_model_calls(self):
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):
   self.wait(self.launch([self.chapters[0]]));self.calls.clear()
   result=self.wait(self.launch([self.chapters[0]]))
   self.assertEqual(result['state'],'completed');self.assertEqual(self.calls,[])
   self.assertTrue(result['chapters'][0]['result']['reused_units'])
   self.wait(self.launch([self.chapters[0]]));self.assertEqual(self.calls,[])
 def test_changed_occurrence_rechecks_only_its_unit_then_reuses(self):
  import person_search
  chapter=self.chapters[0];targets=[]
  def capture(base,route,payload,*args,**kwargs):
   snap=json.loads(payload['messages'][-1]['content'].rsplit('\n',1)[-1])
   targets.append(set(review.units(snap)))
   return self.model(base,route,payload,*args,**kwargs)
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=capture):
   first=self.wait(self.launch([chapter]));rid=first['chapters'][0]['review']
   hit=next(h for h in person_search.occurrences(self.store,self.bid,rid,'e1')['items'] if h['chapter']==chapter)
   with self.store.db:person_search.decide(self.store,self.bid,rid,'e1',dict(hit,action='confirm'))
   targets.clear();second=self.wait(self.launch([chapter]))
   self.assertEqual(second['state'],'completed',second.get('error'))
   self.assertEqual(targets,[{hit['unit_id']}]*3)
   targets.clear();self.wait(self.launch([chapter]));self.assertEqual(targets,[])
 def test_only_rejected_unit_is_sent_to_long_stages(self):
  rejected=[];original=self.model;captures=[]
  def mixed(base,route,payload,*args,**kwargs):
   snap=json.loads(payload['messages'][-1]['content'].rsplit('\n',1)[-1])
   out=original(base,route,payload,*args,**kwargs)
   if snap.get('check_stage')=='recheck':
    value=json.loads(out['choices'][0]['message']['content']);unit=[d for d in value['decisions'] if d['id'].startswith('unit:')][-1]
    unit['verdict']='rejected';rejected.append(unit['id'][5:]);out['choices'][0]['message']['content']=dumps(value)
   return out
  def capture(base,route,payload,*args,**kwargs):
   snap=json.loads(payload['messages'][-1]['content'].rsplit('\n',1)[-1]);captures.append(set(review.units(snap)))
   return original(base,route,payload,*args,**kwargs)
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=mixed):self.wait(self.launch([self.chapters[0]]))
  with patch.object(review_provider,'api_call',side_effect=capture):result=self.wait(self.launch([self.chapters[0]]))
  self.assertEqual(result['state'],'completed');self.assertEqual(captures,[set(rejected)]*3)
  self.assertTrue(result['chapters'][0]['result']['reused_units'])
 def test_reuse_recovers_approved_candidate_before_apply(self):
  original=flow.apply_result
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model),patch.object(flow,'apply_result',side_effect=ValueError('中斷在採用前')):
   id=self.launch([self.chapters[0]]);self.assertEqual(self.wait(id)['state'],'paused')
  flow.action(self.store,id,'cancel');self.calls.clear()
  with patch.object(review_provider,'api_call',side_effect=AssertionError('不應再呼叫模型')):
   result=self.wait(self.launch([self.chapters[0]]))
  state=result['chapters'][0]['result']
  self.assertFalse(state['pending_units'])
  self.assertEqual(result['state'],'completed_with_issues' if state['pending_relationships'] else 'completed')
  self.assertEqual(self.calls,[])
  candidate=self.store.db.execute('SELECT candidate FROM review_findings WHERE candidate IS NOT NULL').fetchone()[0]
  self.assertIsNotNone(self.store.db.execute('SELECT id FROM units WHERE selected=?',(candidate,)).fetchone())
 def test_legacy_check_identity_reconstructed_only_from_saved_request(self):
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model),patch.object(flow,'apply_result',side_effect=ValueError('pause before apply')):
   run_id=self.launch([self.chapters[0]]);self.wait(run_id)
  run=dict(self.store.db.execute('SELECT * FROM book_pipelines WHERE id=?',(run_id,)).fetchone())
  row=dict(self.store.db.execute('SELECT * FROM pipeline_chapters WHERE run=?',(run_id,)).fetchone())
  audit=json.loads(row['audit'])
  for d in audit['decisions']:d.pop('target_hash',None)
  row['audit']=dumps(audit)
  with self.store.db:self.store.db.execute("UPDATE pipeline_checks SET data=? WHERE run=? AND stage='audit'",(row['audit'],run_id))
  decision=next(d for d in audit['decisions'] if d['id'].startswith('unit:'));unit_id=decision['id'][5:]
  saved=self.store.db.execute("SELECT r.snapshot FROM requests r JOIN pipeline_checks c ON c.request=r.id WHERE c.run=? AND c.stage='audit'",(run_id,)).fetchone()
  text=review.units(json.loads(saved[0]))[unit_id]['proposed_translation']
  self.assertTrue(flow.checked_target_matches(self.store,run,row,'audit',decision,unit_id,text))
  self.assertFalse(flow.checked_target_matches(self.store,run,row,'audit',decision,unit_id,text+' changed'))
  with self.store.db:self.store.db.execute("DELETE FROM pipeline_checks WHERE run=? AND stage='audit'",(run_id,))
  self.assertFalse(flow.checked_target_matches(self.store,run,row,'audit',decision,unit_id,text))
 def test_changed_revision_is_not_reused(self):
  import review_reuse
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):self.wait(self.launch([self.chapters[0]]))
  id=self.store.db.execute('SELECT id FROM units WHERE chapter=? ORDER BY ordinal',(self.chapters[0],)).fetchone()[0]
  u=self.store.unit(id);self.store.edit(id,'變更稿：'+u['source_text'],u['version'])
  run=flow.create(self.store,self.bid,self.profiles,[self.chapters[0]])
  with self.store.lock,self.store.db:reused=review_reuse.prepare(self.store,dict(self.store.db.execute('SELECT * FROM book_pipelines WHERE id=?',(run,)).fetchone()),self.chapters[0])
  self.assertNotIn(id,reused);self.assertTrue(reused)
 def test_retranslate_does_not_reuse_checks(self):
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):
   self.wait(self.launch([self.chapters[0]]));self.calls.clear();self.profiles['translation']['draft_policy']='retranslate'
   result=self.wait(self.launch([self.chapters[0]]))
  self.assertEqual(result['state'],'completed');self.assertEqual([s for s,_ in self.calls if s!='translate'],['understand','audit','recheck'])
 def test_glossary_change_invalidates_approval(self):
  import review_reuse
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):self.wait(self.launch([self.chapters[0]]))
  run={'id':'new-run','book':self.bid,'config':dumps(self.profiles)}
  with patch.object(self.store,'terms',return_value=[{'source':'new','target':'changed'}]):
   self.assertEqual(review_reuse.prepare(self.store,run,self.chapters[0]),{})
 def test_unrelated_term_change_does_not_call_models_again(self):
  import review_state
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):
   self.assertEqual(self.wait(self.launch([self.chapters[0]]))['state'],'completed')
   self.store.save_term(self.bid,{'source':'天外の未登場都市','target':'尚未登場的城市','kind':'術語','aliases':[],'note':''})
   self.calls.clear();result=self.wait(self.launch([self.chapters[0]]))
  self.assertEqual(result['state'],'completed',result.get('error'));self.assertEqual(self.calls,[])
  chapter=next(c for c in review_state.projection(self.store,self.bid)['chapters'] if c['id']==self.chapters[0])
  self.assertTrue(chapter['stage_complete'])
 def test_identical_term_revision_does_not_call_models_again(self):
  self.store.save_term(self.bid,{'source':'星霧の都','target':'星霧の都','kind':'術語','aliases':[],'note':''})
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):
   self.assertEqual(self.wait(self.launch([self.chapters[0]]))['state'],'completed')
   term=self.store.terms(self.bid)[0];self.store.save_term(self.bid,term)
   self.assertGreater(self.store.terms(self.bid)[0]['version'],term['version'])
   self.calls.clear();result=self.wait(self.launch([self.chapters[0]]))
  self.assertEqual(result['state'],'completed',result.get('error'));self.assertEqual(self.calls,[])
 def test_identical_selected_revision_does_not_call_models_again(self):
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):
   self.assertEqual(self.wait(self.launch([self.chapters[0]]))['state'],'completed')
   unit=next(u for u in self.store.units(self.bid)['items'] if u['chapter']==self.chapters[0])
   self.store.revision(unit,unit['translation'],'模型',select=True,expected=unit['version'])
   self.assertNotEqual(self.store.unit(unit['id'])['selected'],unit['selected'])
   self.calls.clear();result=self.wait(self.launch([self.chapters[0]]))
  self.assertEqual(result['state'],'completed',result.get('error'));self.assertEqual(self.calls,[])
 def test_reused_context_edit_blocks_apply(self):
  import review_reuse
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):self.wait(self.launch([self.chapters[0]]))
  run={'id':'new-run','book':self.bid,'config':dumps(self.profiles)}
  reused=review_reuse.prepare(self.store,run,self.chapters[0]);id=next(iter(reused))
  snap=review_reuse.scope(review.prepare(self.store,self.bid,[self.chapters[0]],80000,self.store.terms(self.bid),mode='combined'),reused)
  u=self.store.unit(id);self.store.edit(id,'人工修改',u['version'])
  with self.assertRaises(Conflict):review.verify(self.store,snap)
 def test_retranslate_replaces_machine_draft_and_review_reads_new_version(self):
  us=[u for u in self.store.units(self.bid)['items'] if u['chapter'] in self.chapters]
  for u in us:
   self.store.edit(u['id'],'舊稿：'+u['source_text'],u['version'])
  with self.store.db:self.store.db.execute('UPDATE units SET locked=0 WHERE book=?',(self.bid,))
  old={u['id']:self.store.unit(u['id'])['selected'] for u in us}
  self.profiles['translation']['draft_policy']='retranslate'
  original=self.model
  def check_new(base,route,payload,*args,**kwargs):
   snap=json.loads(payload['messages'][-1]['content'].rsplit('\n',1)[-1])
   if not snap.get('check_stage'):
    self.assertTrue(all(u['editable_translation'].startswith('初稿：') for u in review.units(snap).values()))
   return original(base,route,payload,*args,**kwargs)
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=check_new):
   result=self.wait(self.launch())
  self.assertEqual(result['state'],'completed')
  self.assertEqual(len([c for c in self.calls if c[0]=='translate']),len(us))
  for id,rev in old.items():
   self.assertIsNotNone(self.store.db.execute('select id from revisions where id=?',(rev,)).fetchone())
   self.assertNotEqual(self.store.unit(id)['selected'],rev)
 def test_retranslation_retry_does_not_regenerate_saved_units(self):
  self.profiles['translation']['draft_policy']='retranslate'
  completed=[];failed=[False]
  def flaky(config,snap):
   if len(completed)==1 and not failed[0]:failed[0]=True;raise ValueError('測試中途失敗')
   result=self.initial(config,snap);completed.append(snap['unit_id']);return result
  with patch.object(server,'translate_api',side_effect=flaky),patch.object(review_provider,'api_call',side_effect=self.model):
   id=self.launch();self.assertEqual(self.wait(id)['state'],'paused')
   flow.launch(self.store,id,self.profiles,server.pipeline_execute)
   self.assertEqual(self.wait(id)['state'],'completed')
  self.assertEqual(len(completed),len(set(completed)))
 def test_draft_plan_counts_and_protects_human_work(self):
  import translation_plan
  ids=[u['id'] for u in self.store.units(self.bid)['items']][:3]
  for id in ids[:2]:
   u=self.store.unit(id);self.store.edit(id,u['source_text'],u['version'])
  with self.store.db:self.store.db.execute('update units set locked=0 where id=?',(ids[0],))
  reused=translation_plan.plan(self.store,ids,{'draft_policy':'reuse'})
  self.assertEqual(reused,{'translate':[ids[2]],'reuse':[ids[0]],'protected':[ids[1]]})
  fresh=translation_plan.plan(self.store,ids,{'draft_policy':'retranslate'})
  self.assertEqual(fresh,{'translate':[ids[0],ids[2]],'reuse':[],'protected':[ids[1]]})
 def test_two_chapters_all_four_stages_and_automatic_adoption(self):
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):
   id=self.launch();result=self.wait(id)
  self.assertEqual(result['state'],'completed');self.assertEqual([s for s,_ in self.calls if s!='translate'],['understand','audit','recheck']*2)
  self.assertTrue(all(c['result']['applied'] for c in result['chapters']))
  self.assertEqual(self.store.db.execute('select count(*) from terms').fetchone()[0],0)
  self.assertEqual(self.store.db.execute('select count(*) from pipeline_checks').fetchone()[0],4)
  self.assertEqual(self.store.db.execute('select count(*) from pipeline_stage_times').fetchone()[0],8)
  self.assertTrue(flow.memory(self.store,self.bid));self.assertTrue(all(u['seconds'] is not None for u in result['usage']))
 def test_failure_resumes_without_retranslating_saved_units(self):
  count=[0]
  def flaky(config,snap):
   count[0]+=1
   if count[0]==2:raise ValueError('測試網路失敗')
   return self.initial(config,snap)
  with patch.object(server,'translate_api',side_effect=flaky),patch.object(review_provider,'api_call',side_effect=self.model):
   id=self.launch([self.chapters[0]]);r=self.wait(id);self.assertEqual(r['state'],'paused')
   saved=self.store.rows('select unit,count(*) n from revisions group by unit');self.assertEqual(len(saved),1)
   flow.launch(self.store,id,self.profiles,server.pipeline_execute);r=self.wait(id)
  self.assertEqual(r['state'],'completed');first=saved[0]['unit'];self.assertEqual(sum(unit==first for stage,unit in self.calls if stage=='translate'),1)
 def test_pause_after_phase_then_resume_without_duplicate_long_review(self):
  reached=threading.Event();release=threading.Event()
  def execute(run,row,profiles):
   out=server.pipeline_execute(run,row,profiles)
   if row['stage']=='understand':reached.set();release.wait(10)
   return out
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):
   id=flow.create(self.store,self.bid,self.profiles,[self.chapters[0]]);flow.launch(self.store,id,self.profiles,execute)
   self.assertTrue(reached.wait(10));flow.action(self.store,id,'pause');release.set();r=self.wait(id)
   self.assertEqual(r['state'],'paused');self.assertEqual(r['chapters'][0]['stage'],'audit')
   flow.launch(self.store,id,self.profiles,server.pipeline_execute);r=self.wait(id)
  self.assertEqual(r['state'],'completed');self.assertEqual(sum(s=='understand' for s,_ in self.calls),1)
 def test_runtime_blocks_resume_cancel_and_skip_until_stage_finishes(self):
  reached=threading.Event();release=threading.Event()
  def execute(run,row,profiles):
   out=server.pipeline_execute(run,row,profiles)
   if row['stage']=='understand':reached.set();release.wait(10)
   return out
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):
   id=flow.create(self.store,self.bid,self.profiles,[self.chapters[0]]);flow.launch(self.store,id,self.profiles,execute)
   try:
    self.assertTrue(reached.wait(10))
    flow.action(self.store,id,'pause')
    for _ in range(3):
     snapshot=flow.snapshot(self.store,self.bid)[0]
     self.assertEqual(snapshot['state'],'pausing');self.assertTrue(snapshot['worker_active']);self.assertFalse(snapshot['can_resume'])
    with self.assertRaises(Conflict):flow.action(self.store,id,'cancel')
    with self.assertRaises(Conflict):flow.action(self.store,id,'skip')
    with self.store.lock,self.store.db:self.store.db.execute("UPDATE book_pipelines SET error='old failure' WHERE id=?",(id,))
   finally:release.set()
   result=self.wait(id);self.assertEqual(result['state'],'paused');self.assertTrue(result['can_resume']);self.assertIsNone(result['error'])
   flow.launch(self.store,id,self.profiles,server.pipeline_execute);result=self.wait(id)
  self.assertIsNone(result['error']);self.assertFalse(result['can_resume']);self.assertEqual(sum(s=='understand' for s,_ in self.calls),1)
 def test_recheck_rejection_keeps_draft_and_continues_next_chapter(self):
  self.reject_units=True;self.uncertain_entities=True
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):r=self.wait(self.launch())
  self.assertEqual(r['state'],'completed_with_issues');self.assertTrue(all(c['stage']=='done' for c in r['chapters']))
  self.assertTrue(all(not c['result']['applied'] for c in r['chapters']))
  self.assertTrue(all(c['result']['pending_units'] for c in r['chapters']))
  self.assertTrue(all(not m['graph']['entities'] for m in flow.memory(self.store,self.bid)))
 def test_machine_memory_invalidated_by_human_edit(self):
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):self.wait(self.launch([self.chapters[0]]))
  self.assertTrue(flow.memory(self.store,self.bid));id=self.store.db.execute('select id from units where chapter=? order by ordinal',(self.chapters[0],)).fetchone()[0];u=self.store.unit(id)
  self.store.edit(id,'人工：'+u['source_text'],u['version']);self.assertFalse(flow.memory(self.store,self.bid))
 def test_recover_and_secret_not_persisted(self):
  profiles=json.loads(dumps(self.profiles));profiles['translation']['api_key']='not-for-disk'
  id=flow.create(self.store,self.bid,profiles,self.chapters)
  with self.store.db:self.store.db.execute("update book_pipelines set state='running' where id=?",(id,))
  flow.recover(self.store);r=flow.snapshot(self.store,self.bid)[0];self.assertEqual(r['state'],'paused');self.assertNotIn('not-for-disk',dumps(r))
 def test_missing_or_fabricated_audit_decisions_rejected(self):
  snap={'check_items':[{'id':'unit:a'}],'_sources':{'a':{'text':'原文'}}}
  for v in ({'decisions':[]},{'decisions':[{'id':'unit:a','verdict':'approved','reason':'判斷','evidence':{'unit_id':'a','quote':'假造'}}]}):
   with self.assertRaises(ValueError):flow.parse_check(snap,v)

 def test_human_locked_revision_is_preserved(self):
  unit=self.store.rows('select id from units where chapter=? order by ordinal',(self.chapters[0],))[0]['id']
  u=self.store.unit(unit);text='初稿：'+u['source_text'];self.store.edit(unit,text,u['version']);selected=self.store.unit(unit)['selected']
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):r=self.wait(self.launch([self.chapters[0]]))
  self.assertEqual(self.store.unit(unit)['selected'],selected);self.assertIn(unit,r['chapters'][0]['result']['locked'])
  self.assertFalse(any(s=='translate' and id==unit for s,id in self.calls))

 def test_edit_after_review_does_not_get_overwritten_and_next_chapter_runs(self):
  changed=[]
  def execute(run,row,profiles):
   out=server.pipeline_execute(run,row,profiles)
   if row['stage']=='understand' and not changed:
    u=self.store.unit(self.store.rows('select id from units where chapter=? order by ordinal',(row['chapter'],))[0]['id'])
    self.store.edit(u['id'],'人工修改：'+u['source_text'],u['version']);changed.append(self.store.unit(u['id']))
   return out
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):
   id=flow.create(self.store,self.bid,self.profiles,self.chapters);flow.launch(self.store,id,self.profiles,execute);r=self.wait(id)
  self.assertEqual(r['chapters'][0]['state'],'needs_attention');self.assertEqual(r['chapters'][1]['state'],'completed')
  self.assertEqual(self.store.unit(changed[0]['id'])['selected'],changed[0]['selected'])

 def test_restart_after_completed_job_before_checkpoint_reuses_result(self):
  once=[True]
  def execute(run,row,profiles):
   out=server.pipeline_execute(run,row,profiles)
   if row['stage']=='understand' and once[0]:once[0]=False;raise RuntimeError('模擬階段完成後中斷')
   return out
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):
   id=flow.create(self.store,self.bid,self.profiles,[self.chapters[0]]);flow.launch(self.store,id,self.profiles,execute);r=self.wait(id)
   self.assertEqual(r['state'],'paused');self.store.db.close();self.store=Store(self.tmp.name);server.store=self.store;flow.recover(self.store)
   flow.launch(self.store,id,self.profiles,server.pipeline_execute);r=self.wait(id)
  self.assertEqual(r['state'],'completed');self.assertEqual(sum(s=='understand' for s,_ in self.calls),1)

 def test_active_run_blocks_other_jobs_and_completed_run_cannot_reopen(self):
  id=flow.create(self.store,self.bid,self.profiles,[self.chapters[0]])
  with self.store.db:self.store.db.execute("update book_pipelines set state='running' where id=?",(id,))
  with self.assertRaises(Conflict):flow.block_manual(self.store,self.bid)
  with self.store.db:self.store.db.execute("update book_pipelines set state='completed' where id=?",(id,))
  for action in ('pause','cancel','skip'):
   with self.assertRaises(Conflict):flow.action(self.store,id,action)

 def test_mcp_audit_requires_all_pages_before_acceptance(self):
  checked=[]
  def execute(run,row,profiles):
   out=server.pipeline_execute(run,row,profiles)
   if row['stage']=='audit':
    request=self.store.db.execute("select r.* from requests r join jobs j on j.id=r.job where json_extract(j.config,'$._pipeline_stage')='audit'").fetchone()
    snap=json.loads(request['snapshot'])
    # Stored checks include server-owned target hashes; model wire output does not.
    wire={'decisions':[{k:v for k,v in d.items() if k!='target_hash'} for d in out['decisions']]};text=dumps(wire)
    with self.assertRaisesRegex(ValueError,'讀完'):review.parse(self.store,request['id'],snap,text,require_pages=True)
    for n in range(len(review.pages(snap))):review.page(self.store,request['id'],snap,n)
    self.assertEqual(review.parse(self.store,request['id'],snap,text,require_pages=True),wire);checked.append(True)
   return out
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):
   id=flow.create(self.store,self.bid,self.profiles,[self.chapters[0]]);flow.launch(self.store,id,self.profiles,execute);r=self.wait(id)
  self.assertTrue(checked);self.assertEqual(r['state'],'completed')

if __name__=='__main__':unittest.main()
