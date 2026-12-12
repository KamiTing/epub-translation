import unittest,json
from unittest.mock import patch
import test_book_pipeline as fixtures
from test_book_pipeline import server,review_provider,flow
from store import Conflict
import review_state as state

class ReviewStateTests(unittest.TestCase):
 setUp=fixtures.PipelineTests.setUp
 tearDown=fixtures.PipelineTests.tearDown
 initial=fixtures.PipelineTests.initial
 model=fixtures.PipelineTests.model
 launch=fixtures.PipelineTests.launch
 wait=fixtures.PipelineTests.wait
 def run_chapter(self,chapter):
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):return self.wait(self.launch([chapter]))
 def test_human_unit_reuse_survives_same_content_and_lock_changes(self):
  import human_reuse
  self.run_chapter(self.chapters[0]);u=self.store.units(self.bid,self.chapters[0])['items'][0]
  state.verify_unit(self.store,u['id'],{'basis':state.projection(self.store,self.bid)['_unit_basis'][u['id']]})
  before=human_reuse.human_evidence(self.store,self.bid,self.chapters[0]);self.assertIn(u['id'],before)
  self.store.select(u['id'],u['selected'],u['version'],True)
  self.assertIn(u['id'],human_reuse.human_evidence(self.store,self.bid,self.chapters[0]))
  fresh=self.store.unit(u['id']);self.store.edit(u['id'],'changed',fresh['version'])
  self.assertNotIn(u['id'],human_reuse.human_evidence(self.store,self.bid,self.chapters[0]))
 def test_human_resolved_findings_reused_and_reopen_invalidates(self):
  import human_reuse
  self.reject_units=True;self.run_chapter(self.chapters[0])
  items=[i for i in state.projection(self.store,self.bid)['issues'] if i['kind']=='translation']
  self.assertTrue(items)
  for item in items:state.decide(self.store,self.bid,item['id'],{'action':'dismiss','basis':item['basis'],'decision_version':item['decision_version']})
  # Only the exact selected text covered by recheck may inherit dispositions.
  reused=human_reuse.human_evidence(self.store,self.bid,self.chapters[0]);self.assertTrue(reused)
  id=next(iter(reused));item=next(i for i in state.projection(self.store,self.bid)['issues'] if i['unit_id']==id and i['kind']=='translation')
  state.decide(self.store,self.bid,item['id'],{'action':'reopen','basis':item['basis'],'decision_version':item['decision_version']})
  self.assertNotIn(id,human_reuse.human_evidence(self.store,self.bid,self.chapters[0]))
 def test_multiple_runs_aggregate_and_adoption_is_not_stale(self):
  for c in self.chapters:self.run_chapter(c)
  r=state.overview(self.store,self.bid);done=[c for c in r['chapters'] if c['id'] in self.chapters]
  self.assertTrue(all(c['stage_complete'] and c['model_passed'] for c in done));self.assertEqual(r['complete_chapters'],2)
  self.assertEqual(r['pending'],0);self.assertTrue(all(c['human_verified']==0 for c in done))
 def test_decisions_are_versioned_reopen_after_edit_and_do_not_change_text(self):
  self.reject_units=True;self.run_chapter(self.chapters[0]);issues=state.issues(self.store,self.bid)['items'];i=next(x for x in issues if x['kind']=='translation');u=self.store.unit(i['unit_id'])
  body={'action':'resolve','basis':i['basis'],'decision_version':i['decision_version']}
  out=state.decide(self.store,self.bid,i['id'],body);self.assertEqual(out['issue']['state'],'resolved')
  self.assertEqual(self.store.unit(u['id'])['selected'],u['selected'])
  with self.assertRaises(Conflict):state.decide(self.store,self.bid,i['id'],body)
  self.store.edit(u['id'],'改稿：'+u['source_text'],u['version'])
  updated=next(x for x in state.issues(self.store,self.bid)['items'] if x['id']==i['id']);self.assertEqual(updated['state'],'stale')
  self.assertEqual(len(state.history(self.store,self.bid,i['id'])),1)
  self.assertFalse(next(c for c in state.overview(self.store,self.bid)['chapters'] if c['id']==u['chapter'])['stage_complete'])
 def test_human_lock_not_verification_explicit_check_expires(self):
  u=self.store.units(self.bid,self.chapters[0])['items'][0];self.store.edit(u['id'],'人工：'+u['source_text'],u['version'])
  c=next(c for c in state.overview(self.store,self.bid)['chapters'] if c['id']==u['chapter']);self.assertEqual(c['human_verified'],0)
  basis=state.projection(self.store,self.bid)['_unit_basis'][u['id']];state.verify_unit(self.store,u['id'],{'basis':basis})
  c=next(c for c in state.overview(self.store,self.bid)['chapters'] if c['id']==u['chapter']);self.assertEqual(c['human_verified'],1)
  record=state.decision_log(self.store,self.bid)['items'][0];self.assertTrue(record['still_valid']);self.assertEqual(record['chapter'],u['chapter'])
  u=self.store.unit(u['id']);self.store.edit(u['id'],'再修改：'+u['source_text'],u['version'])
  c=next(c for c in state.overview(self.store,self.bid)['chapters'] if c['id']==u['chapter']);self.assertEqual(c['human_verified'],0)
  self.assertFalse(state.decision_log(self.store,self.bid)['items'][0]['still_valid'])
 def test_latest_recheck_supersedes_old_issues_without_double_count(self):
  self.reject_units=True;first=self.run_chapter(self.chapters[0]);before=state.overview(self.store,self.bid)['pending'];self.assertGreater(before,0)
  self.reject_units=False
  # A distinct model result without patches avoids the fixture's already-translated prefix.
  original=self.model
  def model(*args,**kwargs):
   result=original(*args,**kwargs);v=json.loads(result['choices'][0]['message']['content'])
   if 'patches' in v:v['patches']=[];result['choices'][0]['message']['content']=json.dumps(v)
   return result
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=model):self.wait(self.launch([self.chapters[0]]))
  self.assertEqual(state.overview(self.store,self.bid)['pending'],0)
 def test_unknown_or_foreign_issue_cannot_be_decided(self):
  with self.assertRaises(Conflict):state.decide(self.store,self.bid,'foreign',{'action':'confirm'})
  with self.assertRaises(ValueError):state.issues(self.store,self.bid,state='unknown')
 def test_remaining_preview_excludes_valid_chapters_but_includes_changed(self):
  self.run_chapter(self.chapters[0]);body={'profiles':self.profiles,'scope':'remaining'};p=state.preview(self.store,self.bid,body)
  self.assertNotIn(self.chapters[0],p['chapters']);self.assertIn(self.chapters[1],p['chapters'])
  u=self.store.units(self.bid,self.chapters[0])['items'][0];self.store.edit(u['id'],'人工：'+u['source_text'],u['version'])
  changed=state.preview(self.store,self.bid,body);self.assertIn(self.chapters[0],changed['chapters']);self.assertNotEqual(p['preview_revision'],changed['preview_revision'])
 def test_start_key_does_not_launch_twice_and_stale_preview_is_rejected(self):
  body={'profiles':self.profiles,'scope':'chapter','chapters':[self.chapters[0]],'request_key':'start-request-1'}
  body['preview_revision']=state.preview(self.store,self.bid,body)['preview_revision']
  with patch.object(flow,'launch') as launch:
   first=server.pipeline_start(self.bid,body);second=server.pipeline_start(self.bid,body)
   self.assertEqual(first['id'],second['id']);self.assertEqual(launch.call_count,1)
  flow.action(self.store,first['id'],'cancel')
  u=self.store.units(self.bid,self.chapters[0])['items'][0];self.store.edit(u['id'],'人工：'+u['source_text'],u['version'])
  with self.assertRaises(Conflict):server.pipeline_start(self.bid,dict(body,request_key='new-request-2'))
 def test_candidate_adoption_preserves_history_and_cannot_use_stale_version(self):
  self.reject_units=True;self.run_chapter(self.chapters[0]);i=next(i for i in state.issues(self.store,self.bid)['items'] if i['candidate'])
  u=self.store.unit(i['unit_id']);old=u['selected'];state.decide(self.store,self.bid,i['id'],{'action':'adopt','basis':i['basis'],'decision_version':None})
  self.assertEqual(self.store.unit(u['id'])['selected'],i['candidate']);self.assertTrue(self.store.db.execute('SELECT id FROM revisions WHERE id=?',(old,)).fetchone())
  self.assertEqual(state.history(self.store,self.bid,i['id'])[0]['action'],'adopt')
 def test_starting_a_new_attempt_does_not_hide_previous_pending_issues(self):
  self.reject_units=True;self.run_chapter(self.chapters[0]);before=state.issues(self.store,self.bid)['total'];self.assertGreater(before,0)
  flow.create(self.store,self.bid,self.profiles,[self.chapters[0]])
  self.assertEqual(state.issues(self.store,self.bid)['total'],before)
  c=next(c for c in state.overview(self.store,self.bid)['chapters'] if c['id']==self.chapters[0]);self.assertFalse(c['workflow_complete']);self.assertEqual(c['pipeline_stage'],'translate')
 def test_cancelled_retry_preserves_previous_completed_chapter(self):
  self.run_chapter(self.chapters[0]);before=state.overview(self.store,self.bid)
  retry=flow.create(self.store,self.bid,self.profiles,[self.chapters[0]])
  flow.action(self.store,retry,'cancel')
  after=state.overview(self.store,self.bid)
  self.assertEqual(after['complete_chapters'],before['complete_chapters'])
  self.assertTrue(next(c for c in after['chapters'] if c['id']==self.chapters[0])['workflow_complete'])

 def test_human_context_excludes_uncertain_future_and_changed_versions(self):
  self.uncertain_entities=True;self.run_chapter(self.chapters[0])
  item=next(i for i in state.issues(self.store,self.bid)['items'] if i['kind']=='entities')
  self.assertEqual(state.human_context(self.store,self.bid,self.chapters[0])['items'],[])
  state.decide(self.store,self.bid,item['id'],{'action':'confirm','basis':item['basis'],'decision_version':item['decision_version']})
  context=state.human_context(self.store,self.bid,self.chapters[0]);self.assertEqual(len(context['items']),1);self.assertEqual(context['items'][0]['issue_id'],item['id'])
  self.assertEqual(state.human_context(self.store,self.bid,-1)['items'],[])
  u=self.store.unit(item['unit_id']);self.store.edit(u['id'],'人工改稿'+u['source_text'],u['version'])
  self.assertEqual(state.human_context(self.store,self.bid,self.chapters[0])['items'],[])

 def test_graph_identity_resolves_local_ids_but_never_merges_only_names(self):
  evidence={'unit_id':'same-source','quote':'原文明示'}
  e={'id':'e1','canonical_source':'春人','target':'春人','kind':'person','description':'人物','evidence':evidence}
  alias={'entity_id':'e1','source':'ハル','target':'小春','evidence':evidence}
  first=state.graph_identity('aliases',alias,{'entities':[e]})
  second=state.graph_identity('aliases',dict(alias,entity_id='another-id'),{'entities':[dict(e,id='another-id')]})
  self.assertEqual(first,second)
  self.assertNotEqual(first,state.graph_identity('aliases',alias,{'entities':[dict(e,evidence={'unit_id':'other-source','quote':'不同證據'})]}))
  issue={'id':'old','chapter':0,'origin':['a'],'kind':'aliases','payload':alias,'source_stale':False,'_graph_identity':first}
  merged=state.merge_graph_issues(self.bid,[issue,dict(issue,chapter=1,origin=['b'])],{},{0:'basis0',1:'basis1'})
  self.assertEqual(len(merged),1);self.assertEqual(merged[0]['chapters'],[0,1]);self.assertEqual(len(merged[0]['origins']),2)
