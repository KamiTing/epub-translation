import json,pathlib,sys,tempfile,time,threading,unittest
from unittest.mock import patch
ROOT=pathlib.Path(__file__).resolve().parent.parent;sys.path.insert(0,str(ROOT/'core'))
import server,book_pipeline as flow,chapter_review as review,review_provider,understanding
from store import Store,dumps,Conflict
from understanding_fixture import fixture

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
 def initial(self,config,snap):
  self.calls.append(('translate',snap['unit_id']));config['_usage_callback']({'input_tokens':15,'output_tokens':10})
  if self.fail_once:self.fail_once=False;raise ValueError('測試中斷')
  return dumps({'text':'初稿：'+snap['source_text']})
 def model(self,base,route,payload,*args,**kwargs):
  snap=json.loads(payload['messages'][-1]['content'].rsplit('\n',1)[-1]);stage=snap.get('check_stage','understand');self.calls.append((stage,None));drafts=review.units(snap)
  if stage=='understand':
   id=next(iter(drafts));quote=drafts[id]['source_text'][:20]
   entities=[]
   for k,u in drafts.items():
    if '春人' in u['source_text']:
     entities=[{'id':'e1','kind':'person','canonical_source':'春人','target':'春人','description':'測試人物','evidence':{'unit_id':k,'quote':u['source_text']}}];break
   value={'contract_version':'entity-relations-v2','outline':'測試大綱','chapters':[{'chapter':c['chapter'],'summary':'摘要'} for c in snap['draft_chapters']],'entities':entities,'aliases':[],'relations':[],'uncertainties':[],'patches':[{'unit_id':id,'before':'初稿：','after':'修正：','reason':'測試修正','evidence':quote}]}
  else:
   rows=[]
   for i in snap['check_items']:
    id=i.get('unit_id') or i['value']['evidence']['unit_id'];quote=drafts[id]['source_text'][:20]
    verdict='uncertain' if self.uncertain_entities and i['kind']!='unit' else 'rejected' if self.reject_units and stage=='recheck' and i['kind']=='unit' else 'approved'
    rows.append({'id':i['id'],'verdict':verdict,'reason':'合成測試判斷','evidence':{'unit_id':id,'quote':quote}})
   value={'decisions':rows}
  return {'choices':[{'message':{'content':dumps(value)}}],'usage':{'prompt_tokens':100,'completion_tokens':50}}
 def launch(self,chapters=None):
  id=flow.create(self.store,self.bid,self.profiles,chapters or self.chapters)
  flow.launch(self.store,id,self.profiles,server.pipeline_execute);return id
 def wait(self,id):
  flow.RUNTIME[id]['thread'].join(15);self.assertFalse(flow.RUNTIME[id]['thread'].is_alive());return flow.snapshot(self.store,self.bid)[0]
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
    snap=json.loads(request['snapshot']);text=dumps(out)
    with self.assertRaisesRegex(ValueError,'讀完'):review.parse(self.store,request['id'],snap,text,require_pages=True)
    for n in range(len(review.pages(snap))):review.page(self.store,request['id'],snap,n)
    self.assertEqual(review.parse(self.store,request['id'],snap,text,require_pages=True),out);checked.append(True)
   return out
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):
   id=flow.create(self.store,self.bid,self.profiles,[self.chapters[0]]);flow.launch(self.store,id,self.profiles,execute);r=self.wait(id)
  self.assertTrue(checked);self.assertEqual(r['state'],'completed')

if __name__=='__main__':unittest.main()
