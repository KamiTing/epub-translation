import base64,hashlib,json,os,pathlib,secrets,socket,sys,threading,time,uuid
from fastapi import FastAPI,Request
from fastapi.responses import JSONResponse
from opencc import OpenCC
import uvicorn
from store import Store,Conflict,uid,dumps
import epub
import selection as selection_edit
import catalog_discovery
import reader
import format_guard
import understanding
import chapter_review
import book_pipeline
import drafts
import review_state
import project_state
import editions
import review_transport
import review_contracts,term_analysis
import term_impacts
import term_forms
from review_render import render_bundle
import draft_signals
import usage as model_usage
from providers import Codex,api_call,translate_api,ProviderError

ROOT=pathlib.Path(__file__).resolve().parent.parent
DATA=pathlib.Path(os.environ.get('EPUB_DATA_DIR',str(ROOT/'data')))
from import_jobs import Imports
store=Store(DATA);book_pipeline.recover(store);imports=Imports(store);app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
TOKEN=os.environ.get('EPUB_ADMIN_TOKEN') or secrets.token_urlsafe(32)
scopes={};controls={};BASE='';catalog_client=None;catalog_lock=threading.Lock();active_clients=set();runner=None
@app.middleware('http')
async def security(request,call_next):
    origin=request.headers.get('origin');host=request.headers.get('host','').split(':')[0]
    if host not in ('127.0.0.1','localhost') or origin not in (None,'null'):return JSONResponse({'error':'不允許的來源'},403)
    auth=request.headers.get('authorization','').removeprefix('Bearer ')
    if request.url.path=='/mcp/call':
        if auth not in scopes:return JSONResponse({'error':'工作授權已失效'},403)
        request.state.scope=scopes[auth]
    elif not secrets.compare_digest(auth,TOKEN):return JSONResponse({'error':'未授權'},401)
    if int(request.headers.get('content-length','0'))>2*1024*1024:return JSONResponse({'error':'請求太大'},413)
    try:return await call_next(request)
    except (ValueError,KeyError,TypeError) as e:return JSONResponse({'error':str(e)},409 if isinstance(e,Conflict) else 400)
@app.exception_handler(ValueError)
async def bad(request,e):return JSONResponse({'error':str(e)},409 if isinstance(e,Conflict) else 400)
@app.get('/health')
def health():return {'ok':True,'demo_version':'0.9.0'}
@app.get('/books')
def books(summary:bool=False):
    books=store.books()
    if summary:
        for b in books:
            o=review_state.overview(store,b['id'])
            b['progress']={k:o[k] for k in ('pending','missing','complete_chapters')}
            b['progress']['unfinished']=sum(c['units']>0 and not c['workflow_complete'] for c in o['chapters'])
    return books
@app.get('/library')
def library_page(tab:str='projects',query:str='',sort:str='recent',filter:str='all',offset:int=0,limit:int=24):
    import library
    return library.page(store,tab,query,sort,filter,offset,limit)
@app.get('/books/{bid}/overview')
def project_overview(bid:str):return review_state.overview(store,bid)
@app.get('/books/{bid}/decisions')
def project_decisions(bid:str,offset:int=0):return review_state.decision_log(store,bid,offset)
@app.get('/books/{bid}/issues')
def project_issues(bid:str,chapter:int|None=None,state:str='pending',offset:int=0):return review_state.issues(store,bid,chapter,state,offset)
@app.post('/books/{bid}/issues/{id}/decision')
def issue_decision(bid:str,id:str,body:dict):return review_state.decide(store,bid,id,body)
@app.get('/books/{bid}/issues/{id}/history')
def issue_history(bid:str,id:str):return review_state.history(store,bid,id)
@app.post('/units/{id}/verify')
def unit_verify(id:str,body:dict):return review_state.verify_unit(store,id,body)
@app.get('/books/{bid}/session/{kind}')
def session_get(bid:str,kind:str):return project_state.get(store,bid,kind)
@app.post('/books/{bid}/session/{kind}')
def session_save(bid:str,kind:str,body:dict):return project_state.save(store,bid,kind,body)
@app.get('/editions')
def editions_list():return editions.list_editions(store)
@app.get('/editions/{id}')
def edition_get(id:str):return editions.get(store,id)
@app.get('/editions/{id}/read')
def edition_read(id:str,chapter:int=0,offset:int=0,anchor:str|None=None):return editions.read(store,id,chapter,offset,anchor)
@app.get('/editions/{id}/file')
def edition_file(id:str):
    with store.lock:
        r=editions.row(store,id);manifest=json.loads(r['manifest'])
        return {'data':base64.b64encode(editions.file_bytes(store,id)).decode(),'sha256':r['sha256'],'source_sha256':manifest['source_sha256'],'protected_root':str(store.path.resolve())}
@app.post('/editions/{id}/retry')
def edition_retry(id:str):
    editions.finish(store,id)
    return editions.get(store,id)
@app.get('/editions/{id}/reading-state')
def edition_position(id:str):return editions.reading_state(store,id)
@app.post('/editions/{id}/reading-state')
def edition_position_save(id:str,body:dict):return editions.reading_state(store,id,body)
@app.get('/books/{bid}/export-preview')
def edition_preview(bid:str):return editions.preview(store,bid)
@app.post('/books/{bid}/editions')
def edition_create(bid:str,body:dict):return editions.create(store,bid,body)
@app.post('/imports')
def start_import(body:dict):return imports.start(body['path'],body['language'],body.get('grouping','context'))
@app.get('/imports/{id}')
def import_status(id:str):return imports.get(id)
@app.post('/imports/{id}/cancel')
def cancel_import(id:str):return imports.cancel(id)
@app.post('/import')
def import_file(body:dict):
    path=pathlib.Path(body['path'])
    if not path.is_file() or path.suffix.lower()!='.epub':raise ValueError('請選擇 EPUB 檔案')
    if path.stat().st_size>128*1024*1024:raise ValueError('檔案太大')
    return {'id':store.import_book(path.read_bytes(),body['language'],body.get('grouping','context'))}
@app.get('/books/{bid}/units')
def units(bid:str,chapter:int|None=None,query:str='',offset:int=0,limit:int=100,anchor:str|None=None):
    if offset<0 or not 1<=limit<=200:raise ValueError('段落分頁範圍無效')
    return store.units(bid,chapter,query,offset,limit,anchor)
@app.get('/books/{bid}/image')
def book_image(bid:str,resource:str):
    with store.lock:
        if not store.db.execute('SELECT 1 FROM books WHERE id=?',(bid,)).fetchone():raise ValueError('書籍不存在')
        return reader.image_data((store.path/(bid+'.epub')).read_bytes(),resource)
