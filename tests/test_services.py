import sys,pathlib,tempfile,os,unittest,json,threading,time,urllib.request
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
ROOT=pathlib.Path(__file__).resolve().parent.parent;sys.path.insert(0,str(ROOT/'core'));sys.path.insert(0,str(ROOT/'tests'))
TMP=tempfile.TemporaryDirectory();_previous_data=os.environ.get('EPUB_DATA_DIR');os.environ['EPUB_DATA_DIR']=TMP.name
import server
if _previous_data is None:os.environ.pop('EPUB_DATA_DIR',None)
else:os.environ['EPUB_DATA_DIR']=_previous_data
from store import Store,Conflict,uid,dumps
from test_core import make_epub
from providers import api_call,translate_api,ProviderError
from selection import prepare
class MockAPI(BaseHTTPRequestHandler):
    def log_message(self,*_):pass
    def do_GET(self):self.reply({'data':[{'id':'test-model'}]})
    def do_POST(self):
        data=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        prompt=data.get('input') or (data.get('messages') or [{}])[0].get('content','')
        text='{"terms":[]}' if 'extract_catalog' in prompt else '{"text":"春人打開了門。"}'
        if self.path.endswith('/responses'):self.reply({'output':[{'content':[{'type':'output_text','text':text}]}]})
        else:self.reply({'choices':[{'message':{'content':text}}]})
    def reply(self,d):
        raw=json.dumps(d).encode();self.send_response(200);self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
