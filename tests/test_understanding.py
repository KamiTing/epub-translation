import json,pathlib,sys,tempfile,threading,time,unittest
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
ROOT=pathlib.Path(__file__).resolve().parent.parent;sys.path.insert(0,str(ROOT/'core'))
import server,understanding
from store import Store,Conflict,uid,dumps
from providers import translate_api
from understanding_fixture import fixture,response

class UnderstandingTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.previous=server.store;self.store=Store(self.tmp.name);server.store=self.store
        self.bid=self.store.import_book(fixture(),'ja','source');self.index=understanding.chapter_index(self.store,self.bid);self.chapters=[c['id'] for c in self.index if c['title'] in ('出発','真相')]
        self.snapshot=understanding.prepare(self.store,self.bid,self.chapters,80000,[])
    def tearDown(self):server.store=self.previous;self.store.db.close();self.tmp.cleanup()
    def request(self,backend='chat'):
        jid,rid=uid(),uid();anchor=next(iter(self.snapshot['source_hashes']))
        with self.store.db:
            self.store.db.execute('INSERT INTO jobs(id,book,config,state,total,created) VALUES(?,?,?,?,?,?)',(jid,self.bid,dumps({'backend':backend,'model':'long','task':'understand_chapters'}),'running',1,time.time()))
            self.store.db.execute('INSERT INTO requests VALUES(?,?,?,?,?,NULL)',(rid,jid,0,anchor,dumps(self.snapshot)))
        return jid,rid
    def result(self):
        jid,rid=self.request();receipt=server.submit(rid,dumps(response(self.snapshot)));return jid,rid,receipt
    def test_full_multi_chapter_input_has_last_line_and_more_than_twenty_units(self):
        self.assertEqual([c['chapter'] for c in self.snapshot['source_chapters']],self.chapters)
        self.assertGreater(len(self.snapshot['source_hashes']),20)
        self.assertIn('銀の夜明け',self.snapshot['source_chapters'][-1]['units'][-1]['source_text'])
        with self.assertRaises(ValueError):understanding.prepare(self.store,self.bid,self.chapters,1000,[])
        for ids in ([999],[],[self.chapters[0]]*2,[True]):
            with self.assertRaises(ValueError):understanding.prepare(self.store,self.bid,ids,80000,[])
    def test_context_and_terms_stay_pending_and_do_not_touch_translation(self):
        jid,rid,r=self.result();self.assertEqual(server.submit(rid,dumps(response(self.snapshot))),r)
        self.assertFalse(understanding.approved_context(self.store,self.bid));self.assertFalse(self.store.terms(self.bid))
        p=self.store.catalog_proposals(self.bid)[0];self.assertEqual(p['analysis'],r['understanding_id']);self.assertGreater(p['occurrences'],1)
        self.assertFalse(self.store.rows('SELECT * FROM revisions'));self.assertEqual(self.store.db.execute('SELECT done FROM jobs WHERE id=?',(jid,)).fetchone()[0],1)
    def test_approved_context_is_chapter_scoped_and_frozen_then_can_be_disabled(self):
        jid,rid,r=self.result();aid=r['understanding_id'];understanding.revise(self.store,self.bid,aid,{'action':'accept','version':0})
        frozen=understanding.approved_context(self.store,self.bid)
        self.assertEqual(set(frozen),set(map(str,self.chapters)))
        u=self.store.unit(next(iter(self.snapshot['source_hashes'])))
        a=server.assignment('',0,u,{'language':'ja','chapter_contexts':frozen},[])
        # Approval keeps the multi-chapter analysis in the editor. Its later
        # revelations cannot be sent with the opening unit of the first chapter.
        self.assertIsNone(a['chapter_context'])
        self.assertNotIn('previous_chapter_summary',a)
        self.assertEqual(frozen[str(u['chapter'])]['analysis_id'],aid)
        u2=self.store.units(self.bid,self.chapters[-1])['items'][0]
        later=server.assignment('',0,u2,{'language':'ja','chapter_contexts':frozen},[])
        self.assertIsNone(later['chapter_context'])
        self.assertNotIn('previous_chapter_summary',later)
        understanding.revise(self.store,self.bid,aid,{'action':'disable','version':1});self.assertFalse(understanding.approved_context(self.store,self.bid));self.assertTrue(frozen)
    def test_edit_reverts_approval_and_rejects_stale_or_cross_book_changes(self):
        _,_,r=self.result();aid=r['understanding_id'];understanding.revise(self.store,self.bid,aid,{'action':'accept','version':0})
        data=understanding.list_results(self.store,self.bid)[0]['content'];data['overview']='人工修正的大綱'
        understanding.revise(self.store,self.bid,aid,{'action':'edit','version':1,'content':data})
        self.assertFalse(understanding.approved_context(self.store,self.bid))
        self.assertEqual(understanding.list_results(self.store,self.bid)[0]['content']['overview'],'人工修正的大綱')
        with self.assertRaises(Conflict):understanding.revise(self.store,self.bid,aid,{'action':'accept','version':0})
        with self.assertRaises(ValueError):understanding.revise(self.store,'other',aid,{'action':'accept','version':2})
    def test_missing_chapter_or_ungrounded_terms_are_rejected_atomically(self):
        good=response(self.snapshot)
        for mutate in (lambda x:x['chapters'].pop(),lambda x:x['relationships'][0].update(evidence='捏造關係'),lambda x:x['terms'][0].update(unit_id='other'),lambda x:x['terms'][0].update(aliases=['原文不存在'])):
            jid,rid=self.request();bad=json.loads(dumps(good));mutate(bad)
            with self.assertRaises(ValueError):server.submit(rid,dumps(bad))
            self.assertFalse(understanding.list_results(self.store,self.bid));self.assertFalse(self.store.catalog_proposals(self.bid));self.assertEqual(self.store.db.execute('SELECT done FROM jobs WHERE id=?',(jid,)).fetchone()[0],0)
    def test_change_to_last_source_and_cancel_prevent_results(self):
        jid,rid=self.request();last=self.store.unit(list(self.snapshot['source_hashes'])[-1]);last['source_sha256']='changed'
        with self.store.db:self.store.db.execute('UPDATE units SET data=? WHERE id=?',(dumps(last),last['id']))
        with self.assertRaises(Conflict):server.submit(rid,dumps(response(self.snapshot)))
        with self.store.db:self.store.db.execute("UPDATE jobs SET epoch=1,state='cancelled' WHERE id=?",(jid,))
        with self.assertRaises(Conflict):server.submit(rid,dumps(response(self.snapshot)))
        self.assertFalse(understanding.list_results(self.store,self.bid))
    def test_codex_must_fetch_all_scoped_pages_before_submission(self):
        jid,rid=self.request('codex');request=type('Request',(),{'state':type('State',(),{'scope':{'request':rid}})()})()
        def call(name,**kw):return server.mcp_call({'name':name,'arguments':{'request_id':rid,**kw}},request)
        assignment=call('epub_get_assignment')
        if assignment.get('paged_result'):
            with self.assertRaisesRegex(ValueError,'未讀頁面'):server.submit(rid,dumps(response(self.snapshot)))
            assignment=json.loads(''.join(call('epub_get_tool_page',payload_id=assignment['payload_id'],page=i)['json_text'] for i in range(assignment['total_pages'])))
        self.assertNotIn('source_chapters',assignment);self.assertGreater(assignment['source_pages'],1)
        with self.assertRaises(ValueError):server.submit(rid,dumps(response(self.snapshot)))
        obtained=[]
        for page in range(assignment['source_pages']):obtained.extend(call('epub_get_analysis_text',page=page)['items'])
        self.assertIn('銀の夜明け',obtained[-1]['source_text']);self.assertTrue(server.submit(rid,dumps(response(self.snapshot)))['saved'])
        with self.assertRaises(ValueError):call('epub_get_analysis_text',page=assignment['source_pages'])
    def test_start_job_uses_one_long_assignment_and_never_persists_key(self):
        body={'book':self.bid,'chapters':self.chapters,'config':{'backend':'chat','model':'long-only','api_key':'test-secret','task':'understand_chapters'}}
        with patch.object(server.threading,'Thread') as thread:
            result=server.start_job(body);args=thread.call_args.kwargs['args'];self.assertEqual(len(args[1]),1);self.assertEqual(args[2]['model'],'long-only');self.assertIn('_analysis_snapshot',args[2])
        saved=self.store.db.execute('SELECT config,total FROM jobs WHERE id=?',(result['id'],)).fetchone();self.assertNotIn('test-secret',saved['config']);self.assertEqual(saved['total'],1)
    def test_both_api_adapters_receive_complete_chapters_and_return_analysis_json(self):
        captured=[]
        class Mock(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                payload=json.loads(self.rfile.read(int(self.headers['Content-Length'])));prompt=payload.get('input') or payload['messages'][0]['content'];snap=json.loads(prompt.split('\n',1)[1]);captured.append(snap)
                text=dumps(response(snap));body={'choices':[{'message':{'content':text}}]} if 'messages' in payload else {'output':[{'content':[{'type':'output_text','text':text}]}]};raw=dumps(body).encode();self.send_response(200);self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
        mock=ThreadingHTTPServer(('127.0.0.1',0),Mock);threading.Thread(target=mock.serve_forever,daemon=True).start()
        try:
            for backend in ('chat','responses'):
                text=translate_api({'backend':backend,'base_url':f'http://127.0.0.1:{mock.server_port}/v1','model':'long'},self.snapshot);understanding.parse(text,self.snapshot)
            self.assertEqual(len(captured),2)
            for snap in captured:self.assertIn('銀の夜明け',snap['source_chapters'][-1]['units'][-1]['source_text'])
        finally:mock.shutdown();mock.server_close()


    def test_standalone_relationship_enters_review_and_history_survives_edit(self):
        import review_state
        _,_,r=self.result();aid=r['understanding_id']
        item=next(i for i in review_state.issues(self.store,self.bid)['items'] if i['kind']=='relationship')
        review_state.decide(self.store,self.bid,item['id'],{'action':'confirm','basis':item['basis'],'decision_version':item['decision_version'],'note':'核對原文明示'})
        self.assertTrue(review_state.human_context(self.store,self.bid,max(self.chapters))['items'])
        content=understanding.list_results(self.store,self.bid)[0]['content'];content['relationships'][0]['description']='重新整理關係描述'
        understanding.revise(self.store,self.bid,aid,{'action':'edit','version':0,'content':content})
        self.assertFalse(review_state.human_context(self.store,self.bid,max(self.chapters))['items'])
        log=review_state.decision_log(self.store,self.bid);self.assertEqual(log['total'],1);self.assertFalse(log['items'][0]['still_valid']);self.assertEqual(log['items'][0]['note'],'核對原文明示')

if __name__=='__main__':unittest.main()