@app.get('/editions/{id}/image')
def edition_image(id:str,resource:str):return reader.image_data(editions.file_bytes(store,id),resource)
@app.get('/books/{bid}/read')
def read_book(bid:str,chapter:int=0,offset:int=0,anchor:str|None=None):return reader.window(store,bid,chapter,offset,anchor)
@app.get('/books/{bid}/drafts')
def book_drafts(bid:str):return drafts.list_book(store,bid)
@app.get('/units/{id}/draft')
def draft_get(id:str):return drafts.get(store,id)
@app.post('/units/{id}/draft')
def draft_save(id:str,body:dict):return drafts.save(store,id,body)
@app.post('/units/{id}/draft/discard')
def draft_discard(id:str,body:dict):return drafts.discard(store,id,body)
@app.get('/units/{id}/revisions')
def revisions(id:str):return store.revisions(id)
@app.get('/units/{id}')
def unit_detail(id:str):
    with store.lock:
        u=store.unit(store.visible_unit_id(id))
        r=store.db.execute('SELECT text,author FROM revisions WHERE id=?',(u['selected'],)).fetchone()
        return dict(u,translation=r['text'] if r else None,author=r['author'] if r else None,rendered_source=reader.fragment(u,u['source_text']),verification_basis=review_state.projection(store,u['book'])['_unit_basis'].get(u['id']))
@app.post('/units/{id}/edit')
def edit(id:str,body:dict):return {'id':store.edit(id,body['text'],body['version'])}
@app.post('/units/{id}/select')
def select(id:str,body:dict):store.select(id,body['candidate'],body['version'],body.get('locked',True));return {'ok':True}
@app.get('/books/{bid}/terms')
def terms(bid:str):return store.terms(bid)
@app.post('/books/{bid}/terms')
def term_save(bid:str,body:dict):return {'id':store.save_term(bid,body)}
@app.post('/books/{bid}/terms/{tid}/impact-preview')
def term_impact_preview(bid:str,tid:str,body:dict):return term_impacts.preview(store,bid,tid,body.get('version'),body.get('chapter'))
@app.get('/books/{bid}/term-impact-plans/{pid}')
def term_impact_get(bid:str,pid:str):
    with store.lock:return term_impacts.get(store,bid,pid)
@app.post('/books/{bid}/term-impact-plans/{pid}/repair')
def term_impact_repair(bid:str,pid:str,body:dict):
    config={k:v for k,v in body.get('config',{}).items() if not k.startswith('_')};backend=config.get('backend')
    if backend not in ('codex','chat','responses') or not config.get('model'):raise ValueError('請設定小段翻譯模型')
    if config.get('local_only') and backend=='codex':raise ValueError('僅本機模式禁止 Codex')
    with store.lock,store.db:
        plan,specs=term_impacts.specs(store,bid,pid,body.get('ids'))
        if plan['job']:return {'id':plan['job'],'units':len(plan['selected_ids'])}
        book_pipeline.block_manual(store,bid)
        if store.db.execute("SELECT 1 FROM jobs WHERE book=? AND state IN ('running','queued','paused')",(bid,)).fetchone():raise Conflict('這本書已有進行中的工作')
        book=store.db.execute('SELECT * FROM books WHERE id=?',(bid,)).fetchone()
        config.update(task='repair_terms',language=book['language'],_term_specs=specs,chapter_contexts=understanding.approved_context(store,bid))
        jid=uid();persist={k:v for k,v in config.items() if not k.startswith('_') and k not in ('api_key','chapter_contexts')};persist['impact_plan']=pid
        store.db.execute('INSERT INTO jobs(id,book,config,state,total,created) VALUES(?,?,?,?,?,?)',(jid,bid,dumps(persist),'queued',len(specs),time.time()))
        plan['selected_ids']=body['ids'];plan.pop('candidates',None);plan.pop('job',None)
        store.db.execute('UPDATE term_impact_plans SET data=?,job=? WHERE id=?',(dumps(plan),jid,pid))
        controls[jid]={'cancel':threading.Event(),'pause':threading.Event(),'finished':False}
    threading.Thread(target=worker,args=(jid,list(specs),config,store.terms(bid)),daemon=True).start();return {'id':jid,'units':len(specs)}
@app.get('/books/{bid}/catalog-proposals')
def catalog_proposals(bid:str):return store.catalog_proposals(bid)
@app.post('/books/{bid}/catalog-proposals/review')
def review_catalog(bid:str,body:dict):return store.review_catalog(bid,body.get('ids'),body.get('action'))
@app.post('/books/{bid}/catalog-proposals/{pid}/edit')
def edit_catalog_proposal(bid:str,pid:str,body:dict):return store.edit_catalog_proposal(bid,pid,body)
@app.get('/books/{bid}/understanding-chapters')
def understanding_chapters(bid:str):return understanding.chapter_index(store,bid)
@app.get('/books/{bid}/understandings')
def understandings(bid:str):return understanding.list_results(store,bid)
@app.post('/books/{bid}/understandings/{aid}/review')
def review_understanding(bid:str,aid:str,body:dict):return understanding.revise(store,bid,aid,body)
@app.get('/books/{bid}/model-usage')
def book_usage(bid:str):
    with store.lock:
        rows=store.rows('SELECT m.stage,m.data,m.created FROM model_usage m JOIN jobs j ON j.id=m.job WHERE j.book=? ORDER BY m.created',(bid,))
        return [dict(r,data=json.loads(r['data'])) for r in rows]
@app.get('/books/{bid}/review-chapters')
def review_chapters(bid:str):return chapter_review.chapter_index(store,bid)
@app.get('/books/{bid}/chapter-reviews')
def chapter_reviews(bid:str):return chapter_review.list_results(store,bid)
@app.get('/books/{bid}/chapter-reviews/{review_id}/input')
def review_input(bid:str,review_id:str):
    with store.lock:
        row=store.db.execute('SELECT snapshot FROM chapter_reviews WHERE id=? AND book=?',(review_id,bid)).fetchone()
        if not row:raise ValueError('核對結果不屬於這本書')
        snapshot=json.loads(row[0])
        if not review_transport.enabled(snapshot):return {'presentation':'legacy','pages':[{'page':0,'text':dumps(chapter_review.public(snapshot))}]}
        return {k:v for k,v in snapshot['_render'].items() if k!='pages'}|{'pages':[{'page':p['page'],'text':p['text']} for p in snapshot['_render']['pages']]}
