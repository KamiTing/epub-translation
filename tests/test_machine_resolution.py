import json,unittest
from unittest.mock import patch
import test_book_pipeline as fixtures
from test_book_pipeline import server,review_provider,flow,review
import review_state,workflow_policy,finalization,machine_resolution
from store import dumps,Conflict

def answer_issues(ctx, value):
 if ctx.get('obligations'):
  value['issue_verdicts']=[dict(issue_id=i['issue_id'],verdict=value['verdict'],source_quote=i['quote'],
     translation_quote=i['translation'][:60],reason='逐項測試') for i in ctx['obligations']]
 return value

class MachineResolutionTests(unittest.TestCase):
 setUp=fixtures.PipelineTests.setUp
 tearDown=fixtures.PipelineTests.tearDown
 initial=fixtures.PipelineTests.initial
 launch=fixtures.PipelineTests.launch
 wait=fixtures.PipelineTests.wait
 def configure(self,decision='repair',verdict='approved'):
  self.profiles['workflow']={'review_mode':'machine'}
  self.profiles['audit']={'backend':'chat','model':'judge'}
  self.reject_units=True;self.decision=decision;self.verdict=verdict;self.steps=[];self.bad_patch=False;self.pause_on=None
 def model(self,base,route,payload,*args,**kwargs):
  snap=json.loads(payload['messages'][-1]['content'].rsplit('\n',1)[-1]);phase=snap.get('resolution_phase')
  if not phase:
   response=fixtures.PipelineTests.model(self,base,route,payload,*args,**kwargs)
   message=response['choices'][0]['message']
   value=json.loads(message['content'])
   if 'patches' in value and self.decision in ('keep','repair'):
    value['patches']=[]  # A competing patch to the same prefix is a separate conflict case.
   if value.get('patches') and self.decision=='defer':
    value['patches'][0]['after']='局修：'  # A retry confirms the archived fix.
   for item in value.get('decisions',[]):
    if item['id'].startswith('unit:'):
     quote=item['evidence']['quote'].split('\n')[0]
     item['evidence'].update(quote=quote,start_cp=0)
   message['content']=dumps(value)
   return response
  ctx=snap['resolution_context'];drafts=review.units(snap)
  self.steps.append((phase,ctx.get('unit_id'),payload['model']))
  if phase!='graph':e={'unit_id':ctx['unit_id'],'quote':drafts[ctx['unit_id']]['source_text'][:8]}
  if phase=='judge':
   value={'decision':self.decision,'reason':'測試分歧判斷','evidence':e,'spans':[{'before':'初稿：','instruction':'修正測試前綴'}] if self.decision=='repair' else []}
  elif phase=='repair':value={'replacements':[{'before':'不存在的片段' if self.bad_patch else s['before'],'after':'局修：'} for s in ctx['spans']]}
  elif phase=='verify':value=answer_issues(ctx,{'verdict':self.verdict,'reason':'測試局部驗證','evidence':e})
  else:
   self.assertFalse(drafts)
   value={'decisions':[{'id':i['id'],'target_version':i['target_version'],'verdict':'uncertain','reason':'證據不足',
                        'citation_id':ctx['proofs'][i['proof_ids'][0]]['support'][0]} for i in ctx['graph_items']]}
  if self.pause_on==phase:
   self.pause_on=None;run=self.store.db.execute("SELECT id FROM book_pipelines WHERE state='running'").fetchone()
   flow.action(self.store,run['id'],'pause')
  return {'choices':[{'message':{'content':dumps(value)}}],'usage':{'prompt_tokens':40,'completion_tokens':20}}
 def run_one(self):
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):return self.wait(self.launch([self.chapters[0]]))
 def test_legacy_projects_stay_human(self):
  self.assertEqual(workflow_policy.normalize()['review_mode'],'human')
  self.assertEqual(workflow_policy.normalize({'adoption':'automatic'})['review_mode'],'human')
 def test_occurrence_review_accepts_pronoun_and_reuses_exact_result(self):
  self.configure('candidate');self.reject_units=False
  # Keep this a small contract/reuse test; large name tables are covered by the
  # separate context-budget work, not by raising this model's configured limit.
  self.bid=self.store.import_book(fixtures.fixture(long=False),'ja','source')
  self.chapters=[c['id'] for c in fixtures.understanding.chapter_index(self.store,self.bid) if c['title'] in ('出発','真相')]
  self.store.save_term(self.bid,{'kind':'人物','source':'春人','target':'春人'})
  original_model=self.model;target_id=[]
  before='春人從星霧之都出發了。賢者雷是春人的師父。'
  after='春人離開星霧之都。賢者雷是他的師父。'
  def model(base,route,payload,*args,**kwargs):
   snap=json.loads(payload['messages'][-1]['content'].rsplit('\n',1)[-1])
   response=original_model(base,route,payload,*args,**kwargs);value=json.loads(response['choices'][0]['message']['content'])
   if not snap.get('resolution_phase') and snap.get('check_stage','understand')=='understand':
    unit=next(u for u in review.units(snap).values() if before in u['editable_translation']);target_id.append(unit['unit_id'])
    value['patches'].append({'unit_id':unit['unit_id'],'before':before,'after':after,'reason':'測試有依據的代名詞','evidence':unit['source_text']})
   elif snap.get('resolution_phase')=='verify' and snap['resolution_context'].get('name_alignment'):
    ctx=snap['resolution_context'];text=ctx['proposed_translation'];mentions=ctx['name_alignment']['mentions']
    value['name_alignments']={'mentions':[
      {'mention_id':mentions[0]['id'],'kind':'translated','start_cp':text.index('春人'),'end_cp':text.index('春人')+2,'quote':'春人','reason':'保留第一次人物稱呼'},
      {'mention_id':mentions[1]['id'],'kind':'pronominal','start_cp':text.index('他'),'end_cp':text.index('他')+1,'quote':'他','reason':'同句師徒關係仍明確指向春人'}],'extras':[]}
   response['choices'][0]['message']['content']=dumps(value);return response
  self.model=model
  result=self.run_one();self.assertEqual(result['state'],'completed',result.get('error'))
  u=self.store.unit(target_id[0]);text=self.store.db.execute('SELECT text FROM revisions WHERE id=?',(u['selected'],)).fetchone()[0]
  self.assertIn(after,text)
  import name_consistency
  self.assertEqual(name_consistency.check(self.store,u,text),[])
  self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM name_alignment_reviews WHERE state='approved'").fetchone()[0],1)
  self.calls.clear();self.steps.clear();result=self.run_one()
  self.assertEqual(result['state'],'completed',result.get('error'))
  self.assertEqual(self.calls,[]);self.assertEqual(self.steps,[])
 def test_repair_is_bounded_verified_and_applied_without_human_finalization(self):
  self.configure();result=self.run_one()
  self.assertEqual(result['state'],'completed',result.get('error'))
  units=self.store.units(self.bid,self.chapters[0])['items']
  for u in units:
   text=self.store.db.execute('SELECT text FROM revisions WHERE id=?',(u['selected'],)).fetchone()[0]
   self.assertEqual(text,'局修：'+fixtures.fixture_translation(u['source_text']));self.assertEqual(finalization.status(self.store,u)['state'],'none')
  self.assertEqual(len(self.steps),4*len(units))
  self.assertTrue(all(model==('long' if phase=='repair' else 'judge') for phase,_,model in self.steps if phase!='verify'))
  self.assertEqual({model for phase,_,model in self.steps if phase=='verify'},{'long','judge'})
  self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM human_decisions').fetchone()[0],0)
  import native_review
  def rows():
   return native_review.handle(self.store,self.bid,dict(chapter=self.chapters[0]))['rows']
  checked=rows()
  for row in checked:
   self.assertEqual((row['audit'],row['recheck']),('approved','approved'))
   self.assertTrue(row['checked'])
   verified=[h for h in row['history'] if h.get('kind')=='repair']
   self.assertEqual({h['stage'] for h in verified},{'audit','recheck'})
   self.assertTrue(all(h['after']==row['before'] and h['before']!=h['after'] for h in verified))
   self.assertTrue(any(h.get('verdict')=='rejected' for h in row['history']))
  original=checked[0]
  with self.store.db:
   self.store.db.execute("""UPDATE requests SET receipt=json_set(receipt,'$.local_decision','stale')
    WHERE job IN (SELECT s.job FROM machine_resolution_steps s JOIN machine_resolution_attempts a ON s.attempt=a.id
     WHERE a.unit=? AND s.step='verify_recheck1')""",(original['unit'],))
  stale=rows()[0]
  self.assertFalse(stale['checked'])
  self.assertEqual(stale['selected'],original['selected'])
  self.assertFalse(any(h.get('kind')=='repair' and h['stage']=='recheck' for h in stale['history']))
 def test_defer_is_nonblocking_warning_and_not_called_again(self):
  self.configure('defer');result=self.run_one()
  self.assertEqual(result['state'],'completed_with_warnings',result.get('error'))
  view=review_state.projection(self.store,self.bid)
  self.assertTrue(view['machine_warnings']);self.assertFalse(view['pending'])
  self.steps.clear();self.calls.clear();self.run_one()
  self.assertEqual(self.steps,[]);self.assertEqual(self.calls,[])
 def test_explicit_retry_only_calls_resolution(self):
  self.configure('defer');self.run_one();self.steps.clear();self.calls.clear()
  self.profiles['workflow']['retry_unresolved']=True
  result=self.run_one()
  self.assertEqual(result['state'],'completed_with_warnings');self.assertTrue(self.steps)
  self.assertFalse(any(s in ('understand','audit','recheck') for s,_ in self.calls))
 def test_bad_patch_cannot_escape_or_loop(self):
  self.configure();self.bad_patch=True;result=self.run_one()
  self.assertEqual(result['state'],'completed_with_warnings',result.get('error'))
  for u in self.store.units(self.bid,self.chapters[0])['items']:
   self.assertEqual(self.store.db.execute('SELECT text FROM revisions WHERE id=?',(u['selected'],)).fetchone()[0],'初稿：'+fixtures.fixture_translation(u['source_text']))
  self.assertFalse(any(p=='verify' for p,_,_ in self.steps))
 def test_verification_failure_has_fixed_budget(self):
  self.configure(verdict='rejected');self.profiles['workflow']['max_repair_rounds']=2
  result=self.run_one();self.assertEqual(result['state'],'completed_with_warnings')
  count=len(self.store.units(self.bid,self.chapters[0])['items'])
  self.assertEqual(len(self.steps),count*6)
 def test_pause_and_resume_reuses_saved_judgment(self):
  self.configure();self.pause_on='judge'
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):
   run=self.launch([self.chapters[0]]);result=self.wait(run)
   self.assertEqual(result['state'],'paused');self.assertEqual(result['chapters'][0]['stage'],'resolve')
   first=self.steps[0][1];flow.launch(self.store,run,self.profiles,server.pipeline_execute);result=self.wait(run)
  self.assertEqual(result['state'],'completed',result.get('error'))
  self.assertEqual(sum(p=='judge' and unit==first for p,unit,_ in self.steps),1)
 def test_human_to_machine_reuses_rejected_analysis(self):
  self.configure('keep');self.profiles['workflow']={'review_mode':'human'};self.run_one();self.steps.clear();self.calls.clear()
  self.profiles['workflow']={'review_mode':'machine'};result=self.run_one()
  self.assertEqual(result['state'],'completed',result.get('error'));self.assertTrue(self.steps)
  self.assertEqual(self.calls,[])
 def test_machine_to_manual_all_only_requests_confirmation(self):
  self.configure();self.run_one();self.steps.clear();self.calls.clear()
  self.profiles['workflow']={'review_mode':'human','adoption':'manual','manual_scope':'all_units'}
  result=self.run_one()
  self.assertEqual(result['state'],'completed_with_issues',result.get('error'))
  self.assertTrue(result['chapters'][0]['result']['pending_units']);self.assertEqual(self.steps,[]);self.assertEqual(self.calls,[])
 def test_finalized_drafts_never_dispatched_in_either_mode(self):
  self.configure();self.run_one()
  for u in self.store.units(self.bid,self.chapters[0])['items']:
   review_state.verify_unit(self.store,u['id'],{'basis':review_state.projection(self.store,self.bid)['_unit_basis'][u['id']]})
  for policy in ('reuse','reunderstand','retranslate'):
   self.profiles['translation']['draft_policy']=policy;self.steps.clear();self.calls.clear();result=self.run_one()
   self.assertEqual(self.calls,[]);self.assertEqual(self.steps,[]);self.assertEqual(result['chapters'][0]['stage'],'done')
 def test_paused_policy_change_has_preview_and_does_not_call_models(self):
  self.configure('keep');self.profiles['workflow']={'review_mode':'human'}
  def execute(run,row,profiles):
   value=server.pipeline_execute(run,row,profiles)
   if row['stage']=='recheck':flow.action(self.store,run['id'],'pause')
   return value
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):
   run=flow.create(self.store,self.bid,self.profiles,[self.chapters[0]]);flow.launch(self.store,run,self.profiles,execute);self.assertEqual(self.wait(run)['state'],'paused')
   policy=workflow_policy.normalize({'review_mode':'machine'})
   before=self.store.db.total_changes;preview=flow.change_policy(self.store,run,{'workflow':policy});self.assertEqual(before,self.store.db.total_changes)
   with self.assertRaises(Conflict):flow.change_policy(self.store,run,{'workflow':policy,'preview_revision':'wrong'},True)
   flow.change_policy(self.store,run,{'workflow':policy,'preview_revision':preview['preview_revision']},True)
   self.calls.clear();self.steps.clear();new=json.loads(self.store.db.execute('SELECT config FROM book_pipelines WHERE id=?',(run,)).fetchone()[0]);flow.launch(self.store,run,new,server.pipeline_execute);result=self.wait(run)
  self.assertEqual(result['state'],'completed',result.get('error'));self.assertEqual(self.calls,[]);self.assertTrue(self.steps)
 def policy_resume(self,old,new,phase,decision='repair',retry=False):
  self.configure(decision,verdict='rejected')
  self.profiles['workflow']['max_repair_rounds']=old
  self.pause_on=phase
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):
   run=self.launch([self.chapters[0]])
   initial=self.wait(run)
   self.assertEqual(initial['state'],'paused',initial.get('error'))
   first=self.steps[0][1]
   policy=dict(self.profiles['workflow'],max_repair_rounds=new,retry_unresolved=retry)
   preview=flow.change_policy(self.store,run,{'workflow':policy})
   import desktop_workflow
   before=self.store.db.total_changes
   decision=desktop_workflow.decide(self.store,self.bid,dict(run=run,
       repair_options=dict(max_repair_rounds=new,retry_unresolved=retry)))
   self.assertEqual(self.store.db.total_changes,before)
   self.assertEqual(decision['preview'],preview)
   self.assertFalse(decision['actions']['resume']['enabled'])
   self.assertTrue(decision['actions']['change_policy']['enabled'])
   flow.change_policy(self.store,run,{'workflow':policy,'preview_revision':preview['preview_revision']},True)
   self.calls.clear()
   cfg=json.loads(self.store.db.execute('SELECT config FROM book_pipelines WHERE id=?',(run,)).fetchone()[0])
   flow.launch(self.store,run,cfg,server.pipeline_execute)
   report=self.wait(run)
   self.assertEqual(report['state'],'completed_with_warnings',report.get('error'))
   self.assertFalse(self.calls)
   return [p for p,unit,_ in self.steps if unit==first],preview,report

 def test_resume_lower_limit(self):
  steps,_,_=self.policy_resume(2,1,'judge')
  self.assertEqual(steps,['judge','repair','verify'])

 def test_resume_raise_limit(self):
  steps,_,_=self.policy_resume(1,2,'judge')
  self.assertEqual(steps,['judge','repair','verify']*2)

 def test_resume_retry_completed_warning(self):
  steps,_,_=self.policy_resume(1,1,'judge','defer',True)
  self.assertEqual(steps,['judge','judge'])

 def test_saved_retry_keeps_old_seals_and_resumes_once_after_restart(self):
  self.configure('defer')
  self.pause_on='judge'
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):
   run=self.launch([self.chapters[0]])
   self.assertEqual(self.wait(run)['state'],'paused')
   unit=self.steps[0][1]
   cfg=dict(self.profiles['workflow'],retry_unresolved=True)
   def save():
    preview=flow.change_policy(self.store,run,dict(workflow=cfg))
    body=dict(workflow=cfg,preview_revision=preview['preview_revision'])
    result=flow.change_policy(self.store,run,body,True)
    with self.assertRaises(Conflict):flow.change_policy(self.store,run,body,True)
    return result['chapters'][0]['repairs'][0]
   self.assertEqual(save()['action'],'retry')
   self.assertEqual(save()['action'],'continue')
   self.store.db.close()
   self.store=server.store=fixtures.Store(self.tmp.name)
   flow.recover(self.store)
   self.decision='repair'
   profiles=json.loads(self.store.db.execute('SELECT config FROM book_pipelines WHERE id=?',(run,)).fetchone()[0])
   self.calls.clear()
   flow.launch(self.store,run,profiles,server.pipeline_execute)
   report=self.wait(run)
   self.assertEqual(report['state'],'completed',report.get('error'))
   self.assertEqual(self.calls,[])
   self.assertEqual([p for p,k,_ in self.steps if k==unit],['judge','judge','repair','verify','verify'])
   record=next(r for r in machine_resolution.details(self.store,run,self.chapters[0]) if r['unit_id']==unit)
   self.assertEqual(record['generation'],1)
   self.assertEqual(record['history'][0]['result']['status'],'warning')
   self.assertEqual([s['step'] for s in record['steps']],['judge1','g1/judge1','g1/repair1','g1/verify1','g1/verify_recheck1'])

 def test_completed_chapter_extension_survives_two_saves_while_next_is_paused(self):
  self.configure('repair',verdict='rejected')
  first,second=self.chapters
  keys=[u['id'] for u in self.store.units(self.bid,first)['items']][:2]
  self.profiles['unit_scope']={str(first):dict(units=keys,pieces={})}
  def pause_on_next(cfg,snap,*args,**kw):
   if self.store.unit(snap['unit_id'])['chapter']==second:
    flow.action(self.store,cfg['_pipeline_id'],'pause')
   return self.initial(cfg,snap,*args,**kw)
  with patch.object(server,'translate_api',side_effect=pause_on_next),patch.object(review_provider,'api_call',side_effect=self.model):
   run=self.launch(self.chapters)
   self.assertEqual(self.wait(run)['state'],'paused')
   self.assertEqual([step for step,k,_ in self.steps if k==keys[1]],['judge','repair','verify'])
   review_state.verify_unit(self.store,keys[0],dict(basis=review_state.projection(self.store,self.bid)['_unit_basis'][keys[0]]))
   selected=self.store.unit(keys[0])['selected']
   policy=dict(review_mode='machine',max_repair_rounds=2)
   for action in ('extend','continue'):
    body=dict(workflow=policy)
    info=flow.change_policy(self.store,run,body)
    affected=info['chapters'][0]
    self.assertEqual(affected['processing_units'],1)
    self.assertEqual([(r['unit'],r['action'],r['remaining']) for r in affected['repairs']],[(keys[1],action,1)])
    flow.change_policy(self.store,run,dict(body,preview_revision=info['preview_revision']),True)
   cfg=json.loads(self.store.db.execute('SELECT config FROM book_pipelines WHERE id=?',(run,)).fetchone()[0])
   self.steps.clear();self.verdict='approved'
   flow.launch(self.store,run,cfg,server.pipeline_execute)
   report=self.wait(run)
   self.assertEqual(report['state'],'completed',report['error'])
   self.assertEqual(self.store.unit(keys[0])['selected'],selected)
   self.assertEqual([k for _,k,_ in self.steps if k in keys],[keys[1]]*4)
   self.assertEqual([step for step,k,_ in self.steps if k==keys[1]],['judge','repair','verify','verify'])

 def test_policy_change_cannot_bypass_unknown_dispatch(self):
  import dispatch_state
  self.configure('defer')
  self.pause_on='judge'
  report=self.run_one()
  self.assertEqual(report['state'],'paused')
  run=report['id']
  body={'workflow':dict(self.profiles['workflow'],retry_unresolved=True)}
  body['preview_revision']=flow.change_policy(self.store,run,body)['preview_revision']
  dispatch_state.setup(self.store)
  with self.store.db:
   rid=self.store.db.execute("SELECT r.id FROM requests r JOIN machine_resolution_steps s ON r.job=s.job LIMIT 1").fetchone()[0]
   self.store.db.execute('UPDATE requests SET receipt=NULL WHERE id=?',(rid,))
   self.store.db.execute("INSERT INTO request_dispatches VALUES('unknown',?,'started',1,1)",(rid,))
  with self.assertRaisesRegex(Conflict,'未知'):flow.change_policy(self.store,run,body,True)
  self.assertFalse(self.store.db.execute("SELECT id FROM pipeline_policy_changes WHERE run=?",(run,)).fetchall())

 def test_source_and_term_changes_invalidate_machine_evidence(self):
  self.configure('keep');self.run_one();policy=workflow_policy.normalize({'review_mode':'machine'})
  evidence=machine_resolution.evidence(self.store,self.bid,self.chapters[0],policy);self.assertTrue(evidence)
  self.store.save_term(self.bid,{'kind':'人物','source':'春人','target':'晴人'})
  remaining=machine_resolution.evidence(self.store,self.bid,self.chapters[0],policy)
  self.assertLess(len(remaining),len(evidence))
 def test_completed_repairs_are_reused_without_any_model_calls(self):
  self.configure();self.run_one();self.calls.clear();self.steps.clear();result=self.run_one()
  self.assertEqual(result['state'],'completed');self.assertEqual(self.calls,[]);self.assertEqual(self.steps,[])
 def test_unresolved_graph_remains_unknown_without_blocking_next_chapter(self):
  self.configure('keep');self.uncertain_entities=True
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):result=self.wait(self.launch())
  self.assertTrue(all(c['stage']=='done' for c in result['chapters']))
  self.assertTrue(any(p=='graph' for p,_,_ in self.steps))
  self.assertTrue(result['chapters'][0]['result']['pending_relationships'])
  self.assertFalse(result['chapters'][0]['result']['machine_reviewed_graph']['entities'])
 def test_finalize_during_machine_reply_never_changes_final_draft(self):
  self.configure();original=self.model;settled=[]
  def model(*args,**kwargs):
   result=original(*args,**kwargs)
   if self.steps and self.steps[-1][0]=='judge' and not settled:
    id=self.steps[-1][1]
    # Simulate a decision committed by another process after request dispatch.
    with patch.object(flow,'block_manual'):
     review_state.verify_unit(self.store,id,{'basis':review_state.projection(self.store,self.bid)['_unit_basis'][id]})
    settled.append((id,self.store.unit(id)['selected']))
   return result
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=model):result=self.wait(self.launch([self.chapters[0]]))
  self.assertTrue(settled);id,selected=settled[0]
  self.assertEqual(self.store.unit(id)['selected'],selected);self.assertEqual(finalization.status(self.store,self.store.unit(id))['state'],'finalized')
 def test_changes_only_does_not_require_unchanged_machine_draft(self):
  self.configure('keep');self.run_one();self.steps.clear();self.calls.clear()
  self.profiles['workflow']={'review_mode':'human','adoption':'manual','manual_scope':'changes_and_issues'}
  result=self.run_one()
  self.assertFalse(result['chapters'][0]['result']['pending_units']);self.assertEqual(self.steps,[]);self.assertEqual(self.calls,[])
 def test_changes_only_requires_actual_machine_edits(self):
  self.configure();self.run_one();self.steps.clear();self.calls.clear()
  self.profiles['workflow']={'review_mode':'human','adoption':'manual','manual_scope':'changes_and_issues'}
  result=self.run_one()
  self.assertTrue(result['chapters'][0]['result']['pending_units']);self.assertEqual(self.steps,[]);self.assertEqual(self.calls,[])
 def test_no_check_mode_never_calls_hidden_resolution_models(self):
  self.configure();self.profiles['workflow'].update(audit=False,recheck=False);self.profiles['audit']={}
  flow.validate_profiles(self.profiles,'ja')
  result=self.run_one()
  self.assertNotEqual(result['state'],'paused',result.get('error'))
  self.assertEqual(self.steps,[])
  self.assertFalse(any(stage in ('audit','recheck') for stage,_ in self.calls))
 def test_recheck_only_resolution_uses_no_disabled_audit_profile(self):
  self.configure();self.profiles['workflow'].update(audit=False,recheck=True);self.profiles['audit']={}
  result=self.run_one()
  self.assertEqual(result['state'],'completed',result.get('error'))
  self.assertTrue(self.steps)
  self.assertTrue(all(model=='long' for _,_,model in self.steps))
 def test_audit_only_resolution_does_not_invoke_recheck(self):
  self.configure();self.profiles['workflow'].update(audit=True,recheck=False)
  result=self.run_one()
  self.assertEqual(result['state'],'completed',result.get('error'))
  self.assertTrue(all(model=='judge' for phase,_,model in self.steps if phase=='verify'))
  self.assertFalse(any(stage=='recheck' for stage,_ in self.calls))
 def test_repaired_candidate_rejected_by_recheck_is_not_applied(self):
  self.configure()
  def model(base,route,payload,*args,**kwargs):
   result=self.model(base,route,payload,*args,**kwargs)
   snap=json.loads(payload['messages'][-1]['content'].rsplit('\n',1)[-1])
   if snap.get('resolution_phase')=='verify' and payload['model']=='long':
    result['choices'][0]['message']['content']=dumps(answer_issues(snap['resolution_context'],{'verdict':'rejected','reason':'修後複查仍有錯義','evidence':{'unit_id':snap['resolution_context']['unit_id'],'quote':snap['draft_chapters'][0]['units'][0]['source_text'][:8]}}))
   return result
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=model):result=self.wait(self.launch([self.chapters[0]]))
  self.assertEqual(result['state'],'completed_with_warnings')
  self.assertTrue(any(phase=='verify' and model=='judge' for phase,_,model in self.steps))
  self.assertTrue(any(phase=='verify' and model=='long' for phase,_,model in self.steps))
  for unit in self.store.units(self.bid,self.chapters[0])['items']:
   text=self.store.db.execute('SELECT text FROM revisions WHERE id=?',(unit['selected'],)).fetchone()[0]
   self.assertTrue(text.startswith('初稿：'))
  import native_review
  for row in native_review.handle(self.store,self.bid,dict(chapter=self.chapters[0]))['rows']:
   history={h['stage']:h for h in row['history'] if h.get('kind')=='repair'}
   self.assertEqual(history['audit']['after'],history['recheck']['after'])
   self.assertEqual([history[s]['verdict'] for s in ('audit','recheck')],['approved','rejected'])
   self.assertTrue(history['recheck']['after'].startswith('局修：'))
   self.assertNotEqual(row['before'],history['recheck']['after'])
   self.assertFalse(row['checked'])
 def test_machine_policy_and_warning_filter_persist(self):
  from session_schema import validate
  validate('setup',{'workflow':workflow_policy.normalize({'review_mode':'machine','max_repair_rounds':2})})
  validate('workspace',{'toolDrafts':{'issues':{'scope':'book','filter':'warnings','notes':{}}}})

if __name__=='__main__':unittest.main()