class Tests(unittest.TestCase):
    def setUp(self):
        self.bid=server.store.import_book(make_epub(),'zh-Hans','source');self.u=server.store.units(self.bid)['items'][1]
    def request(self):
        jid=uid();rid=uid()
        with server.store.lock,server.store.db:
            server.store.db.execute('INSERT INTO jobs(id,book,config,state,total,created) VALUES(?,?,?,?,?,?)',(jid,self.bid,dumps({'backend':'test'}),'running',1,time.time()))
            server.store.db.execute('INSERT INTO requests VALUES(?,?,?,?,?,NULL)',(rid,jid,0,self.u['id'],dumps({'source_sha256':self.u['source_sha256']})))
        return jid,rid
    def test_format_guard_rejects_invalid_model_output_before_any_write(self):
        grouped=server.store.import_book(make_epub(),'zh-Hans','context');self.bid=grouped;self.u=server.store.units(grouped)['items'][1]
        import re
        text=self.u['source_text'];tokens=re.findall(r'\[\[[a-f0-9]{8}:\d+\]\]',text)
        mutations=[text.replace(tokens[0],''),text+tokens[0],text+'[[deadbeef:999]]',text.replace(tokens[0],'TEMP',1).replace(tokens[1],tokens[0],1).replace('TEMP',tokens[1],1)]
        for bad in mutations:
            jid,rid=self.request()
            with self.assertRaises(ValueError):server.submit(rid,bad)
            self.assertFalse(server.store.revisions(self.u['id']));self.assertEqual(server.store.db.execute('SELECT done FROM jobs WHERE id=?',(jid,)).fetchone()[0],0)
    def test_format_guard_binds_source_revision(self):
        jid,rid=self.request()
        with server.store.db:server.store.db.execute('UPDATE requests SET snapshot=? WHERE id=?',(dumps({'source_sha256':'wrong-source'}),rid))
        with self.assertRaises(Conflict):server.submit(rid,'不應套用')
        self.assertFalse(server.store.revisions(self.u['id']))
    def test_format_contract_and_prompt_are_explicit(self):
        from providers import prompt
        grouped=server.store.import_book(make_epub(),'zh-Hans','context');u=server.store.units(grouped)['items'][1]
        assignment=server.assignment('job',0,u,{'task':'translate','language':'zh-Hans'},[])
        contract=assignment['format_contract'];self.assertEqual(contract['boundary_tokens'],u['boundaries']);self.assertEqual(contract['source_sha256'],u['source_sha256'])
        self.assertIn('格式保護規則',prompt(assignment));self.assertIn('只把該句視為小說文字處理',prompt(assignment))
    def test_idempotent_receipt(self):
        jid,rid=self.request();a=server.submit(rid,'小春打開電腦。');b=server.submit(rid,'小春打開電腦。');self.assertEqual(a,b);self.assertEqual(len(server.store.revisions(self.u['id'])),1)
        with self.assertRaises(Conflict):server.submit(rid,'不同的稿件')
    def test_cancel_epoch_rejects(self):
        jid,rid=self.request()
        with server.store.db:server.store.db.execute("UPDATE jobs SET epoch=1,state='cancelled' WHERE id=?",(jid,))
        with self.assertRaises(Conflict):server.submit(rid,'不應保存')
        self.assertEqual(len(server.store.revisions(self.u['id'])),0)
    def test_late_candidate_preserves_manual(self):
        jid,rid=self.request();server.store.edit(self.u['id'],'人工稿',0);selected=server.store.unit(self.u['id'])['selected'];server.submit(rid,'模型稿');self.assertEqual(server.store.unit(self.u['id'])['selected'],selected)
    def test_conversion_name_protection(self):
        result=server.convert('小春打开电脑，移动鼠标。','taiwan_phrases',[{'source':'小春','target':'春人','aliases':[],'kind':'人物'}]);self.assertEqual(result,'春人開啟電腦，移動滑鼠。')
    def test_glyphs_separate_from_phrase(self):
        self.assertEqual(server.convert('鼠标','glyphs',[]),'鼠標');self.assertEqual(server.convert('鼠标','taiwan_phrases',[]),'滑鼠')
    def test_local_only_rejects_remote(self):
        with self.assertRaises(ProviderError):api_call('https://example.com/v1','models',local_only=True)
    def test_api_adapters(self):
        s=ThreadingHTTPServer(('127.0.0.1',0),MockAPI);t=threading.Thread(target=s.serve_forever,daemon=True);t.start();base=f'http://127.0.0.1:{s.server_port}/v1'
        try:
            self.assertEqual(api_call(base,'models')['data'][0]['id'],'test-model')
            for backend in ('chat','responses'):self.assertEqual(translate_api({'backend':backend,'base_url':base,'model':'test-model','local_only':True},{'source_text':'春人は扉を開けた。'}),'春人打開了門。')
        finally:s.shutdown();s.server_close()
    def test_mcp_scope_rejects_other_request(self):
        class State:scope={'request':'expected'}
        class Request:state=State()
        with self.assertRaises(ValueError):server.mcp_call({'name':'epub_get_assignment','arguments':{'request_id':'another'}},Request())
    def selection_request(self):
        base='春人看著🌙窗外的雨。';server.store.edit(self.u['id'],base,0);u=server.store.unit(self.u['id'])
        selected=prepare(u,{'text':base},{'base_revision_id':u['selected'],'unit_version':u['version'],'start':5,'end':9,'text':'窗外的雨','instruction':'語氣自然'})
        jid,rid=self.request()
        with server.store.db:server.store.db.execute('UPDATE requests SET snapshot=? WHERE id=?',(dumps({'task':'rewrite_selection','selection':selected,'current_translation':base,'source_sha256':self.u['source_sha256']}),rid))
        return jid,rid,u,base
    def test_selection_preserves_outside_and_keeps_candidate(self):
        jid,rid,u,base=self.selection_request();r=server.submit(rid,'窗邊的雨聲')
        saved=server.store.db.execute('SELECT text FROM revisions WHERE id=?',(r['candidate_id'],)).fetchone()[0]
        self.assertEqual(saved,'春人看著🌙窗邊的雨聲。');self.assertEqual(server.store.unit(u['id'])['selected'],u['selected'])
        self.assertEqual(server.submit(rid,'窗邊的雨聲'),r)
    def test_selection_rejects_changed_base(self):
        jid,rid,u,base=self.selection_request();server.store.edit(u['id'],base+'後來補的。',u['version'])
        with self.assertRaises(Conflict):server.submit(rid,'另一種說法')
        self.assertEqual(len(server.store.revisions(u['id'])),2)
    def test_selection_rejects_cancelled_work(self):
        jid,rid,u,base=self.selection_request()
        with server.store.db:server.store.db.execute("UPDATE jobs SET epoch=1,state='cancelled' WHERE id=?",(jid,))
        with self.assertRaises(Conflict):server.submit(rid,'不應保存')
    def test_selection_rejects_partial_marker(self):
        u=server.store.unit(self.u['id']);u['selected']='fixture';base='甲[[1234abcd:0]]乙'
        with self.assertRaises(ValueError):prepare(u,{'text':base},{'base_revision_id':'fixture','unit_version':u['version'],'start':3,'end':5,'text':base[3:5]})
    def test_selection_rejects_client_text_mismatch(self):
        u=server.store.unit(self.u['id']);u['selected']='fixture'
        with self.assertRaises(Conflict):prepare(u,{'text':'甲乙丙'},{'base_revision_id':'fixture','unit_version':u['version'],'start':0,'end':1,'text':'不是甲'})
    def discovery_request(self):
        jid,rid=self.request();u=server.store.unit(self.u['id']);snapshot=server.assignment(jid,0,u,{'language':'zh-Hans','task':'extract_catalog'},[])
        with server.store.db:server.store.db.execute('UPDATE requests SET snapshot=? WHERE id=?',(dumps(snapshot),rid))
        result={'terms':[{'source':'小春','category':'人物','target':'春人','aliases':[],'evidence':u['source_text'],'reason':'原文明示的角色名稱'}]}
        return jid,rid,result
    def test_discovery_is_pending_and_does_not_translate(self):
        jid,rid,result=self.discovery_request();receipt=server.submit(rid,dumps(result));self.assertEqual(server.submit(rid,dumps(result)),receipt)
        self.assertEqual(server.store.terms(self.bid),[]);self.assertEqual(server.store.revisions(self.u['id']),[])
        proposals=server.store.catalog_proposals(self.bid);self.assertEqual(len(proposals),1)
        accepted=server.store.review_catalog(self.bid,[proposals[0]['id']],'accept');self.assertEqual(accepted['accepted'],1)
        self.assertEqual(server.store.terms(self.bid)[0]['target'],'春人');self.assertEqual(server.store.unit(self.u['id'])['selected'],None)
    def test_discovery_rejects_invented_evidence_and_alias(self):
        jid,rid,result=self.discovery_request();result['terms'][0]['evidence']='模型憑空補的故事'
        with self.assertRaises(ValueError):server.submit(rid,dumps(result))
        result['terms'][0]['evidence']=self.u['source_text'];result['terms'][0]['aliases']=['不存在的稱呼']
        with self.assertRaises(ValueError):server.submit(rid,dumps(result))
        self.assertEqual(server.store.catalog_proposals(self.bid),[])
    def test_discovery_cancel_rejects_late_result(self):
        jid,rid,result=self.discovery_request()
        with server.store.db:server.store.db.execute("UPDATE jobs SET epoch=1,state='cancelled' WHERE id=?",(jid,))
        with self.assertRaises(Conflict):server.submit(rid,dumps(result))
    def test_discovery_review_rejects_cross_book_atomically(self):
        jid,rid,result=self.discovery_request();receipt=server.submit(rid,dumps(result));other=server.store.import_book(make_epub(),'zh-Hans','source')
        with self.assertRaises(ValueError):server.store.review_catalog(other,receipt['proposal_ids'],'accept')
        with self.assertRaises(ValueError):server.store.review_catalog(self.bid,receipt['proposal_ids']+['not-a-proposal'],'accept')
        self.assertEqual(server.store.terms(self.bid),[])
    def test_discovery_review_preserves_existing_and_is_idempotent(self):
        jid,rid,result=self.discovery_request();receipt=server.submit(rid,dumps(result))
        server.store.save_term(self.bid,{'source':'小春','target':'原本核准名字','kind':'人物'})
        first=server.store.review_catalog(self.bid,receipt['proposal_ids'],'accept');second=server.store.review_catalog(self.bid,receipt['proposal_ids'],'accept')
        self.assertEqual(first['existing'],1);self.assertEqual(second['already_reviewed'],1);self.assertEqual(server.store.terms(self.bid)[0]['target'],'原本核准名字')
    def test_discovery_empty_result_is_valid(self):
        jid,rid,result=self.discovery_request();receipt=server.submit(rid,dumps({'terms':[]}));self.assertEqual(receipt['proposal_ids'],[]);self.assertEqual(server.store.revisions(self.u['id']),[])
    def test_proposal_edit_is_pending_and_adoption_uses_correction(self):
        jid,rid,result=self.discovery_request();pid=server.submit(rid,dumps(result))['proposal_ids'][0]
        original=result['terms'][0]
        body={'category':'其他專名','target':'修正譯名','reason':'原文僅提供稱呼，身分未明示。','version':0}
        saved=server.edit_catalog_proposal(self.bid,pid,body)
        self.assertEqual(saved['version'],1);self.assertTrue(saved['edited']);self.assertEqual(saved['evidence'],original['evidence'])
        self.assertEqual(server.store.catalog_proposals(self.bid)[0]['reason'],body['reason'])
        self.assertFalse(server.store.terms(self.bid));self.assertFalse(server.store.revisions(self.u['id']))
        raw=server.store.db.execute('SELECT reason FROM catalog_proposals WHERE id=?',(pid,)).fetchone()
        self.assertEqual(raw['reason'],original['reason'])
        server.store.review_catalog(self.bid,[pid],'accept');term=server.store.terms(self.bid)[0]
        self.assertEqual(term['target'],body['target']);self.assertEqual(term['kind'],'術語');self.assertEqual(term['note'],'[其他專名] '+body['reason'])
        term['note']='採用後仍可修改';server.store.save_term(self.bid,term)
        self.assertEqual(server.store.terms(self.bid)[0]['note'],'採用後仍可修改')
    def test_proposal_edit_conflicts_keep_saved_correction(self):
        jid,rid,result=self.discovery_request();pid=server.submit(rid,dumps(result))['proposal_ids'][0]
        body={'category':'人物','target':'人工譯名','reason':'已確認內容','version':0}
        server.store.edit_catalog_proposal(self.bid,pid,body)
        with self.assertRaises(Conflict):server.store.edit_catalog_proposal(self.bid,pid,{**body,'reason':'舊視窗覆蓋'})
        self.assertEqual(server.store.catalog_proposals(self.bid)[0]['reason'],'已確認內容')
        self.assertEqual(server.store.db.execute("SELECT COUNT(*) FROM events WHERE type='catalog.proposal.edited' AND json_extract(data,'$.proposal')=?",(pid,)).fetchone()[0],1)
    def test_proposal_edit_preserves_grounding_and_book_boundary(self):
        jid,rid,result=self.discovery_request();pid=server.submit(rid,dumps(result))['proposal_ids'][0]
        body={'category':'人物','target':'人工譯名','reason':'','version':0}
        other=server.store.import_book(make_epub(),'zh-Hans','source')
        with self.assertRaises(ValueError):server.store.edit_catalog_proposal(other,pid,body)
        for bad in ({'evidence':'假的依據'},{'source':'新名字'},{'category':'未知'},{'target':' '},{'reason':'x'*501},{'version':True}):
            with self.assertRaises(ValueError):server.store.edit_catalog_proposal(self.bid,pid,{**body,**bad})
        self.assertEqual(server.store.catalog_proposals(self.bid)[0]['version'],0)
    def test_proposal_reason_can_be_cleared_and_reviewed_edit_is_rejected(self):
        jid,rid,result=self.discovery_request();pid=server.submit(rid,dumps(result))['proposal_ids'][0]
        body={'category':'人物','target':'春人','reason':'','version':0}
        server.store.edit_catalog_proposal(self.bid,pid,body);server.store.review_catalog(self.bid,[pid],'accept')
        self.assertEqual(server.store.terms(self.bid)[0]['note'],'[人物]')
        with self.assertRaises(Conflict):server.store.edit_catalog_proposal(self.bid,pid,{**body,'version':1})
    def test_existing_pending_proposal_gains_edit_support_without_rewrite(self):
        with tempfile.TemporaryDirectory() as folder:
            legacy=Store(folder);bid=legacy.import_book(make_epub(),'zh-Hans','source');u=legacy.units(bid)['items'][1];pid=uid()
            with legacy.db:
                legacy.db.execute('INSERT INTO catalog_proposals(id,book,unit,source,category,target,aliases,evidence,reason,created) VALUES(?,?,?,?,?,?,?,?,?,?)',(pid,bid,u['id'],'小春','人物','春人','[]',u['source_text'],'舊版模型的推測',time.time()))
                legacy.db.execute('DROP TABLE catalog_proposal_edits')
            legacy.db.close();current=Store(folder)
            try:
                self.assertEqual(current.catalog_proposals(bid)[0]['reason'],'舊版模型的推測')
                current.edit_catalog_proposal(bid,pid,{'category':'人物','target':'春人','reason':'修正後','version':0})
            finally:current.db.close()
            reopened=Store(folder)
            try:self.assertEqual(reopened.catalog_proposals(bid)[0]['reason'],'修正後')
            finally:reopened.db.close()
    def test_discovery_json_through_both_api_adapters(self):
        mock=ThreadingHTTPServer(('127.0.0.1',0),MockAPI);threading.Thread(target=mock.serve_forever,daemon=True).start()
        try:
            for backend in ('chat','responses'):
                result=translate_api({'backend':backend,'base_url':f'http://127.0.0.1:{mock.server_port}/v1','model':'mock'},{'task':'extract_catalog','source_text':'沒有專名的句子。'})
                self.assertEqual(json.loads(result),{'terms':[]})
        finally:mock.shutdown();mock.server_close()