@app.get('/books/{bid}/chapter-reviews/{review_id}/occurrences/{cid}')
def candidate_occurrences(bid:str,review_id:str,cid:str,offset:int=0):
    with store.lock:
        row=store.db.execute('SELECT snapshot FROM chapter_reviews WHERE id=? AND book=?',(review_id,bid)).fetchone()
        if not row:raise ValueError('候選不屬於這本書')
        snap=json.loads(row[0]);result=term_analysis.occurrences(snap,cid,offset)
        result['historical']=True
        return result
@app.post('/books/{bid}/review-findings/{fid}')
def review_finding(bid:str,fid:str,body:dict):return chapter_review.revise_finding(store,bid,fid,body)
@app.post('/books/{bid}/repair-findings')
def repair_findings(bid:str,body:dict):
    config=dict(body.get('config',{}));backend=config.get('backend')
    if backend not in ('codex','chat','responses') or not config.get('model'):raise ValueError('請先設定小段翻譯模型')
    if config.get('local_only') and backend=='codex':raise ValueError('Codex 不屬於純本機模式')
    with store.lock,store.db:
        book_pipeline.block_manual(store,bid)
        if store.db.execute("SELECT 1 FROM jobs WHERE book=? AND state IN ('running','queued','paused')",(bid,)).fetchone():raise Conflict('這本書已有進行中的工作')
        plan=chapter_review.repair_plan(store,bid,body.get('ids'));book=store.db.execute('SELECT * FROM books WHERE id=?',(bid,)).fetchone()
        config.update(task='repair_review',language=book['language'],_repair_specs=plan,chapter_contexts=understanding.approved_context(store,bid))
        jid=uid();persist={k:v for k,v in config.items() if k not in ('api_key','chapter_contexts','_repair_specs')}
        persist['finding_ids']=body['ids']
        store.db.execute('INSERT INTO jobs(id,book,config,state,total,created) VALUES(?,?,?,?,?,?)',(jid,bid,dumps(persist),'queued',len(plan),time.time()))
        for fid in body['ids']:store.db.execute("UPDATE review_findings SET state='repairing' WHERE id=?",(fid,))
        controls[jid]={'cancel':threading.Event(),'pause':threading.Event(),'finished':False}
    threading.Thread(target=worker,args=(jid,list(plan),config,store.terms(bid)),daemon=True).start()
    return {'id':jid,'units':len(plan),'findings':len(body['ids'])}
@app.post('/books/{bid}/changes/preview')
def change_preview(bid:str,body:dict):return store.preview_change(bid,body['old'],body['new'],body.get('chapter'),body.get('include_locked',False))
@app.post('/changes/{id}/apply')
def change_apply(id:str,body:dict):return store.apply_change(id,body['ids'])
@app.post('/changes/{id}/undo')
def change_undo(id:str):return store.undo_change(id)
@app.get('/books/{bid}/changes')
def change_history(bid:str):
    with store.lock:return store.rows("SELECT id,state FROM changes WHERE book=? AND state='applied' ORDER BY rowid DESC LIMIT 10",(bid,))
@app.post('/books/{bid}/export')
def export(bid:str,body:dict):
    data,missing=store.export(bid,body.get('bilingual',False),body.get('draft',False))
    return {'data':base64.b64encode(data).decode(),'missing':len(missing),'sha256':epub.digest(data),'source_sha256':epub.digest((DATA/(bid+'.epub')).read_bytes()),'source_path':imports.jobs.get(bid,{}).get('source_path')}
@app.post('/models')
def models(body:dict):
    if body['backend']=='codex':
        with catalog_lock:
            return get_catalog_client().catalog()
    r=api_call(body.get('base_url',''),'models',key=body.get('api_key',''),local_only=body.get('local_only',False))
    return {'logged_in':True,'models':[{'id':m['id'],'name':m['id']} for m in r.get('data',[])]}
def get_catalog_client():
    global catalog_client
    if not catalog_client or catalog_client.proc.poll() is not None:catalog_client=Codex(ROOT)
    return catalog_client
@app.post('/codex/login')
def login():
    with catalog_lock:
        client=get_catalog_client()
        if client.account().get('account'):return {'logged_in':True}
        r=client.call('account/login/start',{'type':'chatgpt'})
        if not r.get('authUrl'):raise ValueError('Codex 未提供登入網址，請重新連線後再試')
        return {'logged_in':False,'url':r['authUrl']}
@app.get('/codex/status')
def codex_status():
    with catalog_lock:return {'logged_in':bool(get_catalog_client().account().get('account'))}
@app.get('/jobs')
def jobs():
    with store.lock:return store.rows("SELECT id,book,state,done,total,error,created,json_extract(config,'$.task') AS task,json_extract(config,'$._scope') AS scope,json_extract(config,'$._chapter') AS chapter,json_extract(config,'$._unit') AS unit FROM jobs ORDER BY created DESC LIMIT 30")
def status(jid,state=None,message=None):
    with store.lock,store.db:
        if state:store.db.execute('UPDATE jobs SET state=?,error=? WHERE id=?',(state,message,jid))
        elif message:store.db.execute('UPDATE jobs SET error=? WHERE id=?',(message,jid))
