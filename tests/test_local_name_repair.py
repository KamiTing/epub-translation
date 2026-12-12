import unittest,json
from unittest.mock import patch
from test_name_finalization import FinalizationTests
import server,review_state,finalization,name_consistency,local_repair,chapter_review,term_impacts
from store import Conflict

class LocalRepairTests(FinalizationTests):
 def issue(self):
  self.reject_units=True;self.run_chapter()
  return next(i for i in review_state.projection(self.store,self.bid)['issues'] if i['kind']=='translation' and i['unit_id'])
 def start_repair(self,item,before='初稿：'):
  body={'basis':item['basis'],'decision_version':item['decision_version'],'before':before,'config':{'backend':'chat','model':'long'}}
  with patch.object(server.threading,'Thread') as thread:
   r=server.local_issue_repair(self.bid,item['id'],body);args=thread.call_args.kwargs['args']
  return r['id'],args
 def test_one_call_scoped_merge_unrelated_text_and_other_units_unchanged(self):
  item=self.issue();u=self.store.unit(item['unit_id']);original=self.store.revisions(u['id'])[0]
  before=self.store.db.execute('SELECT text FROM revisions WHERE id=?',(u['selected'],)).fetchone()[0]
  all_selected={r['id']:r['selected'] for r in self.store.rows('SELECT id,selected FROM units')}
  jid,args=self.start_repair(item)
  with patch.object(server,'translate_api',return_value='修正：') as call:server.worker(*args)
  self.assertEqual(call.call_count,1)
  result=server.local_repair_result(jid);self.assertEqual(result['state'],'completed',result['error'])
  self.assertEqual(result['candidate']['text'],'修正：'+before[len('初稿：'):])
  self.assertEqual(self.store.unit(u['id'])['selected'],u['selected'])
  server.apply_local_repair(jid,{'version':u['version']})
  self.assertEqual(finalization.status(self.store,self.store.unit(u['id']))['state'],'none')
  for id,selected in all_selected.items():
   if id!=u['id']:self.assertEqual(self.store.unit(id)['selected'],selected)
  self.assertTrue(review_state.issues(self.store,self.bid)['total'])
 def test_existing_name_issue_does_not_block_unrelated_local_fix(self):
  item=self.issue();u=self.store.unit(item['unit_id'])
  source=u['source_text'][:2]
  for target in ('初稿','另一名稱'):
   name_consistency.propose(self.store,u,None,{'names':[{'source':source,'target':target,'evidence':source}]},target,state='observed')
  # Preserve the known disputed form while changing only punctuation.
  item=next(i for i in review_state.projection(self.store,self.bid)['issues'] if i['id']==item['id'])
  jid,args=self.start_repair(item)
  with patch.object(server,'translate_api',return_value='初稿，'):server.worker(*args)
  result=server.local_repair_result(jid)
  self.assertTrue(result['name_conflicts']);self.assertFalse(result['new_name_conflicts'])
  server.apply_local_repair(jid,{'version':u['version']})
  self.assertTrue(name_consistency.check(self.store,self.store.unit(u['id']),result['candidate']['text']))
 def test_finalization_while_waiting_prevents_call(self):
  item=self.issue();jid,args=self.start_repair(item);self.finalize(self.store.unit(item['unit_id']))
  with patch.object(server,'translate_api') as call:server.worker(*args)
  call.assert_not_called();result=server.local_repair_result(jid)
  self.assertEqual(result['state'],'failed');self.assertIsNone(result['candidate'])
 def test_finalization_during_response_rejects_delayed_candidate(self):
  item=self.issue();jid,args=self.start_repair(item)
  def response(*_):self.finalize(self.store.unit(item['unit_id']));return '修正：'
  with patch.object(server,'translate_api',side_effect=response):server.worker(*args)
  result=server.local_repair_result(jid);self.assertEqual(result['state'],'failed');self.assertIsNone(result['candidate'])
 def test_stale_issue_ambiguous_quote_and_plain_backend_rejected_before_dispatch(self):
  item=self.issue();body={'basis':'wrong','decision_version':item['decision_version'],'before':'初稿：','config':{'backend':'chat','model':'long'}}
  with patch.object(server.threading,'Thread') as thread:
   with self.assertRaises(Conflict):server.local_issue_repair(self.bid,item['id'],body)
   body['basis']=item['basis'];body['before']='不存在的引句'
   with self.assertRaises(Conflict):server.local_issue_repair(self.bid,item['id'],body)
   body['before']='初稿：';body['config']['output_mode']='galtransl'
   with self.assertRaises(ValueError):server.local_issue_repair(self.bid,item['id'],body)
   thread.assert_not_called()
 def test_finalized_all_three_modes_make_no_calls(self):
  self.run_chapter()
  for u in self.store.units(self.bid,self.chapters[0])['items']:self.finalize(u)
  for mode in ('reuse','reunderstand','retranslate'):
   self.profiles['translation']['draft_policy']=mode;self.calls.clear()
   result=self.run_chapter();self.assertEqual(self.calls,[],mode);self.assertEqual(result['chapters'][0]['stage'],'done')
 def test_new_review_contains_finalized_units_only_as_readonly(self):
  self.run_chapter();u=self.store.units(self.bid,self.chapters[0])['items'][0];self.finalize(u)
  snap=chapter_review.prepare(self.store,self.bid,[self.chapters[0]],80000,[],mode='combined')
  self.assertNotIn(u['id'],chapter_review.units(snap))
  self.assertTrue(any(v['unit_id']==u['id'] for c in snap['readonly_context'] for v in c['units']))
 def test_readonly_finalization_survives_markdown_transport(self):
  self.run_chapter();u=self.store.units(self.bid,self.chapters[0])['items'][0];self.finalize(u)
  snap=chapter_review.prepare(self.store,self.bid,[self.chapters[0]],80000,[],mode='selective')
  from review_render import render_bundle
  for mode in ('markdown','json'):
   rendered=render_bundle(snap,mode)
   self.assertTrue(rendered['pages']);self.assertNotIn(u['id'],chapter_review.units(snap))
 def test_term_impact_excludes_finalized_before_dispatch(self):
  self.run_chapter();u=next(u for u in self.store.units(self.bid,self.chapters[0])['items'] if '春人' in u['source_text']);self.finalize(u)
  tid=self.store.save_term(self.bid,{'kind':'人物','source':'春人','target':'晴人'})
  plan=term_impacts.preview(self.store,self.bid,tid,1)
  self.assertTrue(next(i for i in plan['items'] if i['unit_id']==u['id'])['finalized_protected'])
  with self.assertRaises(Conflict):term_impacts.specs(self.store,self.bid,plan['id'],[u['id']])
 def test_legacy_graph_observations_load_without_mutating_catalog(self):
  self.run_chapter()
  with self.store.db:self.store.db.execute('DELETE FROM catalog_proposals')
  observations=name_consistency.ledger(self.store,self.bid,'春人')
  self.assertTrue(any(r['source']=='春人' for r in observations))
  self.assertEqual(self.store.rows('SELECT * FROM catalog_proposals'),[])
  self.assertEqual(self.store.terms(self.bid),[])
 def test_unapproved_mixed_names_found_without_approving_term(self):
  u=next(u for u in self.store.units(self.bid,self.chapters[0])['items'] if '春人' in u['source_text'])
  for target in ('春人','晴人'):
   name_consistency.propose(self.store,u,None,{'names':[{'source':'春人','target':target,'evidence':'春人'}]},target,state='observed')
  self.assertEqual(self.store.terms(self.bid),[])
  self.assertEqual(name_consistency.check(self.store,u,'晴人啟程')[0]['targets'],['春人','晴人'])
  snap=server.assignment('',0,u,{'task':'translate','language':'ja'},[])
  self.assertNotIn('name_consistency_context',snap)
  self.assertNotIn('晴人',str(snap['person_context']))
  self.assertEqual(name_consistency.ledger(self.store,self.bid,u['source_text'])[0]['status'],'conflicting_candidates')
 def test_full_form_does_not_flag_nickname_inside_approved_full_name(self):
  u=next(u for u in self.store.units(self.bid,self.chapters[0])['items'] if '春人' in u['source_text'])
  self.store.save_term(self.bid,{'kind':'人物','source':'春人','target':'晴人','name_forms':[{'source':'山田春人','target':'山田晴人','kind':'全名'}]})
  u=dict(u,source_text='山田春人走來。')
  self.assertEqual(name_consistency.check(self.store,u,'山田晴人走來。',[{'source':'春人','target':'春人'}]),[])
 def test_one_correct_occurrence_cannot_hide_later_name_omission(self):
  u=next(u for u in self.store.units(self.bid,self.chapters[0])['items'] if '春人' in u['source_text'])
  self.store.save_term(self.bid,{'kind':'人物','source':'春人','target':'春人'})
  u=dict(u,source_text='春人が来た。春人が笑った。')
  conflicts=name_consistency.check(self.store,u,'春人來了。他笑了。')
  alignment=next(c for c in conflicts if c.get('kind')=='name_alignment')
  self.assertEqual(len(alignment['mentions']),2)
  self.assertEqual(len(alignment['target_mentions']),1)
  self.assertEqual(name_consistency.check(self.store,u,'春人來了。春人笑了。'),[])
 def test_registry_change_does_not_automatically_recall_finalized_text(self):
  self.run_chapter();u=next(u for u in self.store.units(self.bid,self.chapters[0])['items'] if '春人' in u['source_text']);self.finalize(u)
  name_consistency.propose(self.store,u,None,{'names':[{'source':'春人','target':'晴人','evidence':'春人'}]},'晴人')
  self.assertEqual(finalization.status(self.store,self.store.unit(u['id']))['state'],'finalized')
  self.assertFalse(any(i['origin'][0]=='name-consistency' and i['unit_id']==u['id'] for i in review_state.projection(self.store,self.bid)['issues']))

class SpanTests(unittest.TestCase):
 def test_reject_outside_and_overlapping_or_ambiguous_ranges(self):
  base='前文。茂先生說話。後文。'
  self.assertEqual(local_repair.validate(base,'前文。シゲ先生說話。後文。',['茂先生']), '前文。シゲ先生說話。後文。')
  with self.assertRaises(Conflict):local_repair.validate(base,'改掉前文。シゲ先生說話。後文。',['茂先生'])
  with self.assertRaises(Conflict):local_repair.ranges('茂先生又叫茂先生',['茂先生'])
  with self.assertRaises(Conflict):local_repair.ranges('a[[12345678:0]]b',['a[[12345678:0]]'])
 def test_honorific_and_nickname_are_independent_forms(self):
  t={'kind':'人物','source':'シゲ','target':'シゲ','name_forms':[{'source':'シゲさん','target':'シゲ先生'},{'source':'シゲちゃん','target':'小シゲ'}]}
  self.assertEqual(name_consistency.conflicts('シゲさんとシゲちゃん','シゲ先生與小シゲ',[t]),[])
  self.assertTrue(name_consistency.conflicts('シゲさん','シゲ',[t]))

if __name__=='__main__':unittest.main()