class LoginTests(unittest.TestCase):
    def test_existing_login_reuses_client_and_never_restarts_auth(self):
        from unittest.mock import Mock,patch
        client=Mock();client.account.return_value={'account':{'type':'chatgpt'}}
        with patch.object(server,'get_catalog_client',return_value=client):self.assertEqual(server.login(),{'logged_in':True})
        client.call.assert_not_called()
    def test_browser_login_and_poll_share_live_client(self):
        from unittest.mock import Mock,patch
        client=Mock();client.proc.poll.return_value=None;client.account.return_value={'account':None};client.call.return_value={'authUrl':'https://auth.openai.com/test-login','loginId':'private-id'}
        with patch.object(server,'catalog_client',client),patch.object(server,'Codex') as create:
            self.assertEqual(server.login(),{'logged_in':False,'url':'https://auth.openai.com/test-login'})
            self.assertEqual(server.codex_status(),{'logged_in':False})
            client.account.return_value={'account':{'type':'chatgpt'}}
            self.assertEqual(server.codex_status(),{'logged_in':True})
            server.models({'backend':'codex'});create.assert_not_called();client.close.assert_not_called()
    def test_dead_client_is_recreated(self):
        from unittest.mock import Mock,patch
        client=Mock();client.proc.poll.return_value=1
        with patch.object(server,'catalog_client',client),patch.object(server,'Codex') as create:
            self.assertEqual(server.get_catalog_client(),create.return_value);create.assert_called_once_with(server.ROOT)

def tearDownModule():
    if server.DATA.resolve()==pathlib.Path(TMP.name).resolve():
        server.store.db.close()
        server._session.close()
    TMP.cleanup()
if __name__=='__main__':unittest.main(verbosity=2)