def assignment(jid,epoch,u,config,terms):
    with store.lock:
        prev=store.rows('SELECT data FROM units WHERE book=? AND ordinal<? AND chapter=? AND id NOT IN (SELECT member FROM unit_groups) ORDER BY ordinal DESC LIMIT 4',(u['book'],u['ordinal'],u['chapter']))
        current=store.db.execute('SELECT text FROM revisions WHERE id=?',(u['selected'],)).fetchone() if u['selected'] else None
    known=[t for t in terms if t['kind']!='記憶' and any(x and x in understanding.plain(u) for x in term_forms.sources(t))]
    memories=[t for t in terms if t['kind']=='記憶']
    # Demo memory is user-authored book-level guidance, not automatically inferred facts.
    result={'source_language':config['language'],'target_language':'zh-TW','task':config.get('task','translate'),'unit_id':u['id'],'source_revision':u['book'],'source_sha256':u['source_sha256'],'source_text':u['source_text'],'current_translation':current['text'] if current else None,'terms':known,'book_guidance':memories,'previous_source':'\n'.join(json.loads(x['data'])['source_text'] for x in reversed(prev))[-4000:]}
    if u.get('parts'):result['segmentation']={'kind':'translation_context','source_blocks':len(u['parts']),'boundary_tokens':u['boundaries'],'instruction':'這是一個連續上下文區塊。完整閱讀所有原文後一起翻譯；每個換行標記保留在相鄰原文對應譯文之間，不可把所有譯文擠到單一行。'}
    if config.get('task')=='extract_catalog':result['output_contract']=catalog_discovery.CONTRACT
    if config.get('task')=='rewrite_selection':
        result['selection']=selection_edit.prepare(u,current,config['selection'])
        result['output_contract']='只提交 selection.text 的替換片段；current_translation 是上下文，不要回傳整段。保留選取片段內的格式標記，範圍外文字由程式保留。'
    if config.get('task')!='extract_catalog':result['format_contract']=format_guard.contract(u,result['selection']['text'] if result.get('selection') else None)
    result['human_checked_context']=review_state.human_context(store,u['book'],u['chapter'])
    if config.get('_pipeline_id'):result['machine_reviewed_context']=book_pipeline.memory(store,u['book'])
    if config.get('task')!='extract_catalog':result['chapter_context']=config.get('chapter_contexts',{}).get(str(u['chapter']))
    earlier=[int(c) for c in config.get('chapter_contexts',{}) if int(c)<u['chapter']]
    if earlier and not result.get('chapter_context'):
        previous=max(earlier);context=config['chapter_contexts'][str(previous)]
        result['previous_chapter_summary']={'chapter':previous,'summary':context['chapter_summary'],'instruction':'只作前情參考，不得把摘要事件補入本段譯文。'}
    if config.get('task','translate')=='translate' and config.get('backend')!='convert':
        result['draft_signals_requested']=True;result['output_contract']=draft_signals.CONTRACT
    if config.get('task')=='repair_review':
        spec=config['_repair_specs'][u['id']]
        if u['selected']!=spec['revision'] or u['version']!=spec['version']:raise Conflict('待修正譯稿已改版，請重新核對')
        result['repair_spec']=spec
        result['output_contract']='只修正 repair_spec.issues 列出的問題。依原文與修正理由產生完整區塊繁中候選，保持其餘內容與格式；不覆寫人工選稿。提交完整譯文文字。'
    if config.get('task')=='repair_terms':
        spec=config['_term_specs'][u['id']];term_impacts.verify_item(store,u['book'],{'term':spec['term']},dict(spec,unit_id=u['id']))
        result['term_repair']=spec
    return result

def submit(request_id,text):
    with store.lock,store.db:
        r=store.db.execute('SELECT * FROM requests WHERE id=?',(request_id,)).fetchone()
        if not r:raise ValueError('未知請求')
        j=store.db.execute('SELECT * FROM jobs WHERE id=?',(r['job'],)).fetchone()
        if j['epoch']!=r['epoch'] or j['state'] not in ('running','paused'):raise Conflict('STALE_EPOCH：工作已取消')
        if not isinstance(text,str):raise ValueError('候選必須是文字')
        body_hash=epub.digest(text.encode())
        if r['receipt']:
            receipt=json.loads(r['receipt'])
            if receipt['hash']!=body_hash:raise Conflict('同一請求已提交不同候選')
            return receipt
        snapshot=json.loads(r['snapshot'])
        if snapshot.get('task')==chapter_review.TASK:return chapter_review.save_result(store,r,j,snapshot,text,body_hash)
        if snapshot.get('task')=='understand_chapters':return understanding.save_result(store,r,j,snapshot,text,body_hash)
        u=store.unit(r['unit'])
        if snapshot.get('source_sha256')!=u['source_sha256']:raise Conflict('來源已變更，請重新建立工作；回覆未套用')
        if snapshot.get('task')=='repair_review':
            spec=snapshot['repair_spec']
            if u['selected']!=spec['revision'] or u['version']!=spec['version']:raise Conflict('修正基準已變更，候選未保存')
            for issue in spec['issues']:
                finding=store.db.execute('SELECT state,version FROM review_findings WHERE id=?',(issue['id'],)).fetchone()
                if not finding or finding['state']!='repairing' or finding['version']!=issue['version']:raise Conflict('修正問題已變更')
        if snapshot.get('task')=='repair_terms':
            spec=snapshot['term_repair'];term_impacts.verify_item(store,u['book'],{'term':spec['term']},dict(spec,unit_id=u['id']))
        if snapshot.get('task')=='extract_catalog':
            proposals=catalog_discovery.parse(text,snapshot['source_text']);ids=[]
            for p in proposals:
                pid=uid();ids.append(pid)
                store.db.execute('INSERT INTO catalog_proposals(id,book,unit,request,source,category,target,aliases,evidence,reason,created) VALUES(?,?,?,?,?,?,?,?,?,?,?)',(pid,u['book'],u['id'],request_id,p['source'],p['category'],p['target'],dumps(p['aliases']),p['evidence'],p['reason'],time.time()))
            receipt={'proposal_ids':ids,'hash':body_hash,'saved':True}
            store.db.execute('UPDATE requests SET receipt=? WHERE id=?',(dumps(receipt),request_id))
            store.db.execute('UPDATE jobs SET done=done+1 WHERE id=?',(j['id'],));store.event('catalog.discovered',{'request':request_id,'count':len(ids)})
            return receipt
        signals=None
        if snapshot.get('draft_signals_requested'):text,signals=draft_signals.parse(text,u)
        if snapshot.get('task')=='rewrite_selection':text=selection_edit.merge(snapshot,u,text)
        epub.validate_text(u,text);cid=uid();author=json.loads(j['config'])['backend']
        store.db.execute('INSERT INTO revisions VALUES(?,?,?,?,?,?)',(cid,u['id'],text,author,time.time(),request_id))
        if signals is not None:store.db.execute('INSERT INTO draft_signals VALUES(?,?)',(cid,dumps(signals)))
        if u['selected'] is None and not u['locked']:store.db.execute('UPDATE units SET selected=?,version=version+1 WHERE id=?',(cid,u['id']))
        if snapshot.get('task')=='repair_review':
            for issue in snapshot['repair_spec']['issues']:store.db.execute("UPDATE review_findings SET state='generated',candidate=?,version=version+1 WHERE id=?",(cid,issue['id']))
        receipt={'candidate_id':cid,'hash':body_hash,'saved':True}
        store.db.execute('UPDATE requests SET receipt=? WHERE id=?',(dumps(receipt),request_id))
        store.db.execute('UPDATE jobs SET done=done+1 WHERE id=?',(j['id'],));store.event('candidate.saved',receipt);return receipt
