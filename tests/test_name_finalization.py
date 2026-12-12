import unittest,json
from unittest.mock import patch
import test_book_pipeline as fixtures
from test_book_pipeline import server,review_provider,flow,review
import review_state,finalization,name_consistency

class NameRules(unittest.TestCase):
 def test_longest_form_and_aliases_are_not_replacements(self):
  term={'kind':'人物','source':'ニア','target':'妮雅','aliases':['お嬢様'],'name_forms':[{'source':'ニア・リストン','target':'妮雅・利斯頓'}]}
  self.assertEqual(name_consistency.conflicts('ニア・リストン','妮雅・利斯頓',[term]),[])
  self.assertEqual(name_consistency.conflicts('お嬢様','大小姐',[term]),[])
  self.assertEqual(name_consistency.conflicts('ニア','妮婭',[term])[0]['targets'],['妮雅'])
 def test_conflicting_registry_cannot_pass_by_containing_one_target(self):
  terms=[{'kind':'人物','source':'ニア','target':t} for t in ['妮雅','妮婭']]
  self.assertEqual(name_consistency.conflicts('ニア','妮雅',terms)[0]['reason'],'登錄衝突')

class FinalizationTests(unittest.TestCase):
 setUp=fixtures.PipelineTests.setUp
 tearDown=fixtures.PipelineTests.tearDown
 initial=fixtures.PipelineTests.initial
 model=fixtures.PipelineTests.model
 launch=fixtures.PipelineTests.launch
 wait=fixtures.PipelineTests.wait
 def run_chapter(self):
  with patch.object(server,'translate_api',side_effect=self.initial),patch.object(review_provider,'api_call',side_effect=self.model):return self.wait(self.launch([self.chapters[0]]))
 def finalize(self,u):
  review_state.verify_unit(self.store,u['id'],{'basis':review_state.projection(self.store,self.bid)['_unit_basis'][u['id']]})
 def test_finalized_edited_drafts_skip_all_models_even_with_new_workflow(self):
  self.run_chapter()
  for u in self.store.units(self.bid,self.chapters[0])['items']:
   self.store.edit(u['id'],'人工定稿：'+u['source_text'],u['version']);self.finalize(u)
  self.calls.clear();self.profiles['workflow']={'audit':False,'recheck':True}
  result=self.run_chapter()
  self.assertEqual(self.calls,[])
  self.assertEqual(result['chapters'][0]['stage'],'done')
 def test_only_unfinalized_units_are_sent_to_models(self):
  self.reject_units=True;self.run_chapter()
  us=self.store.units(self.bid,self.chapters[0])['items'];u=us[0]
  self.store.edit(u['id'],'人工定稿：'+u['source_text'],u['version']);self.finalize(u)
  seen=[];original=self.model
  def capture(base,route,payload,*args,**kwargs):
   snap=json.loads(payload['messages'][-1]['content'].rsplit('\n',1)[-1]);seen.append(set(review.units(snap)))
   return original(base,route,payload,*args,**kwargs)
  with patch.object(review_provider,'api_call',side_effect=capture):self.wait(self.launch([self.chapters[0]]))
  self.assertTrue(seen);self.assertTrue(all(u['id'] not in ids for ids in seen))
 def test_only_relevant_term_change_invalidates_finalization(self):
  self.run_chapter();u=next(u for u in self.store.units(self.bid,self.chapters[0])['items'] if '春人' in u['source_text']);self.finalize(u)
  self.store.save_term(self.bid,{'kind':'人物','source':'無關人物','target':'無關人物'})
  self.assertEqual(finalization.status(self.store,self.store.unit(u['id']))['state'],'finalized')
  self.store.save_term(self.bid,{'kind':'人物','source':'春人','target':'晴人'})
  self.assertEqual(finalization.status(self.store,self.store.unit(u['id']))['state'],'stale')
  self.calls.clear();self.run_chapter();self.assertEqual(self.calls,[])
 def test_initial_conflict_saved_as_candidate_without_selection(self):
  self.store.save_term(self.bid,{'kind':'人物','source':'春人','target':'晴人'})
  self.run_chapter()
  u=next(u for u in self.store.units(self.bid,self.chapters[0])['items'] if '春人' in u['source_text'])
  self.assertIsNone(u['selected'])
  self.assertTrue(self.store.db.execute('SELECT 1 FROM revisions WHERE unit=?',(u['id'],)).fetchone())
  self.assertTrue(any(i['origin'][0]=='name-consistency' and i['unit_id']==u['id'] for i in review_state.projection(self.store,self.bid)['issues']))
 def test_candidate_names_never_approve_or_overwrite_terms(self):
  u=next(u for u in self.store.units(self.bid,self.chapters[0])['items'] if '春人' in u['source_text'])
  signals={'names':[{'source':'春人','target':'晴人','evidence':'春人は星霧の都を出発した。'}]}
  name_consistency.propose(self.store,u,None,signals,'晴人啟程。')
  name_consistency.propose(self.store,u,None,signals,'晴人啟程。')
  self.assertEqual(self.store.terms(self.bid),[])
  self.assertEqual(len(self.store.catalog_proposals(self.bid)),1)
 def test_correct_name_does_not_hide_known_mixed_spelling(self):
  u=next(u for u in self.store.units(self.bid,self.chapters[0])['items'] if '春人' in u['source_text'])
  self.store.save_term(self.bid,{'kind':'人物','source':'春人','target':'晴人'})
  conflicts=name_consistency.check(self.store,u,'晴人與春人的稱呼混用了。',[{'source':'春人','target':'春人'}])
  self.assertEqual(conflicts[0]['observed'],'春人')
 def test_finalization_rejects_outdated_ui_basis(self):
  from store import Conflict
  self.run_chapter();u=self.store.units(self.bid,self.chapters[0])['items'][0]
  basis=review_state.projection(self.store,self.bid)['_unit_basis'][u['id']]
  self.store.edit(u['id'],'新的人工稿：'+u['source_text'],u['version'])
  with self.assertRaises(Conflict):review_state.verify_unit(self.store,u['id'],{'basis':basis})

if __name__=='__main__':unittest.main()
