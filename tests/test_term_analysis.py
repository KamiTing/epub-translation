import copy,json,unittest
from unittest.mock import patch
import test_chapter_review as base
import server,chapter_review as review,review_contracts,review_transport,term_analysis,term_impacts
from review_render import render_bundle
from store import dumps,Conflict

class TermIntegrationTests(unittest.TestCase):
 setUp=base.ChapterReviewTests.setUp
 tearDown=base.ChapterReviewTests.tearDown
 request=base.ChapterReviewTests.request
 result=base.ChapterReviewTests.result
 def configure(self):
  unit=next(u for c in self.snap['draft_chapters'] for u in c['units'] if '春人' in self.snap['_sources'][u['unit_id']]['text'])
  unit['draft_signals']={'names':[{'source':'春人','target':'春人','evidence':'春人'}]}
  self.snap.update(transport_version='review_text.1',input_presentation='markdown',data_contract_version='review_data.v2',output_contract_version='review_output.v2')
  self.snap['term_candidates'],self.snap['_candidate_occurrences']=term_analysis.candidates(self.snap)
  self.snap['_render']=render_bundle(self.snap,'markdown')
  return self.snap['term_candidates']['items'][0]
 def final(self,candidate,decision='defer'):
  result=self.result();result.pop('terms');result['term_decisions']=[{'candidate_id':candidate['id'],'candidate_version':1,'decision':decision,'reason':'待確認','term':None}];result['candidate_coverage']={'reviewed_ids':[],'deferred_ids':[candidate['id']],'needs_more_candidates':False}
  return {'kind':'final','lookup':None,'result':result}
 def test_candidate_scope_positions_are_exact_and_not_target_counts(self):
  c=self.configure();hits=term_analysis.occurrences(self.snap,c['id'])
  self.assertGreater(c['occurrences'],0);self.assertEqual(c['proposed_translations'][0]['status'],'suggested_not_aligned')
  for h in hits['occurrences']:
   self.assertEqual(self.snap['_sources'][h['unit_id']]['text'][h['start_cp']:h['end_cp']],c['source'])
  with self.assertRaises(ValueError):term_analysis.occurrences(self.snap,'another-book')
  with self.assertRaises(ValueError):term_analysis.occurrences(self.snap,c['id'],True)
  self.assertFalse(self.store.terms(self.bid))
 def test_v2_decisions_roundtrip_and_coverage_validation(self):
  c=self.configure();_,rid=self.request();review_transport.deliver_initial(self.store,rid,self.snap)
  value=self.final(c);parsed=review.parse(self.store,rid,self.snap,dumps(value));self.assertEqual(parsed['candidate_review']['coverage']['deferred_ids'],[c['id']]);self.assertFalse(parsed['terms'])
  bad=copy.deepcopy(value);bad['result']['candidate_coverage']['deferred_ids']=[]
  with self.assertRaises(ValueError):review.parse(self.store,rid,self.snap,dumps(bad))
  bad=copy.deepcopy(value);bad['result']['term_decisions'][0]['candidate_id']='unknown'
  with self.assertRaises(ValueError):review.parse(self.store,rid,self.snap,dumps(bad))
  bad=copy.deepcopy(value);bad['result']['term_decisions'][0]['candidate_version']=True
  with self.assertRaises(ValueError):review.parse(self.store,rid,self.snap,dumps(bad))
  self.assertEqual(server.submit(rid,dumps(value))['saved'],True)
 def test_v2_tool_lookup_is_bounded_and_records_delivery(self):
  c=self.configure();_,rid=self.request('codex');request=type('Request',(),{'state':type('State',(),{'scope':{'request':rid}})()})()
  result=server.mcp_call({'name':'epub_term_occurrences','arguments':{'request_id':rid,'candidate_id':c['id'],'offset':0}},request)
  self.assertEqual(result['_presentation_kind'],'review_text');self.assertTrue(review.exposed(self.store,rid,self.snap))
  self.assertEqual(len(self.store.rows("SELECT * FROM review_access WHERE request=? AND kind='lookup_call'",(rid,))),1)
  with self.assertRaises(ValueError):review_contracts.classify({'kind':'lookup','lookup':{'type':'shell','command':'x'},'result':None},self.snap)
 def create_term(self):return self.store.save_term(self.bid,{'source':'春人','target':'春人新譯','kind':'人物'})
 def test_term_impact_only_selected_unit_creates_candidate_and_adoption_is_explicit(self):
  tid=self.create_term();plan=term_impacts.preview(self.store,self.bid,tid,1);self.assertTrue(plan['items']);item=plan['items'][0];before=self.store.unit(item['unit_id'])['selected']
  with patch.object(server.threading,'Thread') as thread:
   response=server.term_impact_repair(self.bid,plan['id'],{'ids':[item['unit_id']],'config':{'backend':'chat','model':'small','api_key':'secret'}});args=thread.call_args.kwargs['args']
  self.assertEqual(args[1],[item['unit_id']]);self.assertNotIn('secret',self.store.db.execute('SELECT config FROM jobs WHERE id=?',(response['id'],)).fetchone()[0])
  with patch.object(server,'translate_api',side_effect=lambda config,snap:snap['current_translation'].replace('春人','春人新譯')):server.worker(*args)
  after=term_impacts.get(self.store,self.bid,plan['id']);self.assertEqual(after['job_state'],'completed');self.assertEqual(len(after['candidates']),1)
  self.assertEqual(self.store.unit(item['unit_id'])['selected'],before)
  candidate=after['candidates'][0];self.assertFalse(candidate['stale']);self.assertFalse(candidate['selected'])
  self.store.select(item['unit_id'],candidate['id'],item['version'],True)
  self.assertTrue(term_impacts.get(self.store,self.bid,plan['id'])['candidates'][0]['selected'])
  # Idempotent repeated start returns the original job, not a second paid request.
  same=server.term_impact_repair(self.bid,plan['id'],{'ids':[item['unit_id']],'config':{'backend':'chat','model':'small'}});self.assertEqual(same['id'],response['id'])
 def test_term_impact_rejects_cross_book_stale_term_and_stale_draft(self):
  tid=self.create_term();plan=term_impacts.preview(self.store,self.bid,tid,1);item=plan['items'][0]
  with self.assertRaises(ValueError):term_impacts.get(self.store,'other',plan['id'])
  with self.assertRaises(ValueError):term_impacts.specs(self.store,self.bid,plan['id'],['missing'])
  t=next(t for t in self.store.terms(self.bid) if t['id']==tid);self.store.save_term(self.bid,dict(t,target='又改譯名'))
  with self.assertRaises(Conflict):term_impacts.specs(self.store,self.bid,plan['id'],[item['unit_id']])
  plan=term_impacts.preview(self.store,self.bid,tid,2);item=plan['items'][0];u=self.store.unit(item['unit_id']);self.store.edit(u['id'],'新人工稿：'+u['source_text'],u['version'])
  with self.assertRaises(Conflict):term_impacts.specs(self.store,self.bid,plan['id'],[item['unit_id']])
  with self.assertRaises(ValueError):server.start_job({'config':{'task':'repair_terms'}})
 def test_stale_term_during_model_response_blocks_saved_candidate(self):
  tid=self.create_term();plan=term_impacts.preview(self.store,self.bid,tid,1);item=plan['items'][0]
  with patch.object(server.threading,'Thread') as thread:
   response=server.term_impact_repair(self.bid,plan['id'],{'ids':[item['unit_id']],'config':{'backend':'chat','model':'small'}});args=thread.call_args.kwargs['args']
  def translate(config,snap):
   t=next(t for t in self.store.terms(self.bid) if t['id']==tid);self.store.save_term(self.bid,dict(t,target='另一譯名'));return snap['current_translation']
  with patch.object(server,'translate_api',side_effect=translate):server.worker(*args)
  after=term_impacts.get(self.store,self.bid,plan['id']);self.assertEqual(after['job_state'],'failed');self.assertFalse(after['candidates'])
 def test_name_forms_keep_individual_translations_and_aliases_do_not_expand(self):
  import term_forms
  t={'source':'张春人','target':'張春人','kind':'人物','aliases':['春君'],'name_forms':[{'source':'小春','target':'小春','kind':'小名'}]}
  tid=self.store.save_term(self.bid,t);saved=next(t for t in self.store.terms(self.bid) if t['id']==tid)
  self.assertEqual(saved['name_forms'],t['name_forms'])
  self.assertEqual(server.convert('小春找春君和张春人','glyphs',[saved]),'小春找春君和張春人')
  self.assertIn('小春',term_forms.sources(saved));self.assertNotIn(('春君','張春人'),term_forms.mappings(saved))
  self.store.save_term(self.bid,dict(saved,note='保留原文稱呼'))
  history=json.loads(self.store.db.execute('SELECT data FROM term_history WHERE id=? AND version=1',(tid,)).fetchone()[0]);self.assertEqual(history['name_forms'],t['name_forms'])
  bad=dict(saved,version=2,name_forms=[{'source':'张春人','target':'另一個人','kind':'小名'}])
  with self.assertRaises(ValueError):self.store.save_term(self.bid,bad)
 def test_name_form_only_source_is_included_in_context_and_impact(self):
  tid=self.store.save_term(self.bid,{'source':'山田春人','target':'山田春人','kind':'人物','aliases':[],'name_forms':[{'source':'春人','target':'春人','kind':'簡稱'}]})
  plan=term_impacts.preview(self.store,self.bid,tid,1);self.assertTrue(plan['items']);item=plan['items'][0]
  self.assertEqual(item['matched_forms'],[{'source':'春人','target':'春人'}])
  _,specs=term_impacts.specs(self.store,self.bid,plan['id'],[item['unit_id']]);self.assertIn('不把簡稱',specs[item['unit_id']]['instruction'])
  u=self.store.unit(item['unit_id']);snap=server.assignment('',0,u,{'language':'ja','task':'translate','backend':'chat'},self.store.terms(self.bid));self.assertEqual(snap['terms'][0]['target'],'春人');self.assertEqual(snap['terms'][0]['source'],'春人');self.assertNotIn('山田春人',str(snap['person_context'])+str(snap['terms']))
  import providers
  self.assertIn('不補成全名',providers.prompt(snap));self.assertIn('稱呼保真',review.CONTRACT)

if __name__=='__main__':unittest.main()