@app.post('/mcp/call')
def mcp_call(body:dict,request:Request):
    scope=request.state.scope;args=body.get('arguments',{});rid=args.get('request_id')
    if rid!=scope['request']:raise ValueError('SCOPE_DENIED')
    with store.lock:
        row=store.db.execute('SELECT * FROM requests WHERE id=?',(rid,)).fetchone()
        job=store.db.execute('SELECT * FROM jobs WHERE id=?',(row['job'],)).fetchone()
        if job['epoch']!=row['epoch'] or job['state'] not in ('running','paused'):raise Conflict('STALE_EPOCH')
        snapshot=json.loads(row['snapshot'])
    name=body['name']
    if snapshot.get('task')==chapter_review.TASK:
        with store.lock,store.db:
            current=store.db.execute('SELECT epoch,state FROM jobs WHERE id=?',(row['job'],)).fetchone()
            if current['epoch']!=row['epoch'] or current['state'] not in ('running','paused'):raise Conflict('STALE_EPOCH')
            chapter_review.verify(store,snapshot)
            if review_transport.enabled(snapshot):
                bundle=review_transport.bind(store,rid,snapshot)
                if name=='epub_get_assignment':return {'task':chapter_review.TASK,'output_contract':review_contracts.contract(snapshot,chapter_review.CONTRACT),'context_contract':snapshot['context_contract'],'input_presentation':snapshot['input_presentation'],'output_contract_version':snapshot['output_contract_version'],'render_hash':bundle['render_hash'],'draft_pages':len(bundle['pages']),'read_instruction':'讀完 0 到 draft_pages-1 全部資料頁；頁面已是可讀文字，不必串接成單一 JSON。依區塊 path 和範圍閱讀續文，最後只提交 output_contract 指定的 JSON；v2 格式優先於 context_contract 的詞條外形。'}
                if name=='epub_get_context':return {'context_in_required_pages':True,'render_hash':bundle['render_hash'],'instruction':'核准詞庫與記憶包含在必讀資料頁，請讀完全部頁面。'}
                if name in ('epub_review_source','epub_review_search'):
                    result=chapter_review.lookup(store,rid,snapshot,args.get('unit_id'),args.get('offset',0)) if name=='epub_review_source' else chapter_review.search(store,rid,snapshot,args.get('query'))
                    return review_transport.lookup_response(store,rid,snapshot,result)
                if name=='epub_term_occurrences':
                    result=term_analysis.occurrences(snapshot,args.get('candidate_id'),args.get('offset',0));chapter_review.charge_lookup(store,rid,snapshot,result['charged_chars'])
                    return review_transport.lookup_response(store,rid,snapshot,result)
            if name=='epub_get_assignment':return {'task':chapter_review.TASK,'output_contract':snapshot.get('output_contract',chapter_review.CONTRACT),'draft_pages':len(chapter_review.pages(snapshot)),'read_instruction':'使用 epub_get_review_text 讀完全部 draft_pages，依 offset 串接 JSON；原文回查限定此工作。'}
            if name=='epub_get_review_text':return chapter_review.page(store,rid,snapshot,args.get('page'))
            if name=='epub_review_source':return chapter_review.lookup(store,rid,snapshot,args.get('unit_id'),args.get('offset',0))
            if name=='epub_review_search':return chapter_review.search(store,rid,snapshot,args.get('query'))
    if name=='epub_get_assignment':
        result={k:v for k,v in snapshot.items() if k not in ('terms','book_guidance','previous_source','chapter_context','previous_chapter_summary')}
        if snapshot.get('task')=='understand_chapters':
            result.pop('source_chapters');result.pop('source_hashes')
            result['chapters']=[{'chapter':c['chapter'],'title':c['title']} for c in snapshot['source_chapters']]
            result['source_pages']=len(understanding.pages(snapshot));result['read_instruction']='使用 epub_get_analysis_text 讀完 page=0 到 source_pages-1 的所有全文頁。這些頁面屬於同一工作，不是獨立摘要；完整閱讀後一次提交涵蓋所有章節的結果。'
        return result
    if name=='epub_get_context':return {k:snapshot.get(k) for k in ('terms','book_guidance','previous_source','chapter_context','previous_chapter_summary')}
    if name=='epub_get_analysis_text':
        if snapshot.get('task')!='understand_chapters':raise ValueError('這不是長篇理解工作')
        pages=understanding.pages(snapshot);page=args.get('page')
        if type(page) is not int or not 0<=page<len(pages):raise ValueError('原文頁碼無效')
        with store.lock,store.db:
            current=store.db.execute('SELECT epoch,state FROM jobs WHERE id=?',(row['job'],)).fetchone()
            if current['epoch']!=row['epoch'] or current['state'] not in ('running','paused'):raise Conflict('STALE_EPOCH')
            store.db.execute('INSERT OR IGNORE INTO understanding_reads VALUES(?,?)',(rid,page))
        return dict(pages[page],page=page,total_pages=len(pages))
    if name=='epub_submit_candidates':return submit(rid,args['text'])
    if name=='epub_propose_catalog_changes' and snapshot.get('task')=='extract_catalog':return submit(rid,args['text'])
    if name=='epub_get_job_status':return {'state':job['state'],'saved':bool(row['receipt'])}
    if name=='epub_lookup_terms':return {'terms':[t for t in snapshot['terms'] if args['query'] in dumps(t)]}
    if name in ('epub_propose_catalog_changes','epub_report_issues'):
        with store.lock,store.db:store.event(name,{'request':rid,'proposal':args.get('text','')[:4000]})
        return {'saved_for_review':True,'automatically_approved':False}
    raise ValueError('未知工具')
def convert(text,policy,terms):
    protected={}
    # Longest approved forms first, with a non-Chinese placeholder that OpenCC leaves unchanged.
    pairs=sorted([pair for t in terms if t['kind']!='記憶' for pair in term_forms.mappings(t) if pair[0]],key=lambda p:len(p[0]),reverse=True)
    for source,target in pairs:
        if source in text:
            key='\ue000TERM'+str(len(protected))+'\ue001';protected[key]=target;text=text.replace(source,key)
    result=OpenCC('s2tw' if policy=='glyphs' else 's2twp').convert(text)
    for key,value in protected.items():result=result.replace(key,value)
    return result
