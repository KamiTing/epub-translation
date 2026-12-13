import json,pathlib,sys,tempfile,time,threading,unittest
from unittest.mock import patch
ROOT=pathlib.Path(__file__).resolve().parent.parent;sys.path.insert(0,str(ROOT/'core'))
import server,chapter_review as review,understanding,review_provider
import draft_signals,usage
from store import Store,Conflict,uid,dumps
from understanding_fixture import fixture
from review_fixture import fixture as quality_fixture

class ChapterReviewTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.previous=server.store;self.store=Store(self.tmp.name);server.store=self.store
  self.bid=self.store.import_book(fixture(),'ja','source');self.selected=[c['id'] for c in understanding.chapter_index(self.store,self.bid) if c['title'] in ('出発','真相')]
  self.raw=understanding.prepare(self.store,self.bid,self.selected,80000,[])
  for c in self.raw['source_chapters']:
   for row in c['units']:
    u=self.store.unit(row['unit_id']);self.store.edit(u['id'],'初稿：'+u['source_text'],u['version'])
  self.snap=review.prepare(self.store,self.bid,self.selected,80000,[])
 def tearDown(self):server.store=self.previous;self.store.db.close();self.tmp.cleanup()
 def request(self,backend='chat',snap=None):
  snapshot=snap or self.snap;jid,rid=uid(),uid();anchor=next(iter(review.units(snapshot)))
  with self.store.db:
   self.store.db.execute('INSERT INTO jobs(id,book,config,state,total,created) VALUES(?,?,?,?,?,?)',(jid,self.bid,dumps({'backend':backend,'model':'long','task':review.TASK}),'running',1,time.time()))
   self.store.db.execute('INSERT INTO requests VALUES(?,?,?,?,?,NULL)',(rid,jid,0,anchor,dumps(snapshot)))
  return jid,rid
 def result(self,issue_id=None):
  value={'overview':'章節大綱','chapters':[{'chapter':c,'summary':'章節摘要'} for c in self.selected],'relationships':[],'uncertainties':'尚待原文核對','terms':[],'issues':[],'expand_check':False}
  if issue_id:
   value['issues']=[{'unit_id':issue_id,'kind':'語意','evidence':self.snap['_sources'][issue_id]['text'][:30],'before':review.units(self.snap)[issue_id]['translation'][:30],'instruction':'核對人物關係，不得自行補造。'}]
  return value
 def test_draft_first_complete_chapters_private_sources_and_independent_samples(self):
  public=review.public(self.snap);self.assertNotIn('_sources',public)
  self.assertEqual(len(review.units(public)),len(self.raw['source_hashes']))
  self.assertLess(self.snap['sample']['coverage'],1)
  for c in public['draft_chapters']:
   self.assertTrue(all('translation' in u for u in c['units']))
   for i in (0,len(c['units'])//2,len(c['units'])-1):self.assertIn('source_text',c['units'][i])
  self.assertIn('銀の夜明け',public['draft_chapters'][-1]['units'][-1]['translation'])
  self.assertEqual(json.loads(''.join(p['json_text'] for p in review.pages(self.snap))),public)
 def test_person_detail_uses_current_fact_approval_and_snapshot_locations(self):
  import fact_memory
  _,rid=self.request();server.submit(rid,dumps(self.result()))
  row=review.list_results(self.store,self.bid)[0]
  self.assertEqual(row['approved_claim_ids'],[])
  first=self.snap['draft_chapters'][0]['units'][0]['unit_id']
  self.assertEqual(row['evidence_locations'][first],{'chapter':self.selected[0],'ordinal':0})
  facts={'claims':[{'id':'identity','subject':'p','object':'春人','certainty':'explicit','evidence_refs':['ev']}], 'summary_sentences':[], 'evidence':[{'id':'ev'}]}
  with self.store.db:
   fact_memory.save(self.store,row['id'],self.bid,facts);fact_memory.activate(self.store,row['id'],{'identity'})
  self.assertEqual(review.list_results(self.store,self.bid)[0]['approved_claim_ids'],['identity'])
  with self.store.db:fact_memory.reject(self.store,row['id'],{'identity'})
  self.assertEqual(review.list_results(self.store,self.bid)[0]['approved_claim_ids'],[])
 def test_mcp_memory_lookup_enforces_scope_pages_and_submission_gate(self):
  from types import SimpleNamespace
  import memory_pages,input_integrity
  memories=[{'chapter':0,'graph':{'entities':[{'canonical_source':'涼','description':'原文證據'*1500}]},'facts':{}}]
  import context_access
  self.selected=[self.selected[1]]  # Chapter zero is earlier than this request.
  self.snap=review.prepare(self.store,self.bid,self.selected,80000,[])
  access=context_access.scope(self.store,self.bid,self.selected)
  snap=dict(self.snap,_book=self.bid,_memory_catalog=memory_pages.pin(self.store,self.bid,memories,access=access))
  jid,rid=self.request(snap=snap);request=SimpleNamespace(state=SimpleNamespace(scope={'request':rid}))
  def call(name,**args):return server.mcp_call({'name':name,'arguments':dict(request_id=rid,**args)},request)
  def unpack(value):
   if not value.get('paged_result'):return value
   pieces=[call('epub_get_tool_page',payload_id=value['payload_id'],page=i)['json_text'] for i in range(value['total_pages'])]
   return json.loads(''.join(pieces))
  with patch('book_pipeline.memory',return_value=memories):
   with self.assertRaisesRegex(ValueError,'SCOPE_DENIED'):
    server.mcp_call({'name':'epub_review_memory','arguments':{'request_id':'wrong','query':'涼','offset':0}},request)
   page=unpack(call('epub_review_memory',query='涼',offset=0));parts=[page['json_text']]
   with self.assertRaises(input_integrity.InputBlocked):call('epub_submit_candidates',text=dumps(self.result()))
   self.assertIsNone(self.store.db.execute('SELECT receipt FROM requests WHERE id=?',(rid,)).fetchone()[0])
   while page['next_offset'] is not None:
    page=unpack(call('epub_review_memory',query='涼',offset=page['next_offset']));parts.append(page['json_text'])
   self.assertEqual(json.loads(''.join(parts))['matches'],memories)
   for i in range(len(review.pages(snap))):unpack(call('epub_get_review_text',page=i))
   receipt=call('epub_submit_candidates',text=dumps(self.result()))
   self.assertTrue(receipt['saved'])
 def test_missing_initial_translation_and_over_limit_are_rejected(self):
  with self.assertRaises(ValueError):review.prepare(self.store,self.bid,self.selected,1000,[])
  id=next(iter(review.units(self.snap)))
  self.store.db.execute('UPDATE units SET selected=NULL WHERE id=?',(id,))
  with self.assertRaisesRegex(ValueError,'尚未完成初譯'):review.prepare(self.store,self.bid,self.selected,80000,[])
 def test_full_mode_contains_every_source(self):
  snap=review.prepare(self.store,self.bid,self.selected,80000,[],mode='full')
  self.assertEqual(snap['sample']['coverage'],1)
  self.assertTrue(all('source_text' in u for u in review.units(snap).values()))
 def test_local_resolution_keeps_cross_unit_proof_and_allows_required_lookup(self):
  import machine_resolution
  full=review.prepare(self.store,self.bid,self.selected,80000,[],mode='combined')
  ids=list(review.units(full));target,support,other=ids[0],ids[-2],ids[-1]
  evidence=[{'id':key,'unit_id':key,'start_cp':0,'end_cp':len(full['_sources'][key]['text']),'quote':full['_sources'][key]['text']} for key in (target,support,other)]
  facts={'version':'facts.v3','claims':[
    {'id':'needed','kind':'event','subject':'scene','object':'event','statement':'跨段核對','certainty':'contextual','evidence_refs':[target,support]},
    {'id':'unrelated','kind':'event','subject':'scene','object':'other','statement':'無關敘事','certainty':'explicit','evidence_refs':[other]}],
    'evidence':evidence,'summary_sentences':[],'entity_dependencies':{},'alias_claims':{},'relation_claims':{},'alias_dependencies':[],'relation_dependencies':[]}
  full.update(fact_context=facts,_fact_entities=[],_fact_source_basis={key:{k:u[k] for k in ('revision','version')} for key,u in review.units(full).items()})
  plan={'snapshot':machine_resolution.compact_snapshot(full,{target})}
  snap=machine_resolution.snapshot(self.store,plan,'attempt','judge',{'unit_id':target})
  self.assertEqual([c['id'] for c in snap['fact_context']['claims']],['needed'])
  self.assertEqual({e['unit_id'] for e in snap['fact_context']['evidence']},{target,support})
  self.assertEqual(set(snap['_window_basis']),{target,support})
  _,rid=self.request(snap=snap)
  self.assertEqual(snap['max_lookup_calls'],0)
  self.assertEqual(review.lookup(self.store,rid,snap,support)['unit_id'],support)
  with self.assertRaisesRegex(ValueError,'額度'):review.lookup(self.store,rid,snap,other)
  u=self.store.unit(support)
  self.store.edit(support,'變更背景稿',u['version'])
  with self.assertRaises(Conflict):review.verify(self.store,snap)
 def test_analysis_window_cannot_cite_unread_authorized_source(self):
  import analysis_windows
  from input_integrity import InputBlocked
  full=review.prepare(self.store,self.bid,self.selected,80000,[],mode='combined')
  ids=list(review.units(full));snap=analysis_windows.scope(full,[ids[0]])
  unseen=ids[-1];text=snap['_sources'][unseen]['text']
  self.assertNotIn(unseen,snap['analysis_window']['readonly_unit_ids'])
  value={'contract_version':'entity-relations-v3','outline':'',
    'chapters':[{'chapter':c['chapter'],'summary':''} for c in snap['draft_chapters']],
    'entities':[],'aliases':[],'relations':[],'patches':[],'uncertainties':[],
    'evidence':[{'id':'ev','unit_id':unseen,'start_cp':0,'end_cp':len(text),'quote':text}],
    'claims':[{'id':'claim','kind':'event','subject':'scene','object':'event','statement':'待核對敘事','certainty':'contextual','evidence_refs':['ev']}],
    'summary_sentences':[]}
  _,rid=self.request(snap=snap)
  with self.assertRaises(InputBlocked):review.parse(self.store,rid,snap,dumps(value))
  review.lookup(self.store,rid,snap,unseen)
  result=review.parse(self.store,rid,snap,dumps(value))
  self.assertEqual(result['fact_graph']['claims'][0]['id'],'claim')
 def test_unread_source_cannot_ground_issue_then_lookup_enables_it(self):
  _,rid=self.request();id=next(id for id,u in review.units(self.snap).items() if 'source_text' not in u)
  value=self.result(id)
  with self.assertRaisesRegex(ValueError,'先回查'):review.parse(self.store,rid,self.snap,dumps(value))
  with self.store.db:got=review.lookup(self.store,rid,self.snap,id)
  self.assertIn(value['issues'][0]['evidence'],got['source_text'])
  self.assertEqual(len(review.parse(self.store,rid,self.snap,dumps(value))['issues']),1)
  self.assertEqual(review.lookup(self.store,rid,self.snap,id),got)
 def test_lookup_scope_offset_and_budget(self):
  _,rid=self.request()
  with self.assertRaises(ValueError):review.lookup(self.store,rid,self.snap,'another-book')
  id=next(iter(review.units(self.snap)))
  for offset in (-1,True,999999):
   with self.assertRaises(ValueError):review.lookup(self.store,rid,self.snap,id,offset)
  snap=dict(self.snap,lookup_limit=0)
  with self.assertRaisesRegex(ValueError,'額度'):review.lookup(self.store,rid,snap,id,1)
  self.assertFalse(self.store.rows('SELECT * FROM review_access WHERE request=?',(rid,)))
 def test_search_is_scoped_and_records_exposed_evidence(self):
  _,rid=self.request();found=review.search(self.store,rid,self.snap,'春人')
  self.assertTrue(found['hits']);self.assertLessEqual(len(found['hits']),12)
  self.assertTrue(all(h['unit_id'] in review.units(self.snap) for h in found['hits']))
  self.assertTrue(review.exposed(self.store,rid,self.snap))
 def test_search_pages_preserve_hits_without_exposing_unread_results(self):
  from evidence_paging import envelope_bytes
  _,rid=self.request()
  snap=dict(self.snap,_sources={str(i):{'text':'原'*100+'探針'+'文'*100} for i in range(12)})
  offset=0;seen=[]
  with patch.object(review,'verify'):
   while offset is not None:
    result=review.search(self.store,rid,snap,'探針',offset)
    self.assertLessEqual(envelope_bytes(result),6144)
    seen.extend(r['unit_id'] for r in result['hits'])
    offset=result['next_offset']
    exposed=review.exposed(self.store,rid,snap)
    self.assertTrue(all(k not in exposed for k in snap['_sources'] if k not in seen))
  self.assertEqual(seen,list(snap['_sources']))
 def test_changed_translation_makes_review_stale(self):
  _,rid=self.request();id=next(iter(review.units(self.snap)));u=self.store.unit(id)
  self.store.edit(id,'人工改稿：'+u['source_text'],u['version'])
  for call in (lambda:review.lookup(self.store,rid,self.snap,id),lambda:review.parse(self.store,rid,self.snap,dumps(self.result()))):
   with self.assertRaises(Conflict):call()
 def test_mcp_requires_all_draft_pages_and_cancellation_blocks_submission(self):
  jid,rid=self.request('codex');request=type('Request',(),{'state':type('State',(),{'scope':{'request':rid}})()})()
  def call(name,**args):return server.mcp_call({'name':name,'arguments':{'request_id':rid,**args}},request)
  assignment=call('epub_get_assignment')
  if assignment.get('paged_result'):
   with self.assertRaisesRegex(ValueError,'未讀頁面'):server.submit(rid,dumps(self.result()))
   assignment=json.loads(''.join(call('epub_get_tool_page',payload_id=assignment['payload_id'],page=i)['json_text'] for i in range(assignment['total_pages'])));self.assertNotIn('_sources',assignment)
  with self.assertRaisesRegex(ValueError,'讀完'):server.submit(rid,dumps(self.result()))
  for i in range(assignment['draft_pages']):call('epub_get_review_text',page=i)
  with self.store.db:self.store.db.execute("UPDATE jobs SET epoch=1,state='cancelled' WHERE id=?",(jid,))
  with self.assertRaises(Conflict):server.submit(rid,dumps(self.result()))
  with self.assertRaises(Conflict):call('epub_review_search',query='春人')
 def test_saved_findings_and_context_pending_leave_human_revisions_unchanged(self):
  jid,rid=self.request();id=self.snap['sample']['unit_ids'][0];before=self.store.unit(id)['selected'];value=dumps(self.result(id))
  receipt=server.submit(rid,value);self.assertEqual(server.submit(rid,value),receipt)
  self.assertEqual(self.store.unit(id)['selected'],before);self.assertFalse(understanding.approved_context(self.store,self.bid))
  findings=self.store.rows('SELECT * FROM review_findings');self.assertEqual(len(findings),1);self.assertEqual(findings[0]['state'],'pending')
  self.assertEqual(self.store.db.execute('SELECT done FROM jobs WHERE id=?',(jid,)).fetchone()[0],1)
 def test_api_both_backends_lookup_loop_usage_and_no_private_source_leak(self):
  for backend in ('chat','responses'):
   _,rid=self.request(backend);id=next(id for id,u in review.units(self.snap).items() if 'source_text' not in u);responses=[{'need_source':[{'unit_id':id,'offset':0}]},self.result(id)];payloads=[];usage=[]
   def api(base,route,payload,*args,**kwargs):
    payloads.append(payload);text=dumps(responses.pop(0))
    return {'usage':{'input_tokens':100,'output_tokens':30},**({'output':[{'content':[{'type':'output_text','text':text}]}]} if backend=='responses' else {'choices':[{'message':{'content':text}}]})}
   def access(kind,value):return review.lookup(self.store,rid,self.snap,value['unit_id'],value['offset'])
   with patch.object(review_provider,'api_call',side_effect=api):text=review_provider.review_api({'backend':backend,'model':'long'},self.snap,access,usage.append,threading.Event())
   self.assertEqual(len(review.parse(self.store,rid,self.snap,text)['issues']),1);self.assertEqual(len(usage),2)
   first=payloads[0].get('messages',payloads[0].get('input'))[0]['content'];self.assertNotIn('"_sources"',first)
   self.assertTrue(all(r['known'] for r in usage))
 def test_cancelled_api_call_does_not_issue_request(self):
  cancel=threading.Event();cancel.set()
  with patch.object(review_provider,'api_call') as api:
   with self.assertRaises(ValueError):review_provider.review_api({'backend':'chat','model':'long'},self.snap,None,None,cancel)
   api.assert_not_called()
 def pending_issue(self):
  jid,rid=self.request();id=self.snap['sample']['unit_ids'][0]
  server.submit(rid,dumps(self.result(id)));self.store.db.execute("UPDATE jobs SET state='completed' WHERE id=?",(jid,));self.store.db.commit()
  return self.store.rows('SELECT * FROM review_findings')[0]
 def test_only_approved_problem_units_repaired_and_locked_human_draft_preserved(self):
  f=self.pending_issue();u=self.store.unit(f['unit']);before=u['selected'];count=len(self.store.rows('SELECT * FROM revisions'))
  with self.assertRaises(ValueError):review.repair_plan(self.store,self.bid,[f['id']])
  review.revise_finding(self.store,self.bid,f['id'],{'action':'accept','version':0})
  with patch.object(server.threading,'Thread') as thread:
   result=server.repair_findings(self.bid,{'ids':[f['id']],'config':{'backend':'chat','model':'small','api_key':'not-persisted'}});args=thread.call_args.kwargs['args']
  self.assertEqual(args[1],[u['id']]);self.assertEqual(args[2]['model'],'small')
  config=self.store.db.execute('SELECT config FROM jobs WHERE id=?',(result['id'],)).fetchone()[0];self.assertNotIn('not-persisted',config)
  captured=[]
  def translate(config,snapshot):
   captured.append(snapshot);issue=snapshot['repair_spec']['issues'][0]
   return dumps({'replacements':[dict(span_id=issue['span_id'],before=issue['before'],after='已修正：')]})
  with patch.object(server,'translate_api',side_effect=translate):server.worker(*args)
  self.assertEqual(len(captured),1);self.assertEqual(captured[0]['repair_spec']['issues'][0]['id'],f['id'])
  self.assertEqual(len(self.store.rows('SELECT * FROM revisions')),count+1);self.assertEqual(self.store.unit(u['id'])['selected'],before)
  finding=review.list_results(self.store,self.bid)[0]['findings'][0];self.assertEqual(finding['state'],'generated');self.assertFalse(finding['selected'])
  self.store.select(u['id'],finding['candidate'],u['version'],True)
  self.assertTrue(review.list_results(self.store,self.bid)[0]['findings'][0]['selected'])
 def test_finding_edit_version_scope_reject_and_stale_repair(self):
  f=self.pending_issue()
  with self.assertRaises(ValueError):review.revise_finding(self.store,'another-book',f['id'],{'action':'accept','version':0})
  review.revise_finding(self.store,self.bid,f['id'],{'action':'edit','version':0,'instruction':'人工核對：只修正稱謂。'})
  with self.assertRaises(Conflict):review.revise_finding(self.store,self.bid,f['id'],{'action':'accept','version':0})
  review.revise_finding(self.store,self.bid,f['id'],{'action':'accept','version':1});u=self.store.unit(f['unit'])
  self.store.edit(u['id'],'後來修改：'+u['source_text'],u['version'])
  with self.assertRaises(Conflict):review.repair_plan(self.store,self.bid,[f['id']])
  self.assertTrue(review.list_results(self.store,self.bid)[0]['findings'][0]['stale'])
 def test_repair_failure_releases_finding_for_retry(self):
  f=self.pending_issue();review.revise_finding(self.store,self.bid,f['id'],{'action':'accept','version':0})
  with patch.object(server.threading,'Thread') as thread:
   result=server.repair_findings(self.bid,{'ids':[f['id']],'config':{'backend':'chat','model':'small'}});args=thread.call_args.kwargs['args']
  with patch.object(server,'translate_api',side_effect=ValueError('service failed')):server.worker(*args)
  self.assertEqual(self.store.db.execute('SELECT state FROM jobs WHERE id=?',(result['id'],)).fetchone()[0],'failed')
  self.assertEqual(self.store.db.execute('SELECT state FROM review_findings WHERE id=?',(f['id'],)).fetchone()[0],'accepted')
 def test_draft_signals_are_grounded_and_do_not_enter_translation_or_catalog(self):
  u=self.store.unit(next(iter(review.units(self.snap))));text=understanding.plain(u);result={'text':'初譯：'+u['source_text'],'doubts':[{'kind':'語意','evidence':text,'reason':'需要完整故事核對'}],'names':[]}
  parsed,signals=draft_signals.parse(dumps(result),u);self.assertEqual(parsed,result['text']);self.assertTrue(signals['reported'])
  jid,rid=uid(),uid();snap=server.assignment(jid,0,u,{'backend':'chat','task':'translate','language':'ja'},[])
  with self.store.db:
   self.store.db.execute('INSERT INTO jobs(id,book,config,state,total,created) VALUES(?,?,?,?,?,?)',(jid,self.bid,dumps({'backend':'chat','task':'translate'}),'running',1,time.time()))
   self.store.db.execute('INSERT INTO requests VALUES(?,?,?,?,?,NULL)',(rid,jid,0,u['id'],dumps(snap)))
  receipt=server.submit(rid,dumps(result));cid=receipt['candidate_id']
  self.assertEqual(self.store.db.execute('SELECT text FROM revisions WHERE id=?',(cid,)).fetchone()[0],result['text'])
  self.assertTrue(json.loads(self.store.db.execute('SELECT data FROM draft_signals WHERE revision=?',(cid,)).fetchone()[0])['reported']);self.assertFalse(self.store.terms(self.bid))
  result['doubts'][0]['evidence']='原文不存在'
  with self.assertRaises(ValueError):draft_signals.parse(dumps(result),u)
  self.assertFalse(draft_signals.parse('舊版純譯文',u)[1]['reported'])
 def test_usage_is_unknown_without_provider_counts(self):
  self.assertFalse(usage.normalize(None)['known']);self.assertFalse(usage.normalize({'input_tokens':100})['known'])
  self.assertEqual(usage.normalize({'prompt_tokens':100,'completion_tokens':30})['input_tokens'],100)
  self.assertEqual(usage.normalize({'total':{'inputTokens':120,'outputTokens':10}})['output_tokens'],10)
  self.assertFalse(usage.normalize({'input_tokens':True,'output_tokens':3})['known'])
 def test_review_outline_cannot_be_approved_after_translation_changed(self):
  _,rid=self.request();receipt=server.submit(rid,dumps(self.result()));u=self.store.unit(next(iter(review.units(self.snap))))
  self.store.edit(u['id'],'改稿：'+u['source_text'],u['version'])
  with self.assertRaises(Conflict):understanding.revise(self.store,self.bid,receipt['analysis_id'],{'version':0,'action':'accept'})
 def test_repeated_cached_lookup_still_consumes_call_budget(self):
  _,rid=self.request();id=next(iter(review.units(self.snap)));snap=dict(self.snap,max_lookup_calls=1)
  # Nonsequential exploration remains charged even with the new transport.
  review.lookup(self.store,rid,snap,id,1)
  with self.assertRaisesRegex(ValueError,'額度'):review.lookup(self.store,rid,snap,id,1)
 def test_legacy_required_lookup_retains_old_call_budget(self):
  _,rid=self.request();id=next(iter(review.units(self.snap)));snap=dict(self.snap,max_lookup_calls=1)
  snap.pop('_transport_limits',None)
  review.lookup(self.store,rid,snap,id)
  with self.assertRaisesRegex(ValueError,'額度'):review.lookup(self.store,rid,snap,id)
 def test_review_status_is_distinct_from_translation_completion(self):
  self.assertTrue(all(c['review_status']=='尚未核對' for c in review.chapter_index(self.store,self.bid)))
  f=self.pending_issue();index=review.chapter_index(self.store,self.bid);self.assertTrue(any('待確認' in c['review_status'] for c in index))
  u=self.store.unit(f['unit']);self.store.edit(u['id'],'人工改稿：'+u['source_text'],u['version'])
  self.assertTrue(any('譯稿已變更' in c['review_status'] for c in review.chapter_index(self.store,self.bid)))
 def test_next_chapter_receives_only_prior_chapter_summary(self):
  second=self.snap['draft_chapters'][1]['units'][0]['unit_id'];u=self.store.unit(second)
  first=self.snap['draft_chapters'][0]['chapter'];context={str(first):{'chapter_summary':'前章已核准摘要','overview':'跨章大綱不應重送'}}
  snap=server.assignment('',0,u,{'language':'ja','task':'translate','backend':'chat','chapter_contexts':context},[])
  self.assertEqual(snap['previous_chapter_summary']['summary'],'前章已核准摘要');self.assertNotIn('overview',snap['previous_chapter_summary'])
 def test_late_api_response_after_cancel_cannot_request_source(self):
  cancel=threading.Event();source_id=next(iter(review.units(self.snap)));calls=[]
  def api(*args,**kwargs):cancel.set();return {'choices':[{'message':{'content':dumps({'need_source':[{'unit_id':source_id,'offset':0}]})}}]}
  with patch.object(review_provider,'api_call',side_effect=api):
   with self.assertRaisesRegex(ValueError,'取消'):review_provider.review_api({'backend':'chat','model':'long'},self.snap,lambda *a:calls.append(a),lambda data:None,cancel)
  self.assertFalse(calls)
 def test_paused_api_review_waits_before_next_model_request(self):
  pause=threading.Event();pause.set();cancel=threading.Event();captured=[];out=[]
  def api(*args,**kwargs):captured.append(True);return {'choices':[{'message':{'content':dumps(self.result())}}]}
  with patch.object(review_provider,'api_call',side_effect=api):
   thread=threading.Thread(target=lambda:out.append(review_provider.review_api({'backend':'chat','model':'long'},self.snap,None,lambda d:None,cancel,pause)))
   thread.start();time.sleep(.1);self.assertFalse(captured);pause.clear();thread.join(3);self.assertFalse(thread.is_alive());self.assertEqual(len(out),1)
 def test_pronoun_correction_requires_original_and_masked_name_cannot_be_fabricated(self):
  bid=self.store.import_book(quality_fixture(),'ja','source');chapters=[c['id'] for c in understanding.chapter_index(self.store,bid) if c['title'] in ('旅立ち','再会')]
  for c in chapters:
   for u in self.store.units(bid,c)['items']:self.store.edit(u['id'],u['source_text'].replace('彼は妹に手を振り','她向妹妹揮手'),u['version'])
  snap=review.prepare(self.store,bid,chapters,80000,[]);_,rid=self.request(snap=snap)
  unit=next(u for u in review.units(snap).values() if '她向妹妹揮手' in u['translation'])
  value={'overview':'角色關係','chapters':[{'chapter':c,'summary':'核對角色'} for c in chapters],'relationships':[],'uncertainties':'遮蔽姓名無法確定','terms':[],'issues':[{'unit_id':unit['unit_id'],'kind':'指代','evidence':'彼は妹に手を振り','before':'她向妹妹揮手','instruction':'此處彼指春人，修正為他，勿改變送行者。'}],'expand_check':True}
  with self.assertRaises(ValueError):review.parse(self.store,rid,snap,dumps(value))
  review.lookup(self.store,rid,snap,unit['unit_id']);self.assertEqual(review.parse(self.store,rid,snap,dumps(value))['issues'][0]['kind'],'指代')
  masked=next((id,u) for id,u in snap['_sources'].items() if '■■■■' in u['text']);review.lookup(self.store,rid,snap,masked[0])
  value['terms']=[{'unit_id':masked[0],'source':'夜の支配者','target':'黑夜支配者','category':'人物','aliases':['原文沒有的真名'],'evidence':'夜の支配者■■■■','reason':'稱號','importance':'核心人物'}]
  with self.assertRaises(ValueError):review.parse(self.store,rid,snap,dumps(value))

if __name__=='__main__':unittest.main()
