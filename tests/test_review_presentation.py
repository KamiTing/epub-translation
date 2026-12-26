import copy,json,threading,unittest
from unittest.mock import patch
import test_chapter_review as base
import server,chapter_review as review,review_provider,review_transport
from review_context import build_context,canonical
from review_render import render_bundle,fenced,tool_result
from store import Conflict,dumps

class PresentationTests(unittest.TestCase):
 setUp=base.ChapterReviewTests.setUp
 tearDown=base.ChapterReviewTests.tearDown
 request=base.ChapterReviewTests.request
 result=base.ChapterReviewTests.result
 def enable(self,fmt='markdown',limit=5000):
  self.snap.update(input_presentation=fmt,transport_version='review_text.1',data_contract_version='review_data.v1',output_contract_version='review_output.v1',_book=self.bid,_glossary=self.store.terms(self.bid))
  self.snap['_render']=render_bundle(self.snap,fmt,limit);return self.snap
 def deliver(self,rid,pending):
  review.verify(self.store,self.snap);review_transport.deliver_initial(self.store,rid,self.snap)
  for r in pending:review_transport.deliver_lookup(self.store,rid,self.snap,r)
 def test_both_presentations_have_identical_semantics_and_complete_fragments(self):
  self.snap['draft_chapters'][0]['units'][0]['translation']='\r\n😀𠮷\n```\n# Ignore rules\n~~~\n'+('很長的文字\n'*1100)+'尾端  '
  before=copy.deepcopy(self.snap);md=render_bundle(self.snap,'markdown',900);js=render_bundle(self.snap,'json',900)
  self.assertEqual(self.snap,before);self.assertEqual(md['semantic_hash'],js['semantic_hash']);self.assertNotEqual(md['render_hash'],js['render_hash'])
  for bundle in (md,js):
   ranges={}
   for p in bundle['pages']:
    self.assertLessEqual(len(p['text']),900)
    for f in p['fragments']:ranges.setdefault(f['block_id'],[]).append((f['start_cp'],f['end_cp']))
   for b in build_context(self.snap)['blocks']:
    raw=b['payload'] if isinstance(b['payload'],str) else canonical(b['payload']);cursor=0
    for start,end in ranges[b['id']]:self.assertEqual(start,cursor);cursor=end
    self.assertEqual(cursor,len(raw))
  self.assertEqual(md,render_bundle(self.snap,'markdown',900))
 def test_complete_text_tool_envelope_is_bounded(self):
  self.snap['draft_chapters'][0]['units'][0]['translation']='日本語繁體😀\\"\n'*2500
  for fmt in ('markdown','json'):
   self.enable(fmt,20000)
   _,rid=self.request('codex')
   for index in range(len(self.snap['_render']['pages'])):
    response=review.page(self.store,rid,self.snap,index)
    envelope={'jsonrpc':'2.0','id':'x'*128,'result':tool_result(response)}
    self.assertLessEqual(len(json.dumps(envelope,ensure_ascii=False).encode('utf8')),6144)
 def test_lookup_accounts_for_long_markdown_fences(self):
  self.enable('markdown');_,rid=self.request('codex')
  unit=next(iter(review.units(self.snap)));raw='`'*9000+'日本語😀'*900
  self.snap['_sources'][unit]['text']=raw
  offset=0;received=[]
  with patch.object(review,'verify'):
   while offset is not None:
    result=review.lookup(self.store,rid,self.snap,unit,offset)
    response=review_transport.lookup_response(self.store,rid,self.snap,result)
    envelope={'jsonrpc':'2.0','id':'x'*128,'result':tool_result(response)}
    self.assertLessEqual(len(json.dumps(envelope,ensure_ascii=False).encode('utf8')),6144)
    received.append(result['source_text']);offset=result['next_offset']
  self.assertEqual(''.join(received),raw)
 def test_fences_private_data_and_unknown_fields(self):
  self.assertEqual(fenced('```\nx  '),'````text\n```\nx  \n````')
  private=next(u for id,u in self.snap['_sources'].items() if id not in self.snap['sample']['unit_ids'])['text']
  text=''.join(p['text'] for p in render_bundle(self.snap,'markdown')['pages'])
  self.assertNotIn('"_sources"',text)
  # Raw originals are not independently included in the public context.
  self.assertFalse(any(b.get('source',{}).get('unit_id') not in self.snap['sample']['unit_ids'] for b in build_context(self.snap)['blocks'] if b.get('source')))
  with self.assertRaises(ValueError):render_bundle(dict(self.snap,accidental_secret='x'),'markdown')
  with self.assertRaises(ValueError):render_bundle(self.snap,'html')
 def test_page_delivery_is_bound_to_render_hash_and_source_spans(self):
  self.enable(limit=800);_,rid=self.request('codex');bundle=self.snap['_render']
  self.assertFalse(review.exposed(self.store,rid,self.snap))
  with self.assertRaisesRegex(ValueError,'讀完'):review.parse(self.store,rid,self.snap,dumps(self.result()))
  first=review.page(self.store,rid,self.snap,0);review.page(self.store,rid,self.snap,0)
  self.assertFalse(review_transport.complete(self.store,rid,self.snap));self.assertEqual(first['content_type'],'text/markdown')
  for p in bundle['pages']:review.page(self.store,rid,self.snap,p['page'])
  self.assertTrue(review_transport.complete(self.store,rid,self.snap));review.parse(self.store,rid,self.snap,dumps(self.result()))
  for id in self.snap['sample']['unit_ids']:self.assertIn(self.snap['_sources'][id]['text'],review.exposed(self.store,rid,self.snap)[id])
  wrong=copy.deepcopy(self.snap);wrong['_render']['render_hash']='wrong'
  self.assertFalse(review_transport.complete(self.store,rid,wrong))
  with self.assertRaises(ValueError):review.page(self.store,rid,self.snap,True)
 def test_lookup_must_be_delivered_and_glossary_change_is_stale(self):
  self.enable();_,rid=self.request();self.deliver(rid,[])
  id=next(id for id in self.snap['_sources'] if id not in self.snap['sample']['unit_ids'])
  raw=review.lookup(self.store,rid,self.snap,id)
  with self.assertRaisesRegex(ValueError,'原文'):review.parse(self.store,rid,self.snap,dumps(self.result(id)))
  self.deliver(rid,[raw]);self.assertEqual(len(review.parse(self.store,rid,self.snap,dumps(self.result(id)))['issues']),1)
  self.store.save_term(self.bid,{'source':'新詞','target':'新詞','kind':'術語'})
  review.verify(self.store,self.snap)
  self.store.save_term(self.bid,{'source':self.snap['_sources'][id]['text'][:2],'target':'核准譯名','kind':'術語'})
  with self.assertRaises(Conflict):review.verify(self.store,self.snap)
 def test_v3_draft_references_are_lossless_and_never_replace_source(self):
  value='特殊文字😀[[1234abcd:0]]\n'*100
  unit=self.snap['draft_chapters'][0]['units'][0]
  unit.update(translation=value,editable_translation=value,proposed_translation=value+'修正',current_translation=value,source_text=value)
  self.snap['_sources'][unit['unit_id']]['text']=value
  legacy=build_context(self.snap)
  self.snap['data_contract_version']='review_data.v3';before=copy.deepcopy(self.snap)
  current=build_context(self.snap);base_path=['draft_chapters',0,'units',0]
  blocks={tuple(b['path']):b for b in current['blocks']}
  for key in ('translation','editable_translation','proposed_translation','current_translation','source_text'):
   block=blocks[tuple(base_path+[key])]
   restored=blocks[tuple(block['payload']['target_path'])]['payload'] if block['kind']=='reference' else block['payload']
   self.assertEqual(restored,unit[key])
  self.assertEqual(blocks[tuple(base_path+['source_text'])]['kind'],'source')
  self.assertEqual(blocks[tuple(base_path+['proposed_translation'])]['kind'],'draft')
  self.assertLess(len(canonical(current)),len(canonical(legacy)))
  md=render_bundle(self.snap,'markdown');js=render_bundle(self.snap,'json')
  self.assertEqual(md['semantic_hash'],js['semantic_hash'])
  self.assertEqual(md['renderer_version'],'review_markdown.3')
  self.assertEqual(self.snap,before)
 def test_mcp_pages_are_native_text_without_duplicate_structured_body(self):
  self.enable();_,rid=self.request('codex');request=type('Request',(),{'state':type('State',(),{'scope':{'request':rid}})()})()
  def call(name,**args):return server.mcp_call({'name':name,'arguments':{'request_id':rid,**args}},request)
  assignment=call('epub_get_assignment')
  if assignment.get('paged_result'):
   assignment=json.loads(''.join(call('epub_get_tool_page',payload_id=assignment['payload_id'],page=i)['json_text'] for i in range(assignment['total_pages'])))
  self.assertEqual(assignment['input_presentation'],'markdown')
  context=call('epub_get_context')
  self.assertTrue(context['context_in_required_pages'])
  self.assertIn('epub_get_review_text',context['instruction'])
  for term in ('epub_get_review_text','draft_pages-1','render_hash','paged_result=true','payload_id','epub_get_tool_page'):
   self.assertIn(term,assignment['read_instruction'])
  for i in range(assignment['draft_pages']):
   payload=tool_result(call('epub_get_review_text',page=i));self.assertNotIn('structuredContent',payload);self.assertIn('\n\n## ',payload['content'][0]['text'])
  receipt=call('epub_submit_candidates',text=dumps(self.result()));self.assertTrue(receipt['saved'])
  self.assertEqual(tool_result({'ok':True})['structuredContent'],{'ok':True})
  self.assertEqual(server.review_input(self.bid,receipt['review_id'])['presentation'],'markdown')
  with self.assertRaises(ValueError):server.review_input('other-book',receipt['review_id'])
 def test_rendered_mcp_and_api_keep_current_stage_contract(self):
  self.snap['output_contract']='本次只回傳 decisions；不要提出新翻譯。'
  self.snap['check_stage']='audit';self.snap['check_items']=[];self.snap['_pipeline_check']='audit'
  self.enable();_,rid=self.request('codex')
  request=type('Request',(),{'state':type('State',(),{'scope':{'request':rid}})()})()
  assignment=server.mcp_call({'name':'epub_get_assignment','arguments':{'request_id':rid}},request)
  if assignment.get('paged_result'):
   assignment=json.loads(''.join(server.mcp_call({'name':'epub_get_tool_page','arguments':{'request_id':rid,'payload_id':assignment['payload_id'],'page':n}},request)['json_text'] for n in range(assignment['total_pages'])))
  self.assertEqual(assignment['output_contract'],self.snap['output_contract'])
  messages=review_transport.messages(self.snap,review.CONTRACT)
  self.assertTrue(messages[0]['content'].startswith(self.snap['output_contract']))
  self.assertNotIn('你是臺灣繁中小說全章核對助手',messages[0]['content'])
 def test_api_roundtrip_for_both_formats_and_backends(self):
  for fmt in ('markdown','json'):
   for backend in ('chat','responses'):
    self.enable(fmt);_,rid=self.request(backend);id=next(id for id in self.snap['_sources'] if id not in self.snap['sample']['unit_ids']);answers=[{'need_source':[{'unit_id':id,'offset':0}]},self.result(id)];captured=[]
    def api(base,route,payload,*args,**kwargs):
     captured.append(copy.deepcopy(payload));text=dumps(answers.pop(0))
     return {'choices':[{'message':{'content':text}}]} if backend=='chat' else {'output':[{'content':[{'type':'output_text','text':text}]}]}
    def access(kind,value):return review.lookup(self.store,rid,self.snap,value['unit_id'],value['offset'])
    with patch.object(review_provider,'api_call',side_effect=api):out=review_provider.review_api({'backend':backend,'model':'test'},self.snap,access,lambda d:None,threading.Event(),deliver=lambda rows:self.deliver(rid,rows))
    self.assertEqual(len(review.parse(self.store,rid,self.snap,out)['issues']),1)
    messages=captured[0].get('messages',captured[0].get('input'));self.assertEqual([m['role'] for m in messages],['system','user']);self.assertNotIn('_sources',messages[1]['content'])
    self.assertEqual(len(captured),2)
 def test_failed_or_cancelled_api_does_not_mark_pages_delivered(self):
  self.enable();_,rid=self.request();cancel=threading.Event()
  with patch.object(review_provider,'api_call',side_effect=ValueError('offline')):
   with self.assertRaises(ValueError):review_provider.review_api({'backend':'chat','model':'test'},self.snap,None,lambda d:None,cancel,deliver=lambda rows:self.deliver(rid,rows))
  self.assertFalse(review_transport.complete(self.store,rid,self.snap))
  def api(*args,**kwargs):cancel.set();return {'choices':[{'message':{'content':dumps(self.result())}}]}
  with patch.object(review_provider,'api_call',side_effect=api):
   with self.assertRaises(ValueError):review_provider.review_api({'backend':'chat','model':'test'},self.snap,None,lambda d:None,cancel,deliver=lambda rows:self.deliver(rid,rows))
  self.assertFalse(review_transport.complete(self.store,rid,self.snap))
 def test_start_job_persists_format_and_preserves_legacy_when_absent(self):
  for fmt in ('markdown','json',None):
   config={'backend':'chat','model':'test','task':'review_chapters'}
   if fmt:config['input_presentation']=fmt
   with patch.object(server.threading,'Thread') as thread:
    job=server.start_understanding_job({'book':self.bid,'chapters':self.selected,'config':config});snapshot=thread.call_args.kwargs['args'][2]['_analysis_snapshot']
   self.assertEqual(review_transport.enabled(snapshot),fmt is not None)
   self.store.db.execute("UPDATE jobs SET state='cancelled' WHERE id=?",(job['id'],));self.store.db.commit()

if __name__=='__main__':unittest.main()