def worker(jid,ids,config,terms_snapshot):
    control=controls[jid];cancel=control['cancel'];pause=control['pause'];epoch=0
    status(jid,'running')
    try:
        for id in ids:
            if cancel.is_set():break
            while pause.is_set() and not cancel.wait(.2):pass
            if cancel.is_set():break
            u=store.unit(id);snap=config['_analysis_snapshot'] if config.get('task') in ('understand_chapters',chapter_review.TASK) else assignment(jid,epoch,u,config,terms_snapshot);rid=uid()
            with store.lock,store.db:
                if config.get('task')==chapter_review.TASK:chapter_review.verify(store,snap)
                store.db.execute('INSERT INTO requests VALUES(?,?,?,?,?,NULL)',(rid,jid,epoch,id,dumps(snap)))
                if review_transport.enabled(snap):review_transport.bind(store,rid,snap)
            usage_id=uid()
            def record_usage(raw):
                with store.lock,store.db:store.db.execute('INSERT OR REPLACE INTO model_usage VALUES(?,?,?,?,?,?)',(usage_id,jid,rid,config.get('task','translate'),dumps(model_usage.normalize(raw)),time.time()))
            if config['backend']!='convert' and not (config.get('task')==chapter_review.TASK and config['backend']!='codex'):record_usage(None)
            config['_usage_callback']=record_usage
            if config['backend']=='convert':submit(rid,convert(u['source_text'],config.get('conversion_policy','taiwan_phrases'),terms_snapshot))
            elif config['backend']=='codex':
                scope_token=secrets.token_urlsafe(32);scopes[scope_token]={'request':rid}
                try:
                    with Codex(ROOT,{'EPUB_CORE_URL':BASE,'EPUB_SCOPE_TOKEN':scope_token}) as c:
                        active_clients.add(c)
                        try:c.translate(config['model'],rid,cancel,lambda s:status(jid,message=s),timeout=1200 if config.get('task') in ('understand_chapters',chapter_review.TASK) else 300)
                        finally:active_clients.discard(c);record_usage(getattr(c,'usage',None))
                    with store.lock:
                        receipt=store.db.execute('SELECT receipt FROM requests WHERE id=?',(rid,)).fetchone()[0]
                    if not receipt:raise ProviderError('Codex 未提交候選：'+c.last_output[:400])
                finally:scopes.pop(scope_token,None)
            elif config.get('task')==chapter_review.TASK:
                from review_provider import review_api
                def access(kind,value):
                    with store.lock,store.db:
                        job=store.db.execute('SELECT epoch,state FROM jobs WHERE id=?',(jid,)).fetchone()
                        if cancel.is_set() or job['epoch']!=epoch or job['state'] not in ('running','paused'):raise Conflict('工作已取消')
                        if kind=='source':return chapter_review.lookup(store,rid,snap,value.get('unit_id'),value.get('offset',0))
                        if kind=='search':return chapter_review.search(store,rid,snap,value)
                        if kind=='term_occurrences':
                            chapter_review.verify(store,snap);result=term_analysis.occurrences(snap,value.get('candidate_id'),value.get('offset',0));chapter_review.charge_lookup(store,rid,snap,result['charged_chars']);return result
                        raise ValueError('未知回查工具')
                def usage(data):
                    with store.lock,store.db:store.db.execute('INSERT INTO model_usage VALUES(?,?,?,?,?,?)',(uid(),jid,rid,'chapter_review',dumps(data),time.time()))
                def deliver(results):
                    with store.lock,store.db:
                        job=store.db.execute('SELECT epoch,state FROM jobs WHERE id=?',(jid,)).fetchone()
                        if cancel.is_set() or job['epoch']!=epoch or job['state'] not in ('running','paused'):raise Conflict('工作已取消')
                        chapter_review.verify(store,snap);review_transport.deliver_initial(store,rid,snap)
                        for result in results:review_transport.deliver_lookup(store,rid,snap,result)
                submit(rid,review_api(config,snap,access,usage,cancel,pause,deliver))
            else:submit(rid,translate_api(config,snap))
        if cancel.is_set():status(jid,'cancelled','已取消；已保存譯稿保留')
        else:status(jid,'completed','長篇理解完成，請核對大綱與重要詞語' if config.get('task')=='understand_chapters' else '辨識完成，請開啟辨識結果核對並加入對應表' if config.get('task')=='extract_catalog' else '候選已保存；既有人工選稿不會被覆蓋')
    except Exception as e:status(jid,'cancelled' if cancel.is_set() else 'failed',str(e)[:600])
    finally:
        if config.get('task')=='repair_review':
            with store.lock,store.db:
                for spec in config['_repair_specs'].values():
                    for issue in spec['issues']:store.db.execute("UPDATE review_findings SET state='accepted' WHERE id=? AND state='repairing'",(issue['id'],))
        control['finished']=True
@app.post('/jobs')
def start_job(body:dict):
    if body.get('config',{}).get('task') in ('repair_review','repair_terms'):raise ValueError('修正工作須從已確認問題或預覽建立')
    if body.get('config',{}).get('task') in ('understand_chapters',chapter_review.TASK):return start_understanding_job(body)
    bid=body['book'];config=body['config'];backend=config.get('backend')
    if backend not in ('convert','codex','chat','responses'):raise ValueError('不支援後端')
    if config.get('local_only') and backend=='codex':raise ValueError('Codex 不屬於純本機模式')
    with store.lock,store.db:
        b=store.db.execute('SELECT * FROM books WHERE id=?',(bid,)).fetchone()
        if not b:raise ValueError('書籍不存在')
        if backend=='convert' and b['language']!='zh-Hans':raise ValueError('日文需要翻譯模型，不能使用簡繁轉換')
        if backend!='convert' and not config.get('model'):raise ValueError('請先選擇模型')
        book_pipeline.block_manual(store,bid)
        if store.db.execute("SELECT 1 FROM jobs WHERE book=? AND state IN ('running','queued','paused')",(bid,)).fetchone():raise Conflict('這本書已有進行中的工作')
        config=dict(config,language=b['language']);scope=body.get('scope','chapter');args=[bid];clause='book=? AND id NOT IN (SELECT member FROM unit_groups)'
        if config.get('task')=='extract_catalog':
            if backend=='convert':raise ValueError('自動辨識需要模型，請先選擇 Codex 或相容 API')
            if scope not in ('selected','chapter','book'):raise ValueError('辨識範圍無效')
        if config.get('task')=='rewrite_selection':
            if backend=='convert':raise ValueError('選段重寫需要模型，請先切換翻譯後端')
            if scope!='selected' or body.get('only_missing',True):raise ValueError('選段重寫限目前已選稿段落')
            u=store.unit(body.get('unit'))
            if u['book']!=bid:raise ValueError('段落不屬於這本書')
            current=store.db.execute('SELECT text FROM revisions WHERE id=?',(u['selected'],)).fetchone()
            config['selection']=selection_edit.prepare(u,current,body.get('selection',{}))
        if scope=='selected':clause+=' AND id=?';args.append(body.get('unit'))
        elif scope=='chapter':clause+=' AND chapter=?';args.append(body.get('chapter',0))
        if config.get('task')!='extract_catalog' and body.get('only_missing',True):clause+=' AND selected IS NULL'
        ids=[r['id'] for r in store.rows('SELECT id FROM units WHERE '+clause+' ORDER BY ordinal',args)]
        if not ids:raise ValueError('此範圍沒有待處理段落；可關閉「僅未完成」以產生新候選')
        if config.get('task')=='extract_catalog' and (len(ids)>20 or sum(len(store.unit(i)['source_text']) for i in ids)>24000):raise ValueError('辨識每次上限 20 段／24,000 字，請縮小範圍')
        config.update(_scope=scope,_chapter=body.get('chapter',0),_unit=body.get('unit'))
        config['chapter_contexts']=understanding.approved_context(store,bid)
        jid=uid();persist={k:v for k,v in config.items() if k not in ('api_key','chapter_contexts')}
        store.db.execute('INSERT INTO jobs(id,book,config,state,total,created) VALUES(?,?,?,?,?,?)',(jid,bid,dumps(persist),'queued',len(ids),time.time()))
        controls[jid]={'cancel':threading.Event(),'pause':threading.Event(),'finished':False}
    threading.Thread(target=worker,args=(jid,ids,config,store.terms(bid)),daemon=True).start();return {'id':jid}

