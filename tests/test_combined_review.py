import copy,json,threading,unittest
from unittest.mock import patch
import test_chapter_review as baseline
import chapter_review as review,server,review_provider
from store import dumps,Conflict

class CombinedReviewTests(unittest.TestCase):
 setUp=baseline.ChapterReviewTests.setUp
 tearDown=baseline.ChapterReviewTests.tearDown
 request=baseline.ChapterReviewTests.request
 def prepare_combined(self):
  self.snap=review.prepare(self.store,self.bid,self.selected,80000,[],mode='combined')
  id=next(iter(review.units(self.snap)))
  value={'contract_version':'entity-relations-v2','outline':'大綱','chapters':[{'chapter':c,'summary':'摘要'} for c in self.selected], 'entities':[],'aliases':[],'relations':[],'uncertainties':[], 'patches':[{'unit_id':id,'before':'初稿：','after':'修正：','reason':'測試候選','evidence':self.snap['_sources'][id]['text'][:20]}]}
  return id,value
 def test_combined_saves_unselected_revision_and_receipt_once(self):
  id,v=self.prepare_combined();jid,rid=self.request();before=self.store.unit(id)['selected']
  count=len(self.store.rows('SELECT * FROM revisions'));receipt=server.submit(rid,dumps(v))
  self.assertEqual(receipt,server.submit(rid,dumps(v)))
  self.assertEqual(len(self.store.rows('SELECT * FROM revisions')),count+1)
  self.assertEqual(self.store.unit(id)['selected'],before)
  row=review.list_results(self.store,self.bid)[0];f=row['findings'][0]
  self.assertEqual(f['state'],'generated');self.assertFalse(f['selected'])
  self.assertEqual(row['mode'],'combined');self.assertEqual(self.store.terms(self.bid),[])
  self.assertFalse(self.store.rows('SELECT * FROM catalog_proposals'))
  u=self.store.unit(id);self.store.select(id,f['candidate'],u['version'],True)
  self.assertTrue(review.list_results(self.store,self.bid)[0]['findings'][0]['selected'])
 def test_cross_chapter_relation_is_one_issue_with_both_dependencies(self):
  import review_state
  _,v=self.prepare_combined();v['patches']=[]
  sources=self.snap['_sources'];first=next(id for id,u in sources.items() if '賢者レイは春人の師だった。' in u['text']);second=next(id for id,u in sources.items() if '人間の賢者レイの異名' in u['text'])
  v['entities']=[{'id':'e1','kind':'person','canonical_source':'春人','target':'春人','description':'旅人','evidence':{'unit_id':first,'quote':'春人は星霧の都を出発した。'}},{'id':'e2','kind':'person','canonical_source':'賢者レイ','target':'賢者雷','description':'師父','evidence':{'unit_id':second,'quote':sources[second]['text']}}]
  v['relations']=[{'subject_id':'e2','object_id':'e1','predicate':'teacher_of','certainty':'explicit','evidence':{'unit_id':first,'quote':'賢者レイは春人の師だった。'}}]
  _,rid=self.request();server.submit(rid,dumps(v))
  relations=[i for i in review_state.issues(self.store,self.bid)['items'] if i['kind']=='relations'];self.assertEqual(len(relations),1);item=relations[0];self.assertEqual(item['chapters'],sorted(self.selected))
  for chapter in self.selected:self.assertIn(item['id'],[i['id'] for i in review_state.issues(self.store,self.bid,chapter)['items']])
  review_state.decide(self.store,self.bid,item['id'],{'action':'confirm','basis':item['basis'],'decision_version':None})
  self.assertFalse([i for i in review_state.issues(self.store,self.bid)['items'] if i['kind']=='relations'])
  u=self.store.unit(second);self.store.edit(second,'更新人工稿：'+u['source_text'],u['version'])
  changed=next(i for i in review_state.issues(self.store,self.bid)['items'] if i['id']==item['id']);self.assertEqual(changed['state'],'stale')
 def test_combined_requires_all_codex_pages_and_current_draft(self):
  id,v=self.prepare_combined();_,rid=self.request('codex')
  with self.assertRaisesRegex(ValueError,'讀完'):server.submit(rid,dumps(v))
  for n in range(len(review.pages(self.snap))):review.page(self.store,rid,self.snap,n)
  self.assertTrue(review.parse(self.store,rid,self.snap,dumps(v),True)['candidates'])
  u=self.store.unit(id);self.store.edit(id,'變更：'+u['source_text'],u['version'])
  with self.assertRaises(Conflict):server.submit(rid,dumps(v))
 def test_combined_bad_patches_save_nothing(self):
  id,v=self.prepare_combined();_,rid=self.request();count=len(self.store.rows('SELECT * FROM revisions'))
  cases=[]
  for field,bad in [('before','不存在的初稿'),('after','[[12345678:0]]'),('after','修正\n'),('evidence','不存在的原文'),('unit_id',[]),('after',None)]:
   case=copy.deepcopy(v);case['patches'][0][field]=bad;cases.append(case)
  case=copy.deepcopy(v);case['patches']*=2;cases.append(case)
  for case in cases:
   with self.subTest(case=case),self.assertRaises(ValueError):server.submit(rid,dumps(case))
  self.assertEqual(len(self.store.rows('SELECT * FROM revisions')),count)
  self.assertFalse(self.store.rows('SELECT * FROM chapter_reviews'))
 def test_combined_graph_identity_and_evidence_guards(self):
  id,v=self.prepare_combined();_,rid=self.request();source=self.snap['_sources'][id]['text'];name=source[:1]
  e={'id':'e1','kind':'person','canonical_source':name,'target':'候選名','description':'待核對','evidence':{'unit_id':id,'quote':source[:20]}}
  v['entities']=[e];review.parse(self.store,rid,self.snap,dumps(v))
  cases=[]
  for field,bad in [('unit_id',[]),('quote','不存在的證據')]:
   c=copy.deepcopy(v);c['entities'][0]['evidence'][field]=bad;cases.append(c)
  c=copy.deepcopy(v);c['relations']=[{'subject_id':'e1','object_id':'e1','predicate':'parent_of','certainty':'explicit','evidence':e['evidence']}];cases.append(c)
  c=copy.deepcopy(v);c['aliases']=[{'entity_id':'e1','source':name,'target':'另一名','form_type':'nickname','scope':'chapter','evidence':e['evidence']}];cases.append(c)
  c=copy.deepcopy(v);c['chapters']=[];cases.append(c)
  for c in cases:
   with self.subTest(c=c),self.assertRaises(ValueError):review.parse(self.store,rid,self.snap,dumps(c))
 def test_combined_api_contract_both_backends(self):
  _,v=self.prepare_combined()
  for backend in ('chat','responses'):
   _,rid=self.request(backend)
   def call(base,route,payload,*args,**kwargs):
    msg=payload.get('messages',payload.get('input'))[0]['content']
    self.assertIn('editable_translation',msg);self.assertNotIn('"_sources"',msg)
    self.assertIn('entity-relations-v3',msg);self.assertIn('text_dependencies',msg)
    self.assertNotIn('entity-relations-v2',msg)
    # Send the current contract to both providers, and accept a saved v2 reply.
    text=dumps(v)
    return {'choices':[{'message':{'content':text}}]} if backend=='chat' else {'output':[{'content':[{'type':'output_text','text':text}]}]}
   with patch.object(review_provider,'api_call',side_effect=call):
    text=review_provider.review_api({'backend':backend,'model':'test'},self.snap,None,lambda x:None,threading.Event())
   self.assertTrue(review.parse(self.store,rid,self.snap,text)['candidates'])
 def test_combined_job_ignores_legacy_render_and_preserves_old_default(self):
  self.prepare_combined()
  with patch.object(server.threading,'Thread') as worker:
   job=server.start_understanding_job({'book':self.bid,'chapters':self.selected,'review_mode':'combined','config':{'backend':'chat','model':'test','task':'review_chapters','input_presentation':'markdown','term_analysis':True}})
   snap=json.loads(self.store.db.execute('SELECT a.parent FROM manual_analysis m JOIN analysis_plans a ON a.id=m.plan WHERE m.job=?',(job['id'],)).fetchone()[0])
  self.assertEqual(snap['mode'],'combined');self.assertNotIn('_render',snap)
  self.assertEqual(review.prepare(self.store,self.bid,self.selected,80000,[])['mode'],'selective')