def start_understanding_job(body):
    bid=body['book'];config=dict(body['config']);backend=config.get('backend')
    if backend not in ('codex','chat','responses') or not config.get('model'):raise ValueError('請設定長篇理解模型（Codex 或相容 API）')
    if config.get('local_only') and backend=='codex':raise ValueError('Codex 不屬於純本機模式')
    with store.lock,store.db:
        book_pipeline.block_manual(store,bid)
        if store.db.execute("SELECT 1 FROM jobs WHERE book=? AND state IN ('running','queued','paused')",(bid,)).fetchone():raise Conflict('這本書已有進行中的工作')
        terms=store.terms(bid)
        if config.get('task')==chapter_review.TASK:
            snapshot=chapter_review.prepare(store,bid,body.get('chapters'),config.get('max_source_chars',80000),terms,body.get('review_mode','selective'),body.get('lookup_limit',60000))
            presentation=None if snapshot.get('mode')=='combined' else config.get('input_presentation')
            if presentation is not None:
                if presentation not in ('markdown','json'):raise ValueError('不支援的模型閱讀格式')
                if config.get('instruction_role','system') not in ('system','compat'):raise ValueError('不支援的 API 規則模式')
                snapshot.update(data_contract_version='review_data.v1',output_contract_version='review_output.v1',input_presentation=presentation,transport_version='review_text.1',_book=bid,_glossary=terms)
                if config.get('term_analysis',False):
                    snapshot['term_candidates'],snapshot['_candidate_occurrences']=term_analysis.candidates(snapshot)
                    snapshot.update(data_contract_version='review_data.v2',output_contract_version='review_output.v2')
                snapshot['_render']=render_bundle(snapshot,presentation)
                rendered_chars=sum(len(p['text']) for p in snapshot['_render']['pages'])+len(review_contracts.contract(snapshot,chapter_review.CONTRACT))+len(snapshot['context_contract'])
                if rendered_chars>config.get('max_source_chars',80000):raise ValueError('呈現後核對資料與規則超過字元上限，請縮小章節或提高上限；沒有截斷正文')
            selected_chapters=snapshot['draft_chapters'];source_chars=sum(len(u['translation'])+len(u.get('source_text','')) for c in selected_chapters for u in c['units'])
        else:
            snapshot=understanding.prepare(store,bid,body.get('chapters'),config.get('max_source_chars',understanding.DEFAULT_CHARS),terms)
            selected_chapters=snapshot['source_chapters'];source_chars=snapshot['source_chars']
        jid=uid();persist={k:v for k,v in config.items() if k not in ('api_key','_analysis_snapshot','chapter_contexts')};persist['chapters']=[c['chapter'] for c in selected_chapters];persist['source_chars']=source_chars
        store.db.execute('INSERT INTO jobs(id,book,config,state,total,created) VALUES(?,?,?,?,?,?)',(jid,bid,dumps(persist),'queued',1,time.time()))
        controls[jid]={'cancel':threading.Event(),'pause':threading.Event(),'finished':False}
        config['_analysis_snapshot']=snapshot;anchor=selected_chapters[0]['units'][0]['unit_id']
    threading.Thread(target=worker,args=(jid,[anchor],config,terms),daemon=True).start();return {'id':jid,'source_chars':source_chars,'chapters':persist['chapters']}
@app.post('/jobs/{id}/action')
def action(id:str,body:dict):
    with store.lock:
        row=store.db.execute('SELECT config FROM jobs WHERE id=?',(id,)).fetchone()
        pipeline_id=json.loads(row['config']).get('_pipeline_id') if row else None
    if pipeline_id and body.get('action')=='pause':
        book_pipeline.action(store,pipeline_id,'pause');return {'ok':True}
    if pipeline_id and body.get('action')=='resume':raise ValueError('請從四階段流程使用「從保存進度續跑」')
    c=controls.get(id)
    if not c or c['finished']:raise ValueError('工作已結束；可用僅未完成建立續翻工作')
    with store.lock,store.db:
        if body['action']=='cancel':c['cancel'].set();store.db.execute("UPDATE jobs SET epoch=epoch+1,state='cancelled' WHERE id=?",(id,))
        elif body['action']=='pause':c['pause'].set();store.db.execute("UPDATE jobs SET state='paused' WHERE id=?",(id,))
        elif body['action']=='resume':c['pause'].clear();store.db.execute("UPDATE jobs SET state='running' WHERE id=?",(id,))
        else:raise ValueError('未知動作')
    return {'ok':True}

def pipeline_execute(run,row,profiles):
    stage=row['stage'];bid=run['book'];chapter=row['chapter']
    def result_for(job):
        if stage=='translate':return None
        req=store.db.execute('SELECT id,receipt FROM requests WHERE job=? ORDER BY rowid DESC LIMIT 1',(job,)).fetchone()
        if not req or not req['receipt']:raise ValueError('階段未保存結果')
        receipt=json.loads(req['receipt'])
        if stage=='understand':return receipt['review_id']
        return json.loads(store.db.execute('SELECT data FROM pipeline_checks WHERE request=?',(req['id'],)).fetchone()[0])
    with store.lock,store.db:
        if row['job']:
            old=store.db.execute('SELECT * FROM jobs WHERE id=?',(row['job'],)).fetchone()
            if old and json.loads(old['config']).get('_pipeline_stage')==stage and old['state']=='completed':return result_for(old['id'])
        if store.db.execute("SELECT 1 FROM jobs WHERE book=? AND state IN ('running','queued','paused')",(bid,)).fetchone():raise Conflict('另有工作進行中')
        language=store.db.execute('SELECT language FROM books WHERE id=?',(bid,)).fetchone()[0]
        config=dict(profiles['translation' if stage=='translate' else 'understanding'])
        config.update(language=language,task='translate' if stage=='translate' else 'review_chapters',_pipeline_id=run['id'],_pipeline_chapter=chapter,_pipeline_stage=stage,_scope='chapter',_chapter=chapter)
        terms=store.terms(bid)
        if stage=='translate':
            ids=[r['id'] for r in store.rows('SELECT id FROM units WHERE book=? AND chapter=? AND selected IS NULL AND id NOT IN (SELECT member FROM unit_groups) ORDER BY ordinal',(bid,chapter))]
            if not ids:return None
            if any(store.unit(id)['locked'] for id in ids):raise Conflict('尚未翻譯的區塊已人工鎖定，請先處理')
            config['chapter_contexts']=understanding.approved_context(store,bid)
        else:
            if stage=='understand':
                snap=chapter_review.prepare(store,bid,[chapter],config.get('max_source_chars',80000),terms,mode='combined')
                snap['machine_reviewed_context']=book_pipeline.memory(store,bid)
            else:snap=book_pipeline.check_snapshot(store,row['review'],stage,json.loads(row['audit']) if row['audit'] else None)
            if len(dumps(chapter_review.public(snap)))>config.get('max_source_chars',80000):raise ValueError('此章審核資料超過長篇模型字元上限；請調整範圍或略過本章')
            config['_analysis_snapshot']=snap;ids=[next(iter(chapter_review.units(snap)))]
        jid=uid();persist={k:v for k,v in config.items() if k not in ('api_key','_analysis_snapshot','chapter_contexts')}
        store.db.execute('INSERT INTO jobs(id,book,config,state,total,created) VALUES(?,?,?,?,?,?)',(jid,bid,dumps(persist),'queued',len(ids),time.time()))
        store.db.execute("UPDATE pipeline_chapters SET job=?,state='running',error=NULL WHERE run=? AND chapter=?",(jid,run['id'],chapter))
        controls[jid]={'cancel':threading.Event(),'pause':threading.Event(),'finished':False}
    started=time.time();worker(jid,ids,config,terms)
    with store.lock,store.db:
        store.db.execute('INSERT OR REPLACE INTO pipeline_stage_times VALUES(?,?,?,?)',(jid,started,time.time(),time.time()-started))
        job=store.db.execute('SELECT * FROM jobs WHERE id=?',(jid,)).fetchone()
        if job['state']!='completed':raise ValueError(job['error'] or '階段未完成')
        return result_for(jid)

@app.get('/books/{bid}/pipeline')
def pipeline_get(bid:str):return book_pipeline.snapshot(store,bid)

@app.get('/books/{bid}/pipeline/{id}/chapters/{chapter}')
def pipeline_detail(bid:str,id:str,chapter:int):
    with store.lock:
        row=store.db.execute('SELECT c.* FROM pipeline_chapters c JOIN book_pipelines r ON r.id=c.run WHERE r.id=? AND r.book=? AND c.chapter=?',(id,bid,chapter)).fetchone()
        if not row:raise ValueError('章節流程不存在')
        value=dict(row)
        for k in ('audit','recheck','result'):
            if value[k]:value[k]=json.loads(value[k])
        return value

@app.post('/books/{bid}/pipeline/preview')
def pipeline_preview(bid:str,body:dict):
    with store.lock:return review_state.preview(store,bid,body)

@app.post('/books/{bid}/pipeline')
def pipeline_start(bid:str,body:dict):
    profiles=body.get('profiles',{});key=body.get('request_key')
    if key is not None and (not isinstance(key,str) or not 8<=len(key)<=100):raise ValueError('開始請求識別碼無效')
    intent=dumps({'profiles':{k:book_pipeline.safe_config(profiles.get(k,{})) for k in ('translation','understanding')},'scope':body.get('scope'),'chapters':body.get('chapters')})
    with store.lock:
        if key:
            old=store.db.execute('SELECT * FROM pipeline_start_keys WHERE book=? AND request_key=?',(bid,key)).fetchone()
            if old:
                if old['intent']!=intent:raise Conflict('相同開始請求的設定不同，請重新確認')
                return {'id':old['run'],'reused':True}
        plan=review_state.preview(store,bid,body)
        if body.get('preview_revision') and body['preview_revision']!=plan['preview_revision']:raise Conflict('範圍或稿件已變更，請重新預覽')
        if not plan['chapters']:raise ValueError('此範圍沒有剩餘待處理章節')
        id=book_pipeline.create(store,bid,profiles,plan['chapters'],key,intent)
        book_pipeline.launch(store,id,profiles,pipeline_execute)
    return {'id':id}

@app.post('/books/{bid}/pipeline/{id}/action')
def pipeline_action(bid:str,id:str,body:dict):
    with store.lock:
        row=store.db.execute('SELECT book FROM book_pipelines WHERE id=?',(id,)).fetchone()
        if not row or row['book']!=bid:raise ValueError('流程不屬於這本書')
    if body.get('action')=='resume':book_pipeline.launch(store,id,body.get('profiles',{}),pipeline_execute)
    else:book_pipeline.action(store,id,body.get('action'))
    return {'saved':True}


@app.get('/events')
def events(after:int=0):
    with store.lock:return store.rows('SELECT * FROM events WHERE id>? ORDER BY id LIMIT 200',(after,))
@app.on_event('shutdown')
def shutdown():
    for r in book_pipeline.RUNTIME.values():r['stop'].set()
    for c in controls.values():c['cancel'].set()
    for c in list(active_clients):c.close()
    if catalog_client:catalog_client.close()
@app.post('/shutdown')
def stop():
    shutdown()
    if runner:runner.should_exit=True
    return {'ok':True}
if __name__=='__main__':
    sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1];BASE=f'http://127.0.0.1:{port}'
    print(json.dumps({'port':port,'token':TOKEN}),flush=True)
    runner=uvicorn.Server(uvicorn.Config(app,log_level='warning',access_log=False));runner.run(sockets=[sock])
