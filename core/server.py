import atexit,base64,hashlib,json,os,pathlib,secrets,sys,tempfile,threading,time,uuid
from contextlib import ExitStack
from model_runtime import runtime_dir
from fastapi import FastAPI,Request
from fastapi.responses import JSONResponse
from opencc import OpenCC
import uvicorn
from store import Store,Conflict,uid,dumps
import manuscript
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
import translation_plan
import usage as model_usage
import input_integrity
import basalt_draft
import llama_draft
import tw_conversion
import local_services,model_reports,model_checks,model_routes,chapter_routes
from providers import Codex,api_call,translate_api,ProviderError

def _running_tests(entrypoint, pytest_test, module_names):
    script = pathlib.Path(entrypoint)
    name = script.name.lower()
    if pytest_test or name in ('unittest', 'pytest', 'pytest.exe', 'pytest-script.py', 'py.test', 'py.test.exe'):
        return True
    if name == '__main__.py' and script.parent.name.lower() in ('unittest', 'pytest'):
        return True
    if script.suffix.lower() == '.py' and (script.stem.lower().startswith('test_') or script.stem.lower().endswith('_test')):
        return True
    unittest_frames = {'unittest.loader', 'unittest.main', 'unittest.runner', 'unittest.case', 'unittest.suite'}
    return any(module in unittest_frames or module.startswith('_pytest.') for module in module_names)


def _caller_modules():
    frame = sys._getframe(1)
    while frame is not None:
        yield frame.f_globals.get('__name__', '')
        frame = frame.f_back


def _startup_data(root, override, testing):
    default = root/'data'
    if not testing:
        return (pathlib.Path(override) if override is not None else default), None

    official = default.resolve()
    if override:
        selected = pathlib.Path(override).resolve()
        if selected.is_relative_to(official):
            raise RuntimeError('測試的 EPUB_DATA_DIR 不可指向正式書庫或其子目錄')
        return selected, None

    # Use a sibling of the official library so a redirected system TEMP cannot put test files inside it.
    if root.resolve().is_relative_to(official):
        raise RuntimeError('找不到正式書庫以外的測試暫存位置，請指定隔離的 EPUB_DATA_DIR')
    temporary = tempfile.TemporaryDirectory(prefix='.epub-server-test-', dir=root, ignore_cleanup_errors=True)
    return pathlib.Path(temporary.name), temporary


from import_jobs import Imports
from series_workshop import Workshop, check_fields
import source_catalog
import source_visibility
import reference_runs,reference_scope,series_memory,reference_delivery
import manual_analysis, core_startup, desktop_contract, migrations

ROOT=pathlib.Path(__file__).resolve().parent.parent
try:
    DATA,_test_data_directory=_startup_data(
        ROOT, os.environ.get('EPUB_DATA_DIR'),
        _running_tests(sys.argv[0] if sys.argv else '', os.environ.get('PYTEST_CURRENT_TEST'), _caller_modules()),
    )
    # All entry points, including an imported server, must pass through the same
    # ownership check before Store (schema upgrades, import cleanup and recovery).
    with ExitStack() as startup:
        _session=core_startup.Session(ROOT,DATA,api_version=desktop_contract.API,
                                      library_version=migrations.SCHEMA,serve=__name__=='__main__')
        startup.callback(_session.close)
        BUILD=_session.build
        store=Store(DATA)
        startup.callback(store.db.close)
        book_pipeline.recover(store)
        manual_analysis.recover(store)
        imports=Imports(store)
        workshop=Workshop(store)
        reference_runs.recover(store)
        # On failed import or normal exit, close the database before releasing ownership.
        atexit.register(startup.pop_all().close)
except Exception as exc:
    if __name__!='__main__':
        raise
    if isinstance(exc,migrations.UnsupportedSchema):
        exc=core_startup.StartupError('incompatible_api',str(exc),'check_version')
    core_startup.report_failure(exc)
    raise SystemExit(2) from None
app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
# Keep the standalone integration override, but never pass it on to model processes.
_override=os.environ.pop('EPUB_ADMIN_TOKEN',None) if __name__=='__main__' else os.environ.get('EPUB_ADMIN_TOKEN')
TOKEN=(_override if _session.host=='standalone' else None) or secrets.token_urlsafe(32)
del _override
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
    except (ValueError,KeyError,TypeError) as e:return JSONResponse(input_integrity.error_payload(e),409 if isinstance(e,Conflict) else 400)
@app.exception_handler(ValueError)
async def bad(request,e):return JSONResponse(input_integrity.error_payload(e),409 if isinstance(e,Conflict) else 400)
@app.get('/health')
def health():return {'ok':True,'demo_version':BUILD['version'],'build':BUILD}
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
def library_page(tab:str='projects',query:str='',sort:str='recent',filter:str='all',offset:int=0,limit:int=24,standalone:bool=False):
    import library
    return library.page(store,tab,query,sort,filter,offset,limit,standalone)
@app.get('/library/series')
def series_list():return workshop.series()
@app.get('/library/series/{series_id}')
def series_get(series_id:str):return workshop.series(series_id)
@app.get('/library/series/{series_id}/sources')
def series_sources(series_id:str):return source_catalog.catalog(store,series_id)
@app.post('/library/series/{series_id}/sources')
def series_source_action(series_id:str,body:dict):return source_catalog.execute(workshop,series_id,body)
@app.post('/library/series/{series_id}/sources/reference/{operation}')
def series_reference(series_id:str,operation:str,body:dict):
    if operation=='usage':
        import native_usage
        return native_usage.history(store,series_id,body)
    if operation=='start':
        return reference_runs.start(store,ROOT,series_id,body)
    handlers={'page':reference_scope.page,'preview':reference_runs.preview,'runs':reference_runs.status,
              'batches':reference_runs.batches,
              'items':series_memory.inventory,'detail':series_memory.detail,'lookup':reference_delivery.preview}
    if operation not in handlers:
        raise ValueError('未知的參考操作')
    return handlers[operation](store,series_id,body)
@app.post('/books/{bid}/native-lookup')
def native_lookup_action(bid:str,body:dict):
    import native_lookup
    return native_lookup.handle(store,bid,body)
@app.post('/library/series/{series_id}/sources/artwork')
def series_artwork(series_id:str,body:dict):
    import series_art
    return series_art.preview(workshop,series_id,body)
@app.post('/library/series/{series_id}/sources/alignment')
def series_alignment(series_id:str,body:dict):
    import parallel_text
    return parallel_text.preview(store,series_id,body)
@app.post('/library/series/{series_id}/sources/paragraphs')
def series_source_paragraphs(series_id:str,body:dict):return source_visibility.paragraphs(store,series_id,body)
@app.post('/library/series/{series_id}/sources/image')
def series_source_image(series_id:str,body:dict):return source_catalog.image(workshop,series_id,body)
@app.post('/library/series/{series_id}/sources/check')
def series_source_check(series_id:str,body:dict):return source_visibility.check(store,series_id,body)
@app.post('/imports/batches/{batch}/entries/{entry}/source-preview')
def series_source_preview(batch:str,entry:str,body:dict):return source_catalog.stage(workshop,batch,entry,body)
@app.post('/imports/batches')
def workshop_start(body:dict):
    check_fields(body,('paths','encoding'))
    return workshop.start(body.get('paths'),body.get('encoding','auto'))
@app.get('/imports/batches/{batch}')
def workshop_get(batch:str):return workshop.get(batch)
@app.post('/imports/batches/{batch}/retry')
def workshop_retry(batch:str,body:dict):
    check_fields(body,('entry','encoding'))
    return workshop.retry(batch,body.get('entry'),body.get('encoding'))
@app.post('/imports/batches/{batch}/cancel')
def workshop_cancel(batch:str):return workshop.cancel(batch)
@app.post('/imports/batches/{batch}/publish')
def workshop_publish(batch:str,body:dict):return workshop.publish(batch,body)
@app.get('/imports/batches/{batch}/entries/{entry}')
def workshop_entry(batch:str,entry:str):return workshop.entry(batch,entry)
@app.post('/imports/batches/{batch}/entries/{entry}/preview')
def workshop_entry_preview(batch:str,entry:str,body:dict):return workshop.preview_entry(batch,entry,body)
@app.get('/imports/batches/{batch}/entries/{entry}/image')
def workshop_entry_image(batch:str,entry:str,occurrence:str):return workshop.image(occurrence,batch=batch,entry=entry)
@app.get('/imports/batches/{batch}/entries/{entry}/paragraphs')
def workshop_entry_paragraphs(batch:str,entry:str,section:str,offset:int=0):return workshop.paragraphs(section,offset,batch=batch,entry=entry)
@app.post('/books/{bid}/context-preview')
def context_preview(bid:str,body:dict):
    from context_preview import preview
    return preview(store,bid,body)

@app.post('/books/{bid}/context-history')
def context_history(bid:str,body:dict):
    from desktop_context import history
    return history(store,bid,body)

@app.get('/books/{bid}/volumes/guidance')
def volume_guidance(bid:str):
    import hierarchy_context
    return hierarchy_context.listing(store,bid)

@app.post('/books/{bid}/volumes/guidance')
def save_guidance(bid:str,body:dict):
    import hierarchy_context
    return hierarchy_context.save(store,bid,body)

@app.get('/books/{bid}/hierarchy')
def book_tree(bid:str,series:bool=False):
    import hierarchy
    return hierarchy.tree(store,bid,series=series)

@app.get('/books/{bid}/hierarchy/paragraphs')
def chapter_paragraphs(bid:str,chapter:int,offset:int=0,limit:int=50,anchor:str|None=None,ids:bool=False):
    import hierarchy
    return hierarchy.paragraphs(store,bid,chapter,offset,limit,anchor,ids)

@app.post('/books/{bid}/hierarchy/selection')
def series_selection(bid:str,body:dict):
    import hierarchy
    return hierarchy.selection_preview(store,bid,body)

@app.get('/books/{bid}/volumes')
def book_volumes(bid:str):
    import volume_plan
    with store.lock:return volume_plan.view(store,bid)
@app.post('/books/{bid}/volumes/preview')
def preview_volumes(bid:str,body:dict):
    import volume_plan
    return volume_plan.change(store,bid,body)
@app.post('/books/{bid}/volumes')
def save_volumes(bid:str,body:dict):
    import volume_plan
    return volume_plan.save(store,bid,body)
@app.get('/books/{bid}/layout')
def workshop_layout(bid:str):return workshop.layout(bid)
@app.post('/books/{bid}/layout/preview')
def workshop_preview(bid:str,body:dict):return workshop.preview(bid,body)
@app.post('/books/{bid}/layout/publish')
def workshop_layout_publish(bid:str,body:dict):return workshop.publish_layout(bid,body)
@app.post('/books/{bid}/layout/export')
def workshop_layout_export(bid:str,body:dict):return workshop.export(bid,body)
@app.get('/books/{bid}/layout/image')
def workshop_layout_image(bid:str,occurrence:str):return workshop.image(occurrence,book=bid)
@app.get('/books/{bid}/layout/paragraphs')
def workshop_layout_paragraphs(bid:str,section:str,offset:int=0):return workshop.paragraphs(section,offset,book=bid)
@app.get('/books/{bid}/overview')
def project_overview(bid:str):return review_state.overview(store,bid)
@app.get('/books/{bid}/decisions')
def project_decisions(bid:str,offset:int=0):return review_state.decision_log(store,bid,offset)
@app.get('/books/{bid}/issues')
def project_issues(bid:str,chapter:int|None=None,state:str='pending',offset:int=0,focus:str|None=None):
    return review_state.issues(store,bid,chapter,state,offset,focus=focus)
@app.post('/books/{bid}/issues/{id}/decision')
def issue_decision(bid:str,id:str,body:dict):return review_state.decide(store,bid,id,body)
@app.get('/books/{bid}/issues/{id}/history')
def issue_history(bid:str,id:str):return review_state.history(store,bid,id)
@app.post('/units/{id}/attention')
def set_attention(id:str,body:dict):
    import manual_review
    return manual_review.save(store,id,body)

@app.get('/units/{id}/coverage')
def coverage_detail(id:str):
    import translation_coverage
    return translation_coverage.detail(store,id)
@app.post('/units/{id}/coverage')
def coverage_decision(id:str,body:dict):
    import translation_coverage
    return translation_coverage.decide(store,id,body)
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
@app.get('/editions/{id}/text-file')
def edition_text_file(id:str):return workshop.edition_text(id)
@app.post('/editions/{id}/retry')
def edition_retry(id:str):
    editions.finish(store,id)
    return editions.get(store,id)
@app.get('/editions/{id}/reading-state')
def edition_position(id:str):return editions.reading_state(store,id)
@app.post('/editions/{id}/reading-state')
def edition_position_save(id:str,body:dict):return editions.reading_state(store,id,body)
@app.get('/books/{bid}/export-preview')
def edition_preview(bid:str,volume:str|None=None):return editions.preview(store,bid,volume)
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
@app.get('/books/{bid}/draft-copies')
def book_draft_copies(bid:str):return drafts.copies(store,bid)
@app.get('/units/{id}/draft/compare/{key}')
def draft_compare(id:str,key:str):
    with store.lock:
        return dict(drafts.comparison(store,id,key),unit=unit_detail(id))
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
        import manual_review
        return dict(u,tw=tw_conversion.details(store,u['selected']),attention=manual_review.decision(store,u),translation=r['text'] if r else None,author=r['author'] if r else None,rendered_source=reader.fragment(u,u['source_text']),plain_source=understanding.plain(u),verification_basis=review_state.projection(store,u['book'])['_unit_basis'].get(u['id']))
@app.post('/units/{id}/edit')
def edit(id:str,body:dict):
    with store.atomic_write():
        rid=store.edit(id,body['text'],body['version'],draft_version=body.get('draft_version'),recovery=body.get('recovery'))
        return {'id':rid,'draft':drafts.get(store,id)}
@app.post('/units/{id}/select')
def select(id:str,body:dict):
    with store.atomic_write():
        store.select(id,body['candidate'],body['version'],body.get('locked',True))
        return {'ok':True,'draft':drafts.get(store,id)}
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
    if backend not in model_routes.MODEL_BACKENDS or not config.get('model'):raise ValueError('請設定小段翻譯模型')
    if config.get('local_only') and backend in ('codex','external','antigravity'):raise ValueError('僅本機模式禁止 Codex 與外部 MCP')
    with store.lock,store.db:
        plan,specs=term_impacts.specs(store,bid,pid,body.get('ids'))
        if plan['job']:return {'id':plan['job'],'units':len(plan['selected_ids'])}
        book_pipeline.block_manual(store,bid)
        if store.db.execute("SELECT 1 FROM jobs WHERE book=? AND state IN ('running','queued','paused')",(bid,)).fetchone():raise Conflict('這本書已有進行中的工作')
        book=store.db.execute('SELECT * FROM books WHERE id=?',(bid,)).fetchone()
        config.update(task='repair_terms',language=book['language'],_term_specs=specs,chapter_contexts=None)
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
        rows=store.rows('SELECT m.request,m.stage,m.data,m.created FROM model_usage m JOIN jobs j ON j.id=m.job WHERE j.book=? ORDER BY m.created',(bid,))
        import context_plan
        deliveries={rid:context_plan.delivery_summary(store,rid) for rid in {r['request'] for r in rows} if rid}
        return [dict(r,data=json.loads(r['data']),mcp_delivery=deliveries.get(r['request'])) for r in rows]
@app.get('/books/{bid}/review-chapters')
def review_chapters(bid:str):return chapter_review.chapter_index(store,bid)
@app.get('/books/{bid}/chapter-reviews')
def chapter_reviews(bid:str):return chapter_review.list_results(store,bid)
@app.post('/books/{bid}/reference-mode')
def reference_mode(bid:str,body:dict):
    import reference_examples
    return reference_examples.set_mode(store,bid,body)

@app.get('/books/{bid}/chapter-reviews/{review_id}/input')
def review_input(bid:str,review_id:str):
    with store.lock:
        row=store.db.execute('SELECT snapshot FROM chapter_reviews WHERE id=? AND book=?',(review_id,bid)).fetchone()
        if not row:raise ValueError('核對結果不屬於這本書')
        snapshot=json.loads(row[0])
        if snapshot.get('_reference_pins'):
            import reference_examples
            reference_examples.guard(store,bid,snapshot)
        if not review_transport.enabled(snapshot):return {'presentation':'legacy','pages':[{'page':0,'text':dumps(chapter_review.public(snapshot))}]}
        return {k:v for k,v in snapshot['_render'].items() if k!='pages'}|{'pages':[{'page':p['page'],'text':p['text']} for p in snapshot['_render']['pages']]}

@app.get('/books/{bid}/chapter-reviews/{review_id}/person-occurrences')
def person_occurrences(bid:str,review_id:str,entity:str,ordinal:int=0,position:int=0):
    from person_search import occurrences
    with store.lock:return occurrences(store,bid,review_id,entity,ordinal,position)

@app.post('/books/{bid}/chapter-reviews/{review_id}/person-occurrences')
def choose_occurrence(bid:str,review_id:str,body:dict):
    from person_search import decide
    with store.lock,store.db:return decide(store,bid,review_id,body['entity'],body)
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
    if backend not in model_routes.MODEL_BACKENDS or not config.get('model'):raise ValueError('請先設定局部修正模型')
    if config.get('output_mode') in ('plain','galtransl','sakura'):raise ValueError('此初譯轉接無法產生指定片段的 JSON，請選擇支援 JSON 的修正模型')
    if config.get('local_only') and backend in ('codex','external','antigravity'):raise ValueError('Codex 與外部 MCP 不屬於純本機模式')
    with store.lock,store.db:
        book_pipeline.block_manual(store,bid)
        if store.db.execute("SELECT 1 FROM jobs WHERE book=? AND state IN ('running','queued','paused')",(bid,)).fetchone():raise Conflict('這本書已有進行中的工作')
        plan=chapter_review.repair_plan(store,bid,body.get('ids'));book=store.db.execute('SELECT * FROM books WHERE id=?',(bid,)).fetchone()
        config.update(task='repair_review',language=book['language'],_repair_specs=plan,chapter_contexts=None)
        jid=uid();persist={k:v for k,v in config.items() if k not in ('api_key','chapter_contexts','_repair_specs')}
        persist['finding_ids']=body['ids']
        store.db.execute('INSERT INTO jobs(id,book,config,state,total,created) VALUES(?,?,?,?,?,?)',(jid,bid,dumps(persist),'queued',len(plan),time.time()))
        for fid in body['ids']:store.db.execute("UPDATE review_findings SET state='repairing' WHERE id=?",(fid,))
        controls[jid]={'cancel':threading.Event(),'pause':threading.Event(),'finished':False}
    threading.Thread(target=worker,args=(jid,list(plan),config,store.terms(bid)),daemon=True).start()
    return {'id':jid,'units':len(plan),'findings':len(body['ids'])}
@app.post('/books/{bid}/issues/{iid}/local-repair')
def local_issue_repair(bid:str,iid:str,body:dict):
    import finalization,local_repair
    with store.lock:
        item=next((i for i in review_state.projection(store,bid)['issues'] if i['id']==iid),None)
        if not item or item['kind']!='translation' or item['state'] not in ('open','stale','warning'):raise Conflict('此問題不再需要修正，請重新載入')
        if body.get('basis')!=item['basis'] or body.get('decision_version')!=item['decision_version']:raise Conflict('問題或稿件已變更，請重新選取')
        u=store.unit(item['unit_id']);finalization.guard_model_edit(store,u)
        current=store.db.execute('SELECT text FROM revisions WHERE id=?',(u['selected'],)).fetchone()
        if not current:raise Conflict('請先選用初稿，再進行局部修正')
        quote=body.get('before')
        if u['book']!=bid:raise Conflict('局部修正不屬於這本書')
        a,b=local_repair.locate(current['text'],quote,body)
        if ('start_cp' in body or 'occurrence' in body) and (body.get('revision')!=u['selected'] or body.get('unit_version')!=u['version']):
            raise Conflict('本段譯稿已更新，請重新框選')
        config=dict(body.get('config',{}))
        if config.get('output_mode') in ('plain','galtransl','sakura') or config.get('backend')=='convert':raise ValueError('局部修正請使用支援 JSON 的理解模型；純文字 GalTransl 保留供初譯')
        config['task']='rewrite_selection'
        return start_job({'book':bid,'config':config,'scope':'selected','unit':u['id'],'only_missing':False,
                          'selection':{'base_revision_id':u['selected'],'unit_version':u['version'],'start':a,'end':b,'text':quote,
                                       'instruction':('只修此引句中與下列問題有關的錯誤；不可擅猜姓名漢字：'+item['reason'])[:1000]}})

@app.get('/jobs/{jid}/repair-result')
def local_repair_result(jid:str):
    with store.lock:
        job=store.db.execute('SELECT * FROM jobs WHERE id=?',(jid,)).fetchone()
        if not job or json.loads(job['config']).get('task')!='rewrite_selection':raise ValueError('不是局部修正工作')
        r=store.db.execute('SELECT * FROM requests WHERE job=? ORDER BY rowid DESC LIMIT 1',(jid,)).fetchone()
        receipt=json.loads(r['receipt']) if r and r['receipt'] else {}
        candidate=store.db.execute('SELECT * FROM revisions WHERE id=?',(receipt.get('candidate_id'),)).fetchone()
        unit=store.unit(r['unit']) if r else None
        if unit:
            current=store.db.execute('SELECT text FROM revisions WHERE id=?',(unit['selected'],)).fetchone()
            unit['translation']=current['text'] if current else None
        return {'state':job['state'],'error':job['error'],'candidate':dict(candidate) if candidate else None,'unit':unit,'name_conflicts':receipt.get('name_conflicts',[]),'new_name_conflicts':receipt.get('new_name_conflicts',[])}

@app.post('/jobs/{jid}/apply-repair')
def apply_local_repair(jid:str,body:dict):
    import finalization,name_consistency
    with store.lock,store.db:
        result=local_repair_result(jid);u=result['unit'];candidate=result['candidate']
        if result['state']!='completed' or not candidate:raise Conflict('局部修正尚未完成')
        book_pipeline.block_manual(store,u['book']);finalization.guard_model_edit(store,u)
        req=store.db.execute('SELECT snapshot FROM requests WHERE job=?',(jid,)).fetchone();snap=json.loads(req['snapshot'])
        if body.get('version')!=u['version']:raise Conflict('稿件已更新，請重新比較')
        span=selection_edit.prepare(u,{'text':u['translation']},snap['selection'])
        if candidate['unit']!=u['id'] or snap['current_translation']!=u['translation']:
            raise Conflict('局部修正基準不同，未套用')
        import local_repair
        local_repair.validate_ranges(u['translation'],candidate['text'],[(span['start'],span['end'])])
        if name_consistency.introduced(store,u,u['translation'],candidate['text']):raise Conflict('候選新增稱呼分歧，請先確認人物對應；未套用')
        store.select(u['id'],candidate['id'],u['version'],True)
        store.event('issue.partial_repair_applied',{'unit':u['id'],'job':jid,'candidate':candidate['id'],'whole_unit_finalized':False})
        return {'saved':True,'whole_unit_finalized':False}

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
    if body.get('volume') is not None:
        raise ValueError('請從匯出閱讀成品選取卷次')
    import publication_gate
    draft=body.get('draft',False)
    bilingual=body.get('bilingual',False)
    if type(draft) is not bool or type(bilingual) is not bool:raise ValueError('匯出選項無效')
    with store.atomic_write():
        current=editions.preview(store,bid)
        editions.verify_preview(current,body,draft)
        links={}
        data,missing=store.export(bid,bilingual,draft,link_report=links)
        if links.get('unresolved_links') and body.get('acknowledge_saved') is not True:
            raise ValueError('試閱草稿將略過連結，請先確認匯出摘要')
        source=manuscript.source_hash(store,bid)
        manifest=dict(links,source_sha256=source,revisions=publication_gate.selected(store,bid),missing=len(missing))
        publication_gate.freeze(manifest,current,data,draft)
        publication_gate.finish(manifest,data,epub.digest(data))
        links.pop('publication_audit',None)
    return {**links,'data':base64.b64encode(data).decode(),'missing':len(missing),'sha256':epub.digest(data),'source_sha256':source,'source_path':imports.jobs.get(bid,{}).get('source_path')}
@app.post('/context/budget')
def context_budget(body:dict):
    import context_plan
    adapter=body.get('local_adapter')
    defaults={'sakura':(4096,2048),'galtransl':(8192,4096),'ollama_structured':(8192,1024)}
    if adapter is not None and adapter not in defaults:raise ValueError('不支援的本機轉接預算')
    config=context_plan.local_config(body,*defaults[adapter]) if adapter else body
    result=context_plan.budgets(config)
    if adapter:result.update(context_limit_source='local_num_ctx_option',local_adapter=adapter)
    return result

@app.post('/models/test')
def start_model_test(body:dict):
    return model_checks.start(ROOT,body)

@app.get('/models/test/{token}')
def model_test_status(token:str):
    return model_checks.status(token)

@app.post('/models/test/{token}/cancel')
def cancel_model_test(token:str):
    return model_checks.status(token,True)

@app.post('/models')
def models(body:dict):
    body=llama_draft.migrate_profile(body)
    model_routes.validate(body.get('profile_role','translation'),body)
    if body['backend'] in model_routes.NATIVE_BACKENDS:
        from providers import native_models
        return native_models(body)
    if local_services.target(body):return local_services.inspect(body)
    if body['backend']=='antigravity':
        from antigravity import Antigravity,ACPError
        try:
            with Antigravity(ROOT) as client:return client.catalog(body.get('model'))
        except ACPError as e:return {'logged_in':False,'models':[],'status':'not_ready','message':'需要登入 Antigravity CLI；桌面程式登入不代表 ACP 已授權。' if 'Authentication required' in str(e) else str(e)}

    if body['backend']=='external':return {'logged_in':False,'models':[],'external':True}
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
    import codex_home
    with catalog_lock:
        client=get_catalog_client()
        if codex_home.subscription(client.account()):return {'logged_in':True}
        r=client.call('account/login/start',{'type':'chatgpt'})
        if not r.get('authUrl'):raise ValueError('Codex 未提供登入網址，請重新連線後再試')
        return {'logged_in':False,'url':r['authUrl']}
@app.get('/codex/status')
def codex_status():
    import codex_home
    with catalog_lock:return {'logged_in':codex_home.subscription(get_catalog_client().account())}
@app.get('/jobs')
def jobs():
    with store.lock:return store.rows("SELECT id,book,state,done,total,error,created,json_extract(config,'$.task') AS task,json_extract(config,'$._scope') AS scope,json_extract(config,'$._chapter') AS chapter,json_extract(config,'$._unit') AS unit,json_extract(config,'$._pipeline_id') AS pipeline_id,json_extract(config,'$._pipeline_stage') AS stage,json_extract(config,'$.model') AS model,json_extract(config,'$.backend') AS backend,json_extract(config,'$.manual_windows') AS manual_windows FROM jobs WHERE json_extract(config,'$._manual_parent') IS NULL ORDER BY created DESC LIMIT 30")
def status(jid,state=None,message=None):
    with store.lock,store.db:
        if state:store.db.execute("UPDATE jobs SET state=?,error=? WHERE id=? AND (state!='cancelled' OR ?='cancelled')",(state,message,jid,state))
        elif message:store.db.execute('UPDATE jobs SET error=? WHERE id=?',(message,jid))
def assignment(jid,epoch,u,config,terms):
    with store.lock:
        prev=store.rows('SELECT data FROM units WHERE book=? AND ordinal<? AND chapter=? AND id NOT IN (SELECT member FROM unit_groups) ORDER BY ordinal DESC LIMIT 4',(u['book'],u['ordinal'],u['chapter']))
        current=store.db.execute('SELECT text FROM revisions WHERE id=?',(u['selected'],)).fetchone() if u['selected'] else None
    if config.get('_selected_only'):prev=[]
    import finalization,name_consistency
    if config.get('task','translate') not in ('extract_catalog','understand_chapters',chapter_review.TASK):finalization.guard_model_edit(store,u)
    known=[t for t in terms if t['kind']!='記憶' and any(x and x in understanding.plain(u) for x in term_forms.sources(t))]
    memories=[t for t in terms if t['kind']=='記憶']
    # Demo memory is user-authored book-level guidance, not automatically inferred facts.
    result={'source_language':config['language'],'target_language':'zh-TW','task':config.get('task','translate'),'unit_id':u['id'],'source_revision':u['book'],'source_sha256':u['source_sha256'],'source_text':u['source_text'],'current_translation':current['text'] if current else None,'terms':known,'book_guidance':memories,'previous_source':'\n'.join(json.loads(x['data'])['source_text'] for x in reversed(prev))[-4000:]}
    import context_access
    with store.lock:
        access=context_access.scope(store,u['book'],[u['chapter']])
    result['name_consistency_context']=name_consistency.context(store,u,access=access)
    if u.get('parts'):result['segmentation']={'kind':'translation_context','source_blocks':len(u['parts']),'boundary_tokens':u['boundaries'],'instruction':'這是一個連續上下文區塊。完整閱讀所有原文後一起翻譯；每個換行標記保留在相鄰原文對應譯文之間，不可把所有譯文擠到單一行。'}
    if config.get('task','translate')=='translate' and translation_plan.policy(config)=='retranslate':result['replacement_basis']={'selected':u['selected'],'version':u['version']}
    if config.get('task')=='extract_catalog':result['output_contract']=catalog_discovery.CONTRACT
    if config.get('task')=='rewrite_selection':
        result['selection']=selection_edit.prepare(u,current,config['selection'])
        result['output_contract']='只提交 selection.text 的替換片段；current_translation 是上下文，不要回傳整段。保留選取片段內的格式標記，範圍外文字由程式保留。'
    if config.get('task')!='extract_catalog':result['format_contract']=format_guard.contract(u,result['selection']['text'] if result.get('selection') else None)
    sakura=result['task']=='translate' and config.get('output_mode')=='sakura'
    if not sakura:
        result['human_checked_context']=review_state.human_context(store,u['book'],access['before']-1,access=access)
    # A chapter-wide analysis cannot establish what was known at an earlier
    # sentence. Unscoped overviews/relationships stay in the local editor.
    if config.get('task')!='extract_catalog':result['chapter_context']=None
    approved=config.get('chapter_contexts')
    if approved is None:
        approved=understanding.approved_context(store,u['book'],access=access) if access['before'] else {}
    earlier=context_access.approved_summaries(approved,access)
    if earlier and not sakura:
        previous=max(earlier);context=earlier[previous]
        result['previous_chapter_summary']={'chapter':previous,'scope_chapters':context.get('scope_chapters',[previous]),'summary':context['chapter_summary'],'instruction':'只作前情參考，不得把摘要事件補入本段譯文。'}
    if config.get('task','translate')=='translate' and config.get('backend')!='convert':
        result['draft_signals_requested']=True;result['output_contract']=draft_signals.CONTRACT
    if config.get('task')=='repair_review':
        spec=config['_repair_specs'][u['id']]
        if u['selected']!=spec['revision'] or u['version']!=spec['version']:raise Conflict('待修正譯稿已改版，請重新核對')
        import local_repair
        local_repair.ranges(current['text'],spec['issues'])
        result['repair_spec']=spec
        result.pop('segmentation',None)
        result.pop('format_contract',None)
        result['output_contract']=local_repair.CONTRACT
    if config.get('task')=='repair_terms':
        spec=config['_term_specs'][u['id']];term_impacts.verify_item(store,u['book'],{'term':spec['term']},dict(spec,unit_id=u['id']))
        result['term_repair']=spec
        import local_repair
        result['term_repair_ranges']=local_repair.term_ranges(store,u,current['text'],spec)
        result['output_contract']='只修改 term_repair_ranges 對應的名稱；其餘文字不可改動。回傳完整區塊候選，不自動套用。'
    import person_context
    person_context.attach(store,u['book'],result,'repair' if config.get('task') in ('repair_review','repair_terms','rewrite_selection') else 'translate')
    import hierarchy_context
    hierarchy_context.attach(store,u['book'],result,'translate',config,[u['chapter']])
    reference_delivery.attach(store,u,config,terms,result)
    return result

def archive_saved_chats(attempt=None,client=None):
    import dispatch_recovery,logging
    from contextlib import ExitStack
    try:
        rows=dispatch_recovery.pending_archives(store,attempt)
        if not rows:return
        with ExitStack() as stack:
            clients={} if client is None else {(client.origin,client.principal):client}
            for row in rows:
                try:
                    key=row['origin'],row['principal']
                    if key not in clients:
                        clients[key]=None
                        clients[key]=stack.enter_context(Codex(ROOT,history=row))
                    rpc=clients[key]
                    if rpc is None:continue
                    if dispatch_recovery.archive_saved(rpc,row):
                        with store.lock,store.db:
                            store.db.execute("UPDATE dispatch_remote SET status='archived',checked=? WHERE attempt=?",(time.time(),row['attempt']))
                except Exception:
                    logging.getLogger(__name__).warning('Codex 工作聊天封存待重試：%s',row['attempt'])
    except Exception:
        logging.getLogger(__name__).warning('無法整理 Codex 工作聊天，下次啟動將再核對')

def ensure_idle(jid):
    if jid in controls and not controls[jid].get('finished',False):
        raise Conflict('原工作還在收尾，請稍後重新檢查派送')

def recover_dispatches(jid,only=None):
    import recovery_work
    ensure_idle(jid)
    return recovery_work.recover(store,jid,translate_api,submit,lambda entry:Codex(ROOT,history=entry),archive_saved_chats,only=only)

@app.get('/books/{bid}/dispatches')
def dispatches(bid:str):
    import recovery_work
    return recovery_work.history(store,bid)

@app.post('/books/{bid}/dispatches/{rid}/acknowledge-effort')
def acknowledge_effort(bid:str,rid:str,body:dict):
    return model_reports.acknowledge(store,bid,rid,body.get('updated'))

@app.post('/books/{bid}/dispatches/{rid}/recover')
def dispatch_recover(bid:str,rid:str):
    with store.lock:
        row=store.db.execute("""SELECT j.id,r.receipt FROM requests r JOIN jobs j ON j.id=r.job
                               WHERE r.id=? AND j.book=?""",(rid,bid)).fetchone()
        if not row:raise ValueError('找不到本書的派送紀錄')
        if row['receipt']:
            return {'results':[dict(request=rid,state='recovered',reason='已有保存回執，未重新派送')]}
    return recover_dispatches(row['id'],only=rid)

@app.post('/books/{bid}/dispatches/{rid}/abandon')
def abandon_dispatch(bid:str,rid:str,body:dict):
    import dispatch_state
    with store.lock:
        ensure_idle(body.get('job'))
        return dispatch_state.abandon(store,bid,rid,body)

@app.post('/books/{bid}/dispatches/{rid}/continue')
def continue_dispatch(bid:str,rid:str,body:dict):
    import recovery_work
    with store.lock:
        ensure_idle(body.get('job'))
        work=recovery_work.prepare_continuation(store,bid,rid,body)
        jid=work[0]['job']
        control=controls[jid]={'cancel':threading.Event(),'pause':threading.Event(),'finished':False}
        threading.Thread(target=recovery_work.continue_missing,
          args=(store,work,translate_api,submit,control,ROOT),daemon=True).start()
        return dict(job=jid,state='running')

@app.post('/jobs/{id}/recover')
def recover_job(id:str):
    with store.lock:
        manual=manual_analysis.owns(store,id)
        ids=[r['job'] for r in store.rows('SELECT job FROM stage_tasks WHERE plan=? AND job IS NOT NULL',(manual['plan'],))] if manual else [id]
    return {'jobs':[recover_dispatches(jid) for jid in ids]}

def submit(request_id,text,_transaction=True,*,partial_signals=False):
    import dispatch_state
    from contextlib import nullcontext
    with store.lock,(store.atomic_write() if _transaction else nullcontext()):
        receipt=_submit(request_id,text,partial_signals=partial_signals)
        dispatch_state.saved(store,request_id)
        return receipt

def _submit(request_id,text,*,partial_signals=False):
    with store.lock:
        r=store.db.execute('SELECT * FROM requests WHERE id=?',(request_id,)).fetchone()
        if not r:raise ValueError('未知請求')
        j=store.db.execute('SELECT * FROM jobs WHERE id=?',(r['job'],)).fetchone()
        if j['epoch']!=r['epoch'] or j['state']=='cancelled':raise Conflict('STALE_EPOCH：工作已取消')
        if not isinstance(text,str):raise ValueError('候選必須是文字')
        body_hash=epub.digest(text.encode())
        if r['receipt']:
            receipt=json.loads(r['receipt'])
            if receipt['hash']!=body_hash:raise Conflict('同一請求已提交不同候選')
            return receipt
        import dispatch_state
        dispatch_state.live(store,request_id)
        dispatch_state.check(store,request_id,json.loads(r['snapshot']),legacy=True)
        import tool_payloads
        tool_payloads.require_complete(store,request_id)
        import memory_pages
        memory_pages.require_complete(store,request_id,json.loads(r['snapshot']))
        input_integrity.require_ready(store,request_id)
        input_integrity.resolve(store,request_id,'submit')
        snapshot=json.loads(r['snapshot'])
        if snapshot.get('task')==chapter_review.TASK:return chapter_review.save_result(store,r,j,snapshot,text,body_hash)
        if snapshot.get('task')=='understand_chapters':return understanding.save_result(store,r,j,snapshot,text,body_hash)
        u=store.unit(r['unit'])
        if 'person_context' in snapshot:
            from person_search import matches
            if not matches(store,snapshot,u):raise Conflict('此段的人工稱呼已修改，舊模型回覆未套用')
        import finalization
        if snapshot.get('task')!='extract_catalog':finalization.guard_model_edit(store,u)
        if snapshot.get('_paragraph_scope',{}).get('source',snapshot.get('source_sha256'))!=u['source_sha256']:raise Conflict('來源已變更，請重新建立工作；回覆未套用')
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
        part=snapshot.get('_paragraph_scope')
        if part:
            import paragraph_drafts
            target=paragraph_drafts.verified(u,snapshot)
        if snapshot.get('draft_signals_requested'):
            text,signals=draft_signals.parse(text,target if part else u,discard_ungrounded=basalt_draft.selected(json.loads(j['config'])))
            if partial_signals:
                signals['reported']=False
        if part:
            text=paragraph_drafts.assemble(store,u,snapshot,text,request_id)
            if text is None:
                receipt=dict(saved=True,hash=body_hash,paragraphs=part['blocks'],partial=True)
                store.db.execute('UPDATE requests SET receipt=? WHERE id=?',(dumps(receipt),request_id))
                store.db.execute('UPDATE jobs SET done=done+1 WHERE id=?',(j['id'],))
                store.event('paragraph.saved',dict(request=request_id,unit=u['id'],count=len(part['blocks'])))
                return receipt
            # A fragment cannot attest to names or doubts in the whole unit.
            signals=None
        if snapshot.get('task')=='rewrite_selection':text=selection_edit.merge(snapshot,u,text)
        if snapshot.get('task')=='repair_review':
            import local_repair
            text=local_repair.merge_review(snapshot,text)
        if snapshot.get('task')=='repair_terms':
            import local_repair
            text=local_repair.validate_ranges(snapshot['current_translation'],text,snapshot['term_repair_ranges'])
        if snapshot.get('prior_examples'):
            import reference_examples
            reference_examples.reject_copy(snapshot,u['source_text'],text)
        basis=part or snapshot.get('replacement_basis')
        if basis and (u['locked'] or u['selected']!=basis['selected'] or u['version']!=basis['version'] or store.db.execute('SELECT 1 FROM workspace_drafts WHERE unit=?',(u['id'],)).fetchone()):raise Conflict('重新翻譯期間譯稿已被修改或鎖定；未更換目前稿件')
        epub.validate_text(u,text);cid=uid();author=json.loads(j['config'])['backend']
        import name_consistency
        name_conflicts=name_consistency.check(store,u,text,(signals or {}).get('names',[]))
        store.db.execute('INSERT INTO revisions VALUES(?,?,?,?,?,?)',(cid,u['id'],text,author,time.time(),request_id))
        if signals is not None:store.db.execute('INSERT INTO draft_signals VALUES(?,?)',(cid,dumps(signals)))
        if signals is not None:name_consistency.propose(store,u,request_id,signals,text)
        if not name_conflicts and (u['selected'] is None or basis) and not u['locked']:store.select_machine_revision(u,cid)
        if snapshot.get('task')=='repair_review':
            for issue in snapshot['repair_spec']['issues']:store.db.execute("UPDATE review_findings SET state='generated',candidate=?,version=version+1 WHERE id=?",(cid,issue['id']))
        receipt={'candidate_id':cid,'hash':body_hash,'saved':True,'name_conflicts':name_conflicts}
        if signals and signals.get('discarded_ungrounded'):
            receipt['discarded_ungrounded_signals']=signals['discarded_ungrounded']
        if snapshot.get('task')=='rewrite_selection':receipt['new_name_conflicts']=name_consistency.introduced(store,u,snapshot['current_translation'],text)
        store.db.execute('UPDATE requests SET receipt=? WHERE id=?',(dumps(receipt),request_id))
        store.db.execute('UPDATE jobs SET done=done+1 WHERE id=?',(j['id'],));store.event('candidate.saved',receipt);return receipt
def _mcp_call(body:dict,request:Request):
    scope=request.state.scope;args=body.get('arguments',{});rid=args.get('request_id')
    if rid!=scope['request']:raise ValueError('SCOPE_DENIED')
    with store.lock:
        row=store.db.execute('SELECT * FROM requests WHERE id=?',(rid,)).fetchone()
        job=store.db.execute('SELECT * FROM jobs WHERE id=?',(row['job'],)).fetchone()
        if job['epoch']!=row['epoch'] or job['state'] not in ('running','paused'):raise Conflict('STALE_EPOCH')
        snapshot=json.loads(row['snapshot'])
        chapter_routes.guard_packet(store,job['book'],snapshot,row['unit'])
        if snapshot.get('_series_references') or snapshot.get('_reference_pins'):
            reference_delivery.guard_candidate(store,rid,row['unit'],snapshot.get('_series_references'))
    name=body['name']
    if snapshot.get('task')==chapter_review.TASK:
        with store.lock,store.db:
            current=store.db.execute('SELECT epoch,state FROM jobs WHERE id=?',(row['job'],)).fetchone()
            if current['epoch']!=row['epoch'] or current['state'] not in ('running','paused'):raise Conflict('STALE_EPOCH')
            chapter_review.verify(store,snapshot)
            if name=='epub_review_memory':
                import memory_pages
                return memory_pages.read(store,rid,snapshot,args.get('query'),args.get('offset',0),record=False)
            if review_transport.enabled(snapshot):
                bundle=review_transport.bind(store,rid,snapshot)
                if name=='epub_get_assignment':return {'task':chapter_review.TASK,'output_contract':review_contracts.contract(snapshot,snapshot.get('output_contract',chapter_review.CONTRACT)),'context_contract':snapshot['context_contract'],'input_presentation':snapshot['input_presentation'],'output_contract_version':snapshot['output_contract_version'],'render_hash':bundle['render_hash'],'draft_pages':len(bundle['pages']),'read_instruction':'用 epub_get_review_text(request_id, page) 依序讀完 page=0 到 draft_pages-1。render_hash 只供核對版本。僅當工具回傳 paged_result=true、payload_id 和 total_pages 才用 epub_get_tool_page。依區塊 path 和範圍閱讀續文，不必串接成單一 JSON。最後提交本次 output_contract 指定的 JSON。'}
                if name=='epub_get_context':return {'context_in_required_pages':True,'render_hash':bundle['render_hash'],'instruction':'核准詞庫與記憶包含在必讀資料頁，請用 epub_get_review_text 讀完全部 draft_pages。'}
                if name in ('epub_review_source','epub_review_search'):
                    result=chapter_review.lookup(store,rid,snapshot,args.get('unit_id'),args.get('offset',0)) if name=='epub_review_source' else chapter_review.search(store,rid,snapshot,args.get('query'),args.get('offset',0))
                    return review_transport.lookup_response(store,rid,snapshot,result)
                if name=='epub_term_occurrences':
                    result=term_analysis.occurrences(snapshot,args.get('candidate_id'),args.get('offset',0));chapter_review.charge_lookup(store,rid,snapshot,result['charged_chars'])
                    return review_transport.lookup_response(store,rid,snapshot,result)
            if name=='epub_term_occurrences':
                result=term_analysis.occurrences(snapshot,args.get('candidate_id'),args.get('offset',0))
                chapter_review.charge_lookup(store,rid,snapshot,result['charged_chars'])
                store.db.execute('INSERT OR REPLACE INTO review_access VALUES(?,?,?,?)',(rid,'search','occurrences:'+dumps([args.get('candidate_id'),args.get('offset',0)]),dumps({'hits':result['occurrences']})))
                return result
            if name=='epub_get_assignment':
                import mcp_wire
                guide='使用 epub_get_review_text 讀完全部 draft_pages，依 offset 串接 JSON；原文回查限定此工作。'
                if mcp_wire.has_repeat_notice(snapshot):
                    guide=('這是分窗整合。用 epub_get_review_text 依序讀完 0 到 draft_pages-1，各頁一次，依 offset 串接 JSON。'
                           '請預留原文回查空間，不要從頭再讀整套。若收到 confirmed_page 讀取紀錄，請略過已讀頁。'
                           '確有缺字時再取一次該頁可補讀。原文回查用 epub_review_source，限定本次工作。')
                return {'task':chapter_review.TASK,'output_contract':snapshot.get('output_contract',chapter_review.CONTRACT),'draft_pages':len(chapter_review.pages(snapshot)),'read_instruction':guide}
            if name=='epub_get_review_text':
                import mcp_wire
                page=chapter_review.page(store,rid,snapshot,args.get('page'))
                if body.get('wire') and mcp_wire.has_repeat_notice(snapshot):
                    return mcp_wire.confirmed_page_or_content(store,rid,args,page)
                return page
            if name=='epub_review_source':return chapter_review.lookup(store,rid,snapshot,args.get('unit_id'),args.get('offset',0))
            if name=='epub_review_search':return chapter_review.search(store,rid,snapshot,args.get('query'),args.get('offset',0))
    if name=='epub_get_assignment':
        result={k:v for k,v in snapshot.items() if not k.startswith('_') and k not in ('terms','book_guidance','previous_source','chapter_context','previous_chapter_summary','prior_examples')}
        if snapshot.get('prior_examples'):
            result['read_instruction']='請讀取 epub_get_context 的核准對應與前卷引句。引句僅供對照，不屬於本次正文。'
        if snapshot.get('task')=='understand_chapters':
            result.pop('source_chapters');result.pop('source_hashes')
            result['chapters']=[{'chapter':c['chapter'],'title':c['title']} for c in snapshot['source_chapters']]
            result['source_pages']=len(understanding.pages(snapshot));result['read_instruction']='使用 epub_get_analysis_text 讀完 page=0 到 source_pages-1 的所有全文頁。這些頁面屬於同一工作，不是獨立摘要；完整閱讀後一次提交涵蓋所有章節的結果。'
        return result
    if name=='epub_get_context':
        context={k:snapshot.get(k) for k in ('terms','book_guidance','previous_source','chapter_context','previous_chapter_summary')}
        if snapshot.get('prior_examples'):context['prior_examples']=snapshot['prior_examples']
        return context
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
    if name=='epub_get_job_status':return {'state':job['state'],'saved':bool(row['receipt']),**input_integrity.state(store,rid)}
    if name=='epub_lookup_terms':return {'terms':[t for t in snapshot['terms'] if args['query'] in dumps(t)]}
    if name in ('epub_propose_catalog_changes','epub_report_issues'):
        with store.lock,store.db:store.event(name,{'request':rid,'proposal':args.get('text','')[:4000]})
        return {'saved_for_review':True,'automatically_approved':False}
    raise ValueError('未知工具')
@app.post('/mcp/call')
def mcp_call(body:dict,request:Request):
    import tool_payloads
    name=body.get('name');args=body.get('arguments',{});rid=args.get('request_id')
    import mcp_wire
    meta=body.get('wire') if mcp_wire.read(name) else None
    if name=='_bridge_confirm':
        if not rid or rid!=request.state.scope['request']:raise ValueError('SCOPE_DENIED')
        with store.lock,store.db:return mcp_wire.confirm(store,rid,args)
    key='submit' if name=='epub_submit_candidates' else input_integrity.operation(name,args)
    attempt=request.state.scope.get('codex_attempt')
    if attempt and name in ('epub_submit_candidates','epub_propose_catalog_changes'):
        if not rid or rid!=request.state.scope['request']:raise ValueError('SCOPE_DENIED')
        import dispatch_state
        with store.lock:
            if name=='epub_submit_candidates' or store.db.execute(
                    "SELECT 1 FROM requests WHERE id=? AND json_extract(snapshot,'$.task')='extract_catalog'",(rid,)).fetchone():
                dispatch_state.journal_codex(store,rid,attempt,args.get('text'))
    try:
        with store.lock,store.db:
            _mcp_call({'name':'epub_get_job_status','arguments':{'request_id':rid}},request)
            mcp_wire.validate(meta)
            cap=mcp_wire.DEFAULT
            if name==mcp_wire.PAGE and meta:
                snap=json.loads(store.db.execute('SELECT snapshot FROM requests WHERE id=?',(rid,)).fetchone()[0])
                import page_capacity
                page_capacity.verify(snap)
                cap=mcp_wire.limit_for(snap)
            if name=='epub_get_tool_page':
                result=tool_payloads.page(store,rid,args.get('payload_id'),args.get('page'))
            else:
                raw=_mcp_call(body,request)
                result=tool_payloads.package(store,rid,raw,cap)
            import context_plan
            context_plan.charge_read(store,rid,name,args,result,meta=meta,cap=cap)
            if name=='epub_review_memory':
                import memory_pages
                if meta:
                    memory_pages.pending(store,rid,meta['nonce'],raw)
                else:
                    source=store.db.execute('SELECT snapshot FROM requests WHERE id=?',(rid,)).fetchone()
                    memory_pages.confirm(store,rid,json.loads(source[0]),raw)
            input_integrity.resolve(store,rid,key)
            return {'_wire':mcp_wire.VERSION,'cap':cap,'result':result} if meta else result
    except input_integrity.InputBlocked as error:
        import context_plan
        with store.lock,store.db:
            input_integrity.record(store,rid,key,error)
            context_plan.blocked_read(store,rid,name)
        raise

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
    # Native standalone jobs pause at a durable unit boundary. A fragment or
    # TW batch in flight must finish saving before a native client can exit.
    inner_pause=threading.Event() if control.get('desktop') else pause
    with store.lock:
        if not pause.is_set():status(jid,'running')
    try:
        config=llama_draft.migrate_profile(config)
        model_routes.validate_job(config)
        tw=tw_conversion.Chapter(store,ROOT,config,cancel,inner_pause,lambda msg:status(jid,message=msg),submit) if tw_conversion.enabled(config) else None
        for id in ids:
            if tw:
                with store.lock:
                    chapter=store.unit(id)['chapter']
                tw.boundary(chapter)
            if cancel.is_set():break
            if pause.is_set():
                if tw and control.get('desktop'):tw.flush()
                control['at_boundary']=True
                try:
                    while pause.is_set() and not cancel.wait(.2):pass
                finally:
                    control['at_boundary']=False
            if cancel.is_set():break
            with store.lock:
                u=store.unit(id)
                if config.get('task','translate')=='translate' and id in config.get('_blocks',{}):
                    import paragraph_drafts
                    snap=paragraph_drafts.snapshot(store,u,config['_blocks'][id],config,terms_snapshot)
                else:
                    snap=config['_analysis_snapshot'] if config.get('task') in ('understand_chapters',chapter_review.TASK) else assignment(jid,epoch,u,config,terms_snapshot)
                rid=uid()
                import hierarchy_context
                hierarchy_context.verify(store,snap,config)
                if config['backend']!='convert':
                    chapter_routes.guard_packet(store,u['book'],snap,id)
                    if snap.get('_reference_pins'):
                        import reference_examples
                        reference_examples.guard_destination(store,u['book'],snap,config)
            if config.get('task')==chapter_review.TASK:
                snap=review_transport.prepare(snap,config)
            from review_context import digest
            fragment_scope=digest([config.get('_pipeline_id') or jid,id,u['source_sha256'],u['version']])
            if snap.get('_reference_pins'):
                fragment_scope=digest([fragment_scope,snap['_reference_pins']])
            if config.get('task')=='translate' and (snap.get('_volume_grant') or snap.get('previous_chapter_summary') or (snap.get('human_checked_context') or {}).get('items')):
                fragment_scope=digest([fragment_scope,snap.get('_volume_grant'),snap.get('previous_chapter_summary'),snap.get('human_checked_context')])
            if snap.get('_paragraph_scope'):
                fragment_scope=digest([fragment_scope,snap['_paragraph_scope']])
            if config.get('output_mode')=='sakura':
                fragment_scope=digest([fragment_scope,snap.get('book_guidance'),snap.get('terms'),
                    snap.get('_occurrence_choices'),snap.get('_series_references')])
            if snap.get('_series_references'):
                fragment_scope=digest([fragment_scope,snap['_series_references']])
            with store.atomic_write():
                if config.get('task')==chapter_review.TASK:chapter_review.verify(store,snap)
                if tw or config['backend']!='convert':
                    import dispatch_state
                    dispatch_state.require_scope_ready(store,u['book'],snap,id)
                if config['backend']!='convert':
                    import context_plan
                    snap=dict(snap,_context_plan=context_plan.build(snap,config,request_id=rid,book_id=u['book']))
                    context_plan.save(store,rid,snap['_context_plan'])
                store.db.execute('INSERT INTO requests VALUES(?,?,?,?,?,NULL)',(rid,jid,epoch,id,dumps(snap)))
                reference_delivery.record(store,rid,u['book'],id,snap)
                if tw or config['backend']!='convert':
                    dispatch_state.pin(store,rid,snap,fragment_scope,bool(config.get('api_key')))
                if review_transport.enabled(snap):review_transport.bind(store,rid,snap)
            usage_id=uid()
            def record_usage(raw):
                with store.lock,store.db:store.db.execute('INSERT OR REPLACE INTO model_usage VALUES(?,?,?,?,?,?)',(usage_id,jid,rid,config.get('task','translate'),dumps(model_usage.normalize(raw)),time.time()))
            if config['backend'] in ('codex','external','antigravity'):
                record_usage(None)
            def dispatch_event(phase,attempt=None):
                import dispatch_state
                with store.atomic_write():
                    if phase=='started':
                        dispatch_state.live(store,rid)
                    elif not store.db.execute('SELECT receipt FROM requests WHERE id=?',(rid,)).fetchone()[0]:
                        # Completion of a chat is not evidence of a saved tool call.
                        return
                    return dispatch_state.event(store,rid,phase,attempt)
            attempt=None
            def remote_returned():
                # Unknown controllers may return without binding a remote ID.
                # A returned conversation still needs a durable MCP receipt.
                nonlocal attempt
                if attempt is None:attempt=dispatch_event('started')
                dispatch_event('returned',attempt)
            def remote_started(provider,thread,turn,identity=None):
                import dispatch_state
                nonlocal attempt
                with store.atomic_write():
                    if attempt is None:
                        dispatch_state.live(store,rid)
                        if dispatch_state._open_attempts(store,rid):
                            raise Conflict('原派送尚未確認，停止重複送出')
                        attempt=dispatch_state.event(store,rid,'started')
                    dispatch_state.bind_remote(store,rid,attempt,provider,thread,turn,identity=identity)
                if identity is not None:scopes[scope_token]['codex_attempt']=attempt
            if tw:
                def produce():
                    if config['backend']=='convert':
                        return snap['source_text']
                    import http_work
                    with model_reports.observe(config,store=store,rid=rid) as metrics, local_services.pool.hold(
                            ROOT,config,cancel,metrics,tw.notify):
                        return http_work.execute(store,rid,u,snap,config,fragment_scope,translate_api,submit,cancel=cancel,pause=inner_pause)
                tw.stage(rid,u,snap,produce)
                continue
            if local_services.target(config):status(jid,message='等待本機模型資源')
            with model_reports.observe(config,store=store,rid=rid) as metrics, \
                    local_services.pool.hold(ROOT,config,cancel,metrics,lambda msg:status(jid,message=msg)):
                if config['backend']=='convert':
                    text=snap['source_text'] if config.get('language')=='zh-Hant' else convert(
                        snap['source_text'],config.get('conversion_policy','taiwan_phrases'),
                        terms_snapshot+[m['term'] for m in snap.get('_series_references',[])])
                    submit(rid,text)
                elif config['backend']=='antigravity':
                    from antigravity import Antigravity
                    scope_token=secrets.token_urlsafe(32);scopes[scope_token]={'request':rid}
                    try:
                        record_usage(None)
                        with Antigravity(ROOT) as client:
                            client.remote_callback=remote_started
                            client.translate(config['model'],rid,BASE,scope_token,cancel,lambda s:status(jid,message=s),config.get('reasoning_effort','auto'),task=snap.get('task','translate'))
                            remote_returned()
                        with store.lock:receipt=store.db.execute('SELECT receipt FROM requests WHERE id=?',(rid,)).fetchone()[0]
                        if not receipt and not cancel.is_set():raise ProviderError('Antigravity 未透過 MCP 保存結果；本次尚未成功完成')
                    finally:scopes.pop(scope_token,None)
                elif config['backend']=='external':
                    from external_mcp import wait_for_result
                    scope_token=secrets.token_urlsafe(32);scopes[scope_token]={'request':rid}
                    def saved():
                        with store.lock:return bool(store.db.execute('SELECT receipt FROM requests WHERE id=?',(rid,)).fetchone()[0])
                    try:
                        status(jid,message='等待 Antigravity／外部 MCP 領取並提交任務')
                        record_usage(None)
                        attempt=dispatch_event('started')
                        wait_for_result(runtime_dir(ROOT)/'external-mcp',BASE,scope_token,rid,config.get('task','translate'),config.get('_pipeline_stage',''),cancel,saved)
                        dispatch_event('returned',attempt)
                        if not cancel.is_set() and not saved():
                            raise ProviderError('外部 MCP 尚未提交可保存的結果，請查看派送紀錄')
                    finally:scopes.pop(scope_token,None)
                elif config['backend']=='codex':
                    scope_token=secrets.token_urlsafe(32);scopes[scope_token]={'request':rid}
                    try:
                        with Codex(ROOT,{'EPUB_CORE_URL':BASE,'EPUB_SCOPE_TOKEN':scope_token}) as c:
                            c.reasoning_effort=config.get('reasoning_effort','medium')
                            active_clients.add(c)
                            try:
                                c.remote_callback=lambda provider,thread,turn: remote_started(
                                    provider,thread,turn,(c.origin,c.principal))
                                try:
                                    c.translate(config['model'],rid,cancel,lambda s:status(jid,message=s),timeout=1200 if config.get('task') in ('understand_chapters',chapter_review.TASK) else 300)
                                except (ProviderError,OSError):
                                    if not cancel.is_set() and dispatch_state.settle_received(store,jid,rid):return
                                    raise
                                remote_returned()
                            finally:
                                active_clients.discard(c);record_usage(getattr(c,'usage',None))
                                if attempt and getattr(c,'turn_id',None):archive_saved_chats(attempt,c)
                        with store.lock:
                            receipt=store.db.execute('SELECT receipt FROM requests WHERE id=?',(rid,)).fetchone()[0]
                        if not receipt:raise ProviderError('Codex 未提交候選：'+c.last_output[:400])
                    finally:scopes.pop(scope_token,None)
                else:
                    import http_work
                    http_work.execute(store,rid,u,snap,config,fragment_scope,translate_api,submit,cancel=cancel,pause=inner_pause)
        if tw and not cancel.is_set():
            tw.flush()
        if control.get('suspended'):return  # Keep the checkpoint for Store's restart recovery.
        if cancel.is_set():status(jid,'cancelled','已取消；已保存譯稿保留')
        else:status(jid,'completed','長篇理解完成，請核對大綱與重要詞語' if config.get('task')=='understand_chapters' else '辨識完成，請開啟辨識結果核對並加入對應表' if config.get('task')=='extract_catalog' else '候選已保存；既有人工選稿不會被覆蓋')
    except Exception as e:
        with store.lock,store.db:
            if isinstance(e,input_integrity.InputBlocked) and locals().get('rid'):
                input_integrity.record(store,rid,'submit',e)
            delivery=input_integrity.job_state(store,jid)
            import dispatch_state
            if locals().get('rid') and isinstance(e,input_integrity.InputBlocked) and e.code=='OUTPUT_TRUNCATED':
                dispatch_state.truncated(store,rid)
            if config.get('task')=='rewrite_selection' and locals().get('rid'):
                dispatch_state.retire_superseded(store,rid)
            dispatch=dispatch_state.job_state(store,jid)
        message=('輸入資料不足，尚未完成語意檢查：' if delivery['input_state']!='ready' else '')+str(e)
        if dispatch['dispatch_state']=='delivery_unknown':message='派送結果未知，已停止自動重送；須先查回原工作回執。'+message
        elif dispatch['dispatch_state']=='validation_pending':message='已暫存模型回覆，請從「派送紀錄」先在本機驗證。'+message
        status(jid,'cancelled' if cancel.is_set() else 'failed',message[:600])
    finally:
        if config.get('task')=='repair_review':
            with store.lock,store.db:
                for spec in config['_repair_specs'].values():
                    for issue in spec['issues']:store.db.execute("UPDATE review_findings SET state='accepted' WHERE id=? AND state='repairing'",(issue['id'],))
        control['finished']=True
@app.post('/books/{bid}/translation-preview')
def translation_preview(bid:str,body:dict):
    with store.lock:
        scope=body.get('scope','chapter');args=[bid];clause='book=? AND id NOT IN (SELECT member FROM unit_groups)'
        if scope=='chapter':clause+=' AND chapter=?';args.append(body.get('chapter',0))
        elif scope=='selected':clause+=' AND id=?';args.append(body.get('unit'))
        elif scope!='book':raise ValueError('翻譯範圍無效')
        ids=[r['id'] for r in store.rows('SELECT id FROM units WHERE '+clause+' ORDER BY ordinal',args)]
        value=translation_plan.plan(store,ids,{'draft_policy':body.get('draft_policy','reuse')})
        return {k:len(v) for k,v in value.items()}

@app.post('/books/{bid}/analysis-preview')
def analysis_preview(bid:str,body:dict):
    import analysis_planning
    with store.lock,store.db:
        chapter_routes.require_model(store,bid,body.get('chapters') or [])
        return analysis_planning.read_only_preview(store,bid,body.get('chapters'),body['config'],lookup_limit=body.get('lookup_limit',60000))

@app.post('/jobs')
def start_job(body:dict):
    if (body.get('config',{}).get('task','translate')=='translate'
            and body.get('scope','chapter') not in ('chapter','book','selected','hierarchy')):
        raise ValueError('翻譯範圍無效，請重新選取')
    if (body.get('config',{}).get('task','translate')=='translate' and body.get('scope')!='hierarchy'
            and ('preview_revision' in body or 'selection' in body)):
        raise ValueError('選取與翻譯範圍不符，請重新預覽')
    if body.get('scope')=='hierarchy' and body.get('config',{}).get('task','translate')!='translate':
        raise ValueError('章段選取只支援翻譯工作，請重新預覽對應的工作類型')
    if any(k in body.get('config',{}) for k in ('_pipeline_id','_pipeline_stage','_blocks','_only_units','_selected_only')):
        raise ValueError('分層選取範圍須由工作預覽建立')
    if body.get('config',{}).get('task') in ('repair_review','repair_terms'):raise ValueError('修正工作須從已確認問題或預覽建立')
    if body.get('config',{}).get('task') in ('understand_chapters',chapter_review.TASK):return start_understanding_job(body)
    bid=body['book'];config=body['config'];backend=config.get('backend')
    model_routes.validate_job(config)
    if backend not in ('convert',*model_routes.MODEL_BACKENDS):raise ValueError('不支援後端')
    if config.get('local_only') and backend in ('codex','external','antigravity'):raise ValueError('Codex 與外部 MCP 不屬於純本機模式')
    with store.lock,store.db:
        b=store.db.execute('SELECT * FROM books WHERE id=?',(bid,)).fetchone()
        if not b:raise ValueError('書籍不存在')
        language=b['language']
        if body.get('scope')=='hierarchy':
            from desktop_workflow import translation_plan_for_start
            config,ids,routes=translation_plan_for_start(store,bid,body)
            backend=config['backend']
        else:
            routes={}
            if chapter_routes.automatic(config,body) and config.get('task','translate')=='translate':
                scope=body.get('scope','chapter')
                if scope=='selected':
                    target=store.unit(body.get('unit'))
                    if target['book']!=bid:raise ValueError('段落不屬於這本書')
                    chosen=[target['chapter']]
                elif scope=='chapter':chosen=[body.get('chapter',0)]
                elif scope=='book':chosen=[r[0] for r in store.db.execute('SELECT DISTINCT chapter FROM units WHERE book=?',(bid,))]
                else:raise ValueError('翻譯範圍無效')
                routes=chapter_routes.resolve(store,bid,chosen,body.get('language_overrides',{}))
                if len(set(routes.values()))!=1:
                    raise ValueError('選取範圍有多種語言。請分章初譯，或使用自動流程逐章處理。')
                language=next(iter(routes.values()))
                config=chapter_routes.translation(config,language)
                backend=config['backend']
            if backend=='convert' and language not in chapter_routes.LOCAL:raise ValueError('日文需要翻譯模型，不能使用簡繁轉換')
            if backend!='convert' and not config.get('model'):raise ValueError('請先選擇模型')
            book_pipeline.block_manual(store,bid)
            if store.db.execute("SELECT 1 FROM jobs WHERE book=? AND state IN ('running','queued','paused')",(bid,)).fetchone():raise Conflict('這本書已有進行中的工作')
            config=dict(config,language=language);scope=body.get('scope','chapter');args=[bid];clause='book=? AND id NOT IN (SELECT member FROM unit_groups)'
            if config.get('task')=='extract_catalog':
                if backend=='convert':raise ValueError('自動辨識需要模型，請先選擇 Codex 或相容 API')
                if scope not in ('selected','chapter','book'):raise ValueError('辨識範圍無效')
            if config.get('task')=='rewrite_selection':
                if backend=='convert' or config.get('output_mode') in ('plain','galtransl','sakura'):
                    raise ValueError('選段重寫需要支援 JSON 的修正模型')
                if scope!='selected' or body.get('only_missing',True):raise ValueError('選段重寫限目前已選稿段落')
                u=store.unit(body.get('unit'))
                import finalization
                finalization.guard_model_edit(store,u)
                if u['book']!=bid:raise ValueError('段落不屬於這本書')
                current=store.db.execute('SELECT text FROM revisions WHERE id=?',(u['selected'],)).fetchone()
                config['selection']=selection_edit.prepare(u,current,body.get('selection',{}))
            if scope=='selected':clause+=' AND id=?';args.append(body.get('unit'))
            elif scope=='chapter':clause+=' AND chapter=?';args.append(body.get('chapter',0))
            if config.get('task','translate')=='translate':
                config['draft_policy']=config.get('draft_policy','reuse' if body.get('only_missing',True) else 'retranslate')
                translation_plan.policy(config)
            elif config.get('task')!='extract_catalog' and body.get('only_missing',True):clause+=' AND selected IS NULL'
            ids=[r['id'] for r in store.rows('SELECT id FROM units WHERE '+clause+' ORDER BY ordinal',args)]
            if config.get('task','translate')=='translate':ids=translation_plan.plan(store,ids,config)['translate']
            if not ids:raise ValueError('此範圍沒有待翻譯段落；可選「全部重新翻譯」。人工鎖定稿與未保存編輯會保留')
            if config.get('task')=='extract_catalog' and (len(ids)>20 or sum(len(store.unit(i)['source_text']) for i in ids)>24000):raise ValueError('辨識每次上限 20 段／24,000 字，請縮小範圍')
            config.update(_scope=scope,_chapter=body.get('chapter',0),_unit=body.get('unit'))
            config['chapter_contexts']=None
        if backend!='convert':
            if routes:
                chapter_routes.record_choice(store,bid,routes,body.get('language_overrides',{}))
            else:
                chapters={r[0] for r in store.db.execute('SELECT DISTINCT chapter FROM units WHERE book=? AND id IN (SELECT value FROM json_each(?))',(bid,dumps(ids)))}
                chapter_routes.require_model(store,bid,chapters)
        chapter_routes.remember(store,bid,routes)
        jid=uid();persist={k:v for k,v in config.items() if k not in ('api_key','chapter_contexts')}
        if body.get('scope')=='hierarchy':
            # Only keep the validated input and the exact routes. A new process must
            # preview again and may never resurrect a user's forced retranslation.
            persist['_desktop_selection']=body['selection']
            persist['_desktop_languages']=routes
            persist['_desktop_profile']=book_pipeline.safe_config(body['config'])
        store.db.execute('INSERT INTO jobs(id,book,config,state,total,created) VALUES(?,?,?,?,?,?)',(jid,bid,dumps(persist),'queued',len(ids),time.time()))
        controls[jid]={'cancel':threading.Event(),'pause':threading.Event(),'finished':False,
                       'desktop':body.get('scope')=='hierarchy'}
    threading.Thread(target=worker,args=(jid,ids,config,store.terms(bid)),daemon=True).start();return {'id':jid}

def start_understanding_job(body):
    bid=body['book'];config=dict(body['config']);backend=config.get('backend')
    model_routes.validate_job(config)
    if backend not in model_routes.MODEL_BACKENDS or not config.get('model'):raise ValueError('請先設定長篇理解模型')
    if config.get('local_only') and backend in ('codex','external','antigravity'):raise ValueError('Codex 與外部 MCP 不屬於純本機模式')
    with store.lock:
        chapter_routes.require_model(store,bid,body.get('chapters') or [])
    if config.get('task')==chapter_review.TASK and body.get('review_mode')=='combined':
        return manual_analysis.start(store,bid,body,worker,controls)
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
                snapshot.update(data_contract_version='review_data.v3',output_contract_version='review_output.v1',input_presentation=presentation,transport_version='review_text.1',_book=bid,_glossary=terms)
                if config.get('term_analysis',False):
                    snapshot['term_candidates'],snapshot['_candidate_occurrences']=term_analysis.candidates(snapshot)
                    snapshot.update(data_contract_version='review_data.v3',output_contract_version='review_output.v2')
                import page_capacity
                snapshot['_render']=page_capacity.render(snapshot,presentation,config)
                rendered_chars=sum(len(p['text']) for p in snapshot['_render']['pages'])+len(review_contracts.contract(snapshot,chapter_review.CONTRACT))+len(snapshot['context_contract'])
                if rendered_chars>config.get('max_source_chars',80000):raise ValueError('呈現後核對資料與規則超過字元上限，請縮小章節或提高上限；沒有截斷正文')
            selected_chapters=[c for c in snapshot['draft_chapters'] if c['units']]
            if not selected_chapters:raise Conflict('所選內容已人工定案，不需重新呼叫模型')
            source_chars=sum(len(u['translation'])+len(u.get('source_text','')) for c in selected_chapters for u in c['units'])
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
        if manual_analysis.owns(store,id):return manual_analysis.action(store,id,body,worker,controls)
    with store.lock:
        row=store.db.execute('SELECT config FROM jobs WHERE id=?',(id,)).fetchone()
        pipeline_id=json.loads(row['config']).get('_pipeline_id') if row else None
    if pipeline_id and body.get('action')=='pause':
        book_pipeline.action(store,pipeline_id,'pause');return {'ok':True}
    if pipeline_id and body.get('action')=='resume':raise ValueError('請從四階段流程使用「從保存進度續跑」')
    c=controls.get(id)
    if not c or c['finished']:raise ValueError('工作已結束；可用僅未完成建立續翻工作')
    with store.lock,store.db:
        if not store.db.execute("SELECT 1 FROM jobs WHERE id=? AND state IN ('queued','running','paused')",(id,)).fetchone():
            raise Conflict('工作已結束，請更新進度')
        if body['action']=='cancel':c['cancel'].set();store.db.execute("UPDATE jobs SET epoch=epoch+1,state='cancelled' WHERE id=?",(id,))
        elif body['action']=='pause':c['pause'].set();store.db.execute("UPDATE jobs SET state='paused' WHERE id=?",(id,))
        elif body['action']=='resume':c['pause'].clear();store.db.execute("UPDATE jobs SET state='running' WHERE id=?",(id,))
        else:raise ValueError('未知動作')
    return {'ok':True}

def resolution_execute(run,row,profiles,attempt,step,snapshot):
    with store.lock,store.db:
        chapter_review.verify(store,snapshot)
        old=store.db.execute('SELECT * FROM machine_resolution_steps WHERE attempt=? AND step=?',(attempt,step)).fetchone()
        if old:
            if old['result']:return json.loads(old['result'])
            import dispatch_state
            dispatch_state.require_job_ready(store,old['job'])
            raise ValueError('先前請求未留下可確認結果；不自動重複呼叫，可另選重試未解決疑點')
        phase=snapshot['resolution_phase'];policy=book_pipeline.workflow_policy.normalize(profiles.get('workflow'))
        if not book_pipeline.workflow_policy.requirements(policy):raise ValueError('審核與複查均停用，不派送自動語意判斷')
        check_stage=snapshot.get('_verification_stage') or ('audit' if policy['audit'] else 'recheck')
        if not policy[check_stage]:raise ValueError('指定驗證階段已停用，不派送模型')
        role='understanding' if phase=='repair' or check_stage=='recheck' else 'audit'
        config=dict(book_pipeline.profile_for_stage(profiles,'understand' if phase=='repair' else check_stage))
        if config.get('output_mode') in ('plain','galtransl','sakura'):raise ValueError('自動處理需要支援 JSON 的理解與審核模型')
        config.update(task=chapter_review.TASK,language=snapshot['source_language'],_pipeline_id=run['id'],_pipeline_chapter=row['chapter'],_pipeline_stage='resolve_'+phase,_scope='chapter',_chapter=row['chapter'])
        if phase=='graph':
            import resolution_graph
            if resolution_graph.active(snapshot):resolution_graph.verify(store,snapshot,config)
        elif (snapshot['resolution_context'].get('target_version') or 'lookup_ids' in snapshot.get('window_scope',{})):
            import hierarchy_context
            hierarchy_context.attach(store,run['book'],snapshot,check_stage,config)
        if len(dumps(chapter_review.public(snapshot)))>config.get('max_source_chars',80000):raise ValueError('自動處理資料超過模型字元上限')
        jid=uid();saved={k:v for k,v in config.items() if k!='api_key'}
        store.db.execute('INSERT INTO jobs(id,book,config,state,total,created) VALUES(?,?,?,?,?,?)',(jid,run['book'],dumps(saved),'queued',1,time.time()))
        store.db.execute('INSERT INTO machine_resolution_steps VALUES(?,?,?,NULL)',(attempt,step,jid))
        store.db.execute("UPDATE pipeline_chapters SET job=?,state='running' WHERE run=? AND chapter=?",(jid,run['id'],row['chapter']))
        config['_analysis_snapshot']=snapshot
        controls[jid]={'cancel':threading.Event(),'pause':threading.Event(),'finished':False}
    anchor=next(iter(chapter_review.units(snapshot) or snapshot['_window_basis']))
    started=time.time();worker(jid,[anchor],config,store.terms(run['book']))
    with store.lock,store.db:
        store.db.execute('INSERT OR REPLACE INTO pipeline_stage_times VALUES(?,?,?,?)',(jid,started,time.time(),time.time()-started))
        result=store.db.execute('SELECT result FROM machine_resolution_steps WHERE attempt=? AND step=?',(attempt,step)).fetchone()
        if result and result['result']:return json.loads(result['result'])
        import dispatch_state
        dispatch_state.require_job_ready(store,jid)
        job=store.db.execute('SELECT error FROM jobs WHERE id=?',(jid,)).fetchone()
        raise ValueError(job['error'] or '自動處理未保存結果')


def pipeline_check_windows(run,row,profiles):
    import stage_windows
    stage=row['stage'];bid=run['book'];chapter=row['chapter']
    with store.lock,store.db:
        if row['job']:
            old=store.db.execute('SELECT * FROM jobs WHERE id=?',(row['job'],)).fetchone()
            old_config=json.loads(old['config']) if old else {}
            if old and old['state']=='completed' and old_config.get('_pipeline_stage')==stage and not old_config.get('_stage_window'):
                saved=store.db.execute('SELECT c.data FROM pipeline_checks c JOIN requests r ON r.id=c.request WHERE r.job=? ORDER BY r.rowid DESC LIMIT 1',(row['job'],)).fetchone()
                if saved:return json.loads(saved[0])
        if store.db.execute("SELECT 1 FROM jobs WHERE book=? AND state IN ('running','queued','paused')",(bid,)).fetchone():raise Conflict('另有工作進行中')
        config=dict(book_pipeline.profile_for_stage(profiles,stage))
        config.update(language=profiles.get('chapter_languages',{}).get(str(chapter)) or store.db.execute('SELECT language FROM books WHERE id=?',(bid,)).fetchone()[0],task=chapter_review.TASK,
                      _pipeline_id=run['id'],_pipeline_chapter=chapter,_pipeline_stage=stage,_scope='chapter',_chapter=chapter)
        audit=json.loads(row['audit']) if row['audit'] and book_pipeline.workflow_policy.normalize(profiles.get('workflow'))['audit'] else None
        snapshot=book_pipeline.check_snapshot(store,row['review'],stage,audit,for_windows=True)
        import receipt_scope
        original=receipt_scope.verify_packet(store,row['review'],bid)
        receipt_scope.verify_origins(store,bid,original,config)
        import reference_examples
        reference_examples.guard_destination(store,bid,original,config)
        import hierarchy_context
        hierarchy_context.attach(store,bid,snapshot,stage,config)
        snapshot['source_language']=config['language']
        import check_coverage
        policy=book_pipeline.workflow_policy.normalize(json.loads(run['config']).get('workflow'))
        selection=None
        if stage=='recheck' and policy['audit']:
            import check_targets
            if check_coverage.active(policy) or (audit and check_targets.modern(snapshot)):
                selection=dict(run=run,policy=policy,audit=audit,compare_only=not check_coverage.active(policy))
        pid=stage_windows.create(store,run['id'],chapter,stage,row['review'],snapshot,config,selection=selection)
    def replan_truncated(job,ordinal):
        import dispatch_state
        dispatch_state.require_job_ready(store,job)
        state=input_integrity.job_state(store,job)
        if any(i['code']=='OUTPUT_TRUNCATED' for i in state.get('input_issues',[])):
            return stage_windows.split_failed(store,pid,ordinal)
        return False
    def stopped():return book_pipeline.RUNTIME.get(run['id'],{}).get('stop',threading.Event()).is_set()
    while True:
        if stopped():return False
        with store.lock,store.db:
            stage_windows.verify(store,pid)
            current=store.db.execute("SELECT * FROM stage_tasks WHERE plan=? AND state NOT IN ('completed','superseded') ORDER BY ordinal LIMIT 1",(pid,)).fetchone()
            if current is None:
                if stage_windows.expand(store,pid,config):
                    continue
                break
            task={'ordinal':current['ordinal']}
            # A committed receipt wins even if cancellation or process shutdown
            # prevented the job's final state update. Do not call the model again.
            if current['job']:
                saved=store.db.execute('SELECT c.data FROM pipeline_checks c JOIN requests r ON r.id=c.request WHERE r.job=? AND r.receipt IS NOT NULL ORDER BY r.rowid DESC LIMIT 1',(current['job'],)).fetchone()
                if saved:
                    stage_windows.complete(store,pid,task['ordinal'],json.loads(saved[0]));continue
                import dispatch_state
                dispatch_state.require_job_ready(store,current['job'])
                if replan_truncated(current['job'],task['ordinal']):continue
            packet=json.loads(current['snapshot']);chapter_review.verify(store,packet)
            if not stage_windows.fits(packet,config):raise input_integrity.InputBlocked('已保存窗口超過目前派送預算，未重送模型')
            cfg=dict(config,_analysis_snapshot=packet,_stage_window={'plan':pid,'ordinal':task['ordinal']})
            ids=list(chapter_review.units(packet)) or list(packet.get('_window_basis',{})) or list(packet['_sources'])
            if not ids:raise ValueError('核對窗口沒有可驗證的來源')
            jid=uid();persist={k:v for k,v in cfg.items() if k not in ('api_key','_analysis_snapshot')}
            store.db.execute('INSERT INTO jobs(id,book,config,state,total,created) VALUES(?,?,?,?,?,?)',(jid,bid,dumps(persist),'queued',1,time.time()))
            store.db.execute("UPDATE stage_tasks SET state='running',job=? WHERE plan=? AND ordinal=?",(jid,pid,task['ordinal']))
            store.db.execute("UPDATE pipeline_chapters SET job=?,state='running',error=NULL WHERE run=? AND chapter=?",(jid,run['id'],chapter))
            controls[jid]={'cancel':threading.Event(),'pause':threading.Event(),'finished':False}
            terms=store.terms(bid)
        started=time.time();worker(jid,[ids[0]],cfg,terms)
        with store.lock,store.db:
            store.db.execute('INSERT OR REPLACE INTO pipeline_stage_times VALUES(?,?,?,?)',(jid,started,time.time(),time.time()-started))
            saved=store.db.execute('SELECT c.data FROM pipeline_checks c JOIN requests r ON r.id=c.request WHERE r.job=? AND r.receipt IS NOT NULL ORDER BY r.rowid DESC LIMIT 1',(jid,)).fetchone()
            if saved:stage_windows.complete(store,pid,task['ordinal'],json.loads(saved[0]))
            else:
                store.db.execute("UPDATE stage_tasks SET state='failed' WHERE plan=? AND ordinal=?",(pid,task['ordinal']))
                if replan_truncated(jid,task['ordinal']):continue
                job=store.db.execute('SELECT error FROM jobs WHERE id=?',(jid,)).fetchone()
                raise ValueError(job['error'] or '核對窗口尚未保存結果')
    with store.lock:
        stage_windows.verify(store,pid)
        return stage_windows.merged(store,pid)


def pipeline_analysis_windows(run,row,profiles):
    import analysis_windows,stage_windows,person_context
    bid=run['book'];chapter=row['chapter']
    with store.lock,store.db:
        analysis_windows.setup(store)
        existing=store.db.execute('SELECT id,result FROM analysis_plans WHERE run=? AND chapter=?',(run['id'],chapter)).fetchone()
        if existing and existing['result']:return existing['result']
        if not existing and row['job']:
            old=store.db.execute('SELECT * FROM jobs WHERE id=?',(row['job'],)).fetchone()
            if old and json.loads(old['config']).get('_pipeline_stage')=='understand':
                saved=store.db.execute('SELECT receipt FROM requests WHERE job=? AND receipt IS NOT NULL ORDER BY rowid DESC LIMIT 1',(old['id'],)).fetchone()
                if saved:return json.loads(saved[0])['review_id']
        if store.db.execute("SELECT 1 FROM jobs WHERE book=? AND state IN ('running','queued','paused')",(bid,)).fetchone():raise Conflict('另有工作進行中')
        config=dict(book_pipeline.profile_for_stage(profiles,'understand'))
        config.update(language=profiles.get('chapter_languages',{}).get(str(chapter)) or store.db.execute('SELECT language FROM books WHERE id=?',(bid,)).fetchone()[0],
                      task=chapter_review.TASK,_pipeline_id=run['id'],_pipeline_chapter=chapter,_pipeline_stage='understand',_scope='chapter',_chapter=chapter)
        if existing:pid=existing['id']
        else:
            import hierarchy
            import work_obligations
            work_obligations.review_config(store,bid,chapter,profiles,config,row.get('_waiting',{}))
            import analysis_planning
            if row.get('_fresh'):
                config['_only_units']=row['_fresh']
            snap=analysis_planning.prepare(store,bid,[chapter],config,{} if row.get('_fresh') else row.get('_reused_units',{}))
            pid=analysis_windows.create(store,run['id'],chapter,snap,config,
                                        reuse=profiles['translation'].get('draft_policy','reuse')=='reuse')
    import analysis_execution
    def on_job(jid):
        store.db.execute("UPDATE pipeline_chapters SET job=?,state='running',error=NULL WHERE run=? AND chapter=?",(jid,run['id'],chapter))
    return analysis_execution.execute(store,pid,bid,config,worker,controls,
        lambda:book_pipeline.RUNTIME.get(run['id'],{}).get('stop',threading.Event()).is_set(),on_job)


def pipeline_execute(run,row,profiles):
    stage=row['stage'];bid=run['book'];chapter=row['chapter']
    if stage=='resolve':
        import machine_resolution
        return machine_resolution.process(store,run,row,profiles,resolution_execute,lambda:book_pipeline.RUNTIME.get(run['id'],{}).get('stop',threading.Event()).is_set())
    if stage in ('audit','recheck'):return pipeline_check_windows(run,row,profiles)
    if stage=='understand':return pipeline_analysis_windows(run,row,profiles)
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
            import dispatch_state
            dispatch_state.require_job_ready(store,row['job'])
        if store.db.execute("SELECT 1 FROM jobs WHERE book=? AND state IN ('running','queued','paused')",(bid,)).fetchone():raise Conflict('另有工作進行中')
        language=store.db.execute('SELECT language FROM books WHERE id=?',(bid,)).fetchone()[0]
        language=profiles.get('chapter_languages',{}).get(str(chapter),language)
        config=dict(book_pipeline.profile_for_stage(profiles,stage))
        if stage=='translate' and chapter_routes.local(profiles,chapter):
            config=chapter_routes.translation(config,language)
        config.update(language=language,task='translate' if stage=='translate' else 'review_chapters',_pipeline_id=run['id'],_pipeline_chapter=chapter,_pipeline_stage=stage,_scope='chapter',_chapter=chapter)
        terms=store.terms(bid)
        if stage=='translate':
            import reuse_plan
            import work_obligations
            _,waiting,_=work_obligations.scope(store,run,chapter)
            _,drafts,blocks=reuse_plan.drafting(store,bid,chapter,profiles,run['id'],waiting=waiting)
            ids=drafts['translate']
            if waiting or str(chapter) in profiles.get('unit_scope',{}):config['_selected_only']=True
            if blocks:config['_blocks']=blocks
            if not ids:return None
            if any(store.unit(id)['locked'] for id in ids):raise Conflict('尚未翻譯的區塊已人工鎖定，請先處理')
            config['chapter_contexts']=None
        else:
            if stage=='understand':
                snap=chapter_review.prepare(store,bid,[chapter],config.get('max_source_chars',80000),terms,mode='combined')
                snap=book_pipeline.review_reuse.scope(snap,row.get('_reused_units',{}))
                __import__('memory_context').attach(store,bid,snap)
            else:snap=book_pipeline.check_snapshot(store,row['review'],stage,json.loads(row['audit']) if row['audit'] and book_pipeline.workflow_policy.normalize(profiles.get('workflow'))['audit'] else None)
            import person_context
            person_context.attach(store,bid,snap,stage)
            if len(dumps(chapter_review.public(snap)))>config.get('max_source_chars',80000):raise ValueError('此章審核資料超過長篇模型字元上限；請調整範圍或略過本章')
            config['_analysis_snapshot']=snap;ids=[next(iter(chapter_review.units(snap)))]
        jid=uid();persist={k:v for k,v in config.items() if k not in ('api_key','_analysis_snapshot','chapter_contexts')}
        store.db.execute('INSERT INTO jobs(id,book,config,state,total,created) VALUES(?,?,?,?,?,?)',(jid,bid,dumps(persist),'queued',len(ids),time.time()))
        store.db.execute("UPDATE book_pipelines SET state=CASE WHEN state='pausing' THEN state ELSE 'running' END,error=NULL WHERE id=?",(run['id'],))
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

@app.get('/books/{bid}/desktop-work')
def desktop_work_status(bid:str):
    import desktop_work
    return desktop_work.current(store,bid,controls)

@app.get('/books/{bid}/pipeline/{id}/chapters/{chapter}')
def pipeline_detail(bid:str,id:str,chapter:int):
    with store.lock:
        row=store.db.execute('SELECT c.* FROM pipeline_chapters c JOIN book_pipelines r ON r.id=c.run WHERE r.id=? AND r.book=? AND c.chapter=?',(id,bid,chapter)).fetchone()
        if not row:raise ValueError('章節流程不存在')
        value=dict(row)
        for k in ('audit','recheck','result'):
            if value[k]:value[k]=json.loads(value[k])
        from audit_history import enrich
        from pipeline_progress import describe
        if value['job']:
            import dispatch_state
            value.update(dispatch_state.job_state(store,value['job']))
            req=store.db.execute('SELECT snapshot FROM requests WHERE job=? ORDER BY rowid DESC LIMIT 1',(value['job'],)).fetchone()
            if req:
                snap=json.loads(req['snapshot'])
                if 'draft_chapters' in snap:value['review_scope']={'processing':len(chapter_review.units(snap)),'reused':len(snap.get('_reused_units',{}))}
        value['progress']=describe(store,value)
        if value.get('review') and store.db.execute("SELECT 1 FROM sqlite_master WHERE name='stage_window_plans'").fetchone():
            report=store.db.execute("""SELECT json_extract(data,'$.comparison') FROM stage_window_plans
                WHERE run=? AND chapter=? AND stage='recheck' AND review=? ORDER BY rowid DESC LIMIT 1""",
                (id,chapter,value['review'])).fetchone()
            if report and report[0]:value['comparison']=json.loads(report[0])
        config=store.db.execute('SELECT config FROM book_pipelines WHERE id=?',(id,)).fetchone()[0]
        workflow=book_pipeline.workflow_policy.normalize(json.loads(config).get('workflow'))
        value['enabled_checks']={stage:workflow[stage] for stage in ('audit','recheck')}
        import machine_resolution
        value['machine_resolution']=machine_resolution.details(store,id,chapter)
        return enrich(store,value)

@app.get('/books/{bid}/chapter-languages')
def chapter_languages(bid:str):
    with store.lock:return chapter_routes.catalog(store,bid)

@app.post('/books/{bid}/pipeline/remaining')
def pipeline_remaining(bid:str,body:dict):
    with store.lock:
        return review_state.preview(store,bid,dict(body,scope='remaining'),scope_only=True)

@app.post('/books/{bid}/pipeline/preview')
def pipeline_preview(bid:str,body:dict):
    with store.lock:return review_state.preview(store,bid,body)

@app.post('/books/{bid}/pipeline')
def pipeline_start(bid:str,body:dict):
    profiles=dict(body.get('profiles',{}));profiles['workflow']=book_pipeline.workflow_policy.normalize(body.get('workflow',profiles.get('workflow')));key=body.get('request_key')
    if key is not None and (not isinstance(key,str) or not 8<=len(key)<=100):raise ValueError('開始請求識別碼無效')
    profiles.pop('reference',None)
    profiles.pop('chapter_languages',None)
    profiles.pop('unit_scope',None)
    intent=dumps({**({'selection':body.get('selection')} if body.get('scope')=='hierarchy' else {}),**({'language_overrides':body['language_overrides']} if 'language_overrides' in body else {}),'profiles':{k:book_pipeline.safe_config(profiles.get(k,{})) for k in ('translation','understanding','audit') if k in profiles},'workflow':profiles['workflow'],'scope':body.get('scope'),'chapters':body.get('chapters')})
    with store.lock:
        if key:
            old=store.db.execute('SELECT * FROM pipeline_start_keys WHERE book=? AND request_key=?',(bid,key)).fetchone()
            if old:
                if old['intent']!=intent:raise Conflict('相同開始請求的設定不同，請重新確認')
                return {'id':old['run'],'reused':True}
        plan=review_state.preview(store,bid,body)
        if body.get('preview_revision') and body['preview_revision']!=plan['preview_revision']:raise Conflict('範圍或稿件已變更，請重新預覽')
        if not plan['chapters']:raise ValueError('此範圍沒有剩餘待處理章節')
        if plan.get('unit_scope'):
            profiles['unit_scope']=plan['unit_scope']
        if plan.get('chapter_languages') is not None:
            profiles['chapter_languages']=plan['chapter_languages']
        id=book_pipeline.create(store,bid,profiles,plan['chapters'],key,intent,overrides=body.get('language_overrides',{}))
        book_pipeline.launch(store,id,profiles,pipeline_execute)
    return {'id':id}

@app.post('/books/{bid}/pipeline/{id}/recover')
def pipeline_recover(bid:str,id:str):
    with store.lock:
        row=store.db.execute('SELECT book,state FROM book_pipelines WHERE id=?',(id,)).fetchone()
        if not row or row['book']!=bid:raise ValueError('工作不屬於此書')
        if row['state'] not in ('paused','cancelled') or book_pipeline.RUNTIME.get(id,{}).get('thread') and book_pipeline.RUNTIME[id]['thread'].is_alive():raise Conflict('請等待流程暫停後查回')
        import dispatch_state
        dispatch_state.setup(store)
        ids=[r['id'] for r in store.rows(f"SELECT DISTINCT j.id FROM jobs j JOIN requests r ON r.job=j.id JOIN request_dispatches d ON d.request=r.id WHERE json_extract(j.config,'$._pipeline_id')=? AND d.state IN {dispatch_state.OPEN} AND r.receipt IS NULL",(id,))]
    return {'jobs':[recover_dispatches(jid) for jid in ids]}

@app.post('/books/{bid}/pipeline/{id}/action')
def pipeline_action(bid:str,id:str,body:dict):
    with store.lock:
        row=store.db.execute('SELECT book FROM book_pipelines WHERE id=?',(id,)).fetchone()
        if not row or row['book']!=bid:raise ValueError('流程不屬於這本書')
    if body.get('action')=='resume':
        import repair_policy,volume_handoff
        with store.lock:
            route,_=volume_handoff.load(store,id)
            recover_first=route and len(route['visits'])>1 and repair_policy.blocked(store,id)
        if recover_first:
            # Read a saved response or the original turn only. Launch checks
            # again under the lock and cannot bypass an inconclusive lookup.
            pipeline_recover(bid,id)
        book_pipeline.launch(store,id,body.get('profiles',{}),pipeline_execute,
                             volume_confirmation=body.get('volume_confirmation'))
    else:book_pipeline.action(store,id,body.get('action'),before=body.get('before'))
    return {'saved':True}


@app.post('/books/{bid}/pipeline/{id}/policy')
def pipeline_policy(bid:str,id:str,body:dict):
    with store.lock:
        run=store.db.execute('SELECT book FROM book_pipelines WHERE id=?',(id,)).fetchone()
        if not run or run['book']!=bid:raise ValueError('流程不屬於這本書')
        return book_pipeline.change_policy(store,id,body,body.get('apply') is True)

@app.post('/books/{bid}/native-review')
def native_review_panel(bid:str,body:dict):
    import native_review
    return native_review.handle(store,bid,body)

@app.post('/books/{bid}/native-knowledge')
def native_knowledge_panel(bid:str,body:dict):
    import native_knowledge
    return native_knowledge.execute(store,bid,body)

@app.post('/books/{bid}/native-publication')
def native_publication_panel(bid:str,body:dict):
    import native_publication
    return native_publication.handle(store,bid,body)

@app.post('/books/{bid}/native-reader')
def native_book_reader(bid:str,body:dict):
    import native_reader
    return native_reader.handle(store,'books',bid,body)

@app.post('/editions/{eid}/native-reader')
def native_edition_reader(eid:str,body:dict):
    import native_reader
    return native_reader.handle(store,'editions',eid,body)

# Native clients use the same authenticated transport, book store and job launchers.
# Only the command gateway can start work. A preview, snapshot or reconnect never does.
@app.get('/desktop/v1')
def desktop_info():
    return desktop_contract.describe(BUILD,host=_session.host,desktop_version=_session.version)

@app.post('/desktop/v1/books/{bid}/{operation}')
def desktop_command(bid:str,operation:str,body:dict):
    try:
        return desktop_contract.handle(store, bid, operation, body,
            launchers=dict(pipeline=pipeline_start, translate=start_job, resume=pipeline_action,
                           change_policy=pipeline_policy))
    except (ValueError, KeyError, TypeError) as exc:
        return JSONResponse(desktop_contract.error(operation, exc),
                            409 if isinstance(exc, Conflict) else 400)
    except (ConnectionError, TimeoutError) as exc:
        return JSONResponse(desktop_contract.error(operation, exc), 503)

@app.get('/events')
def events(after:int=0):
    with store.lock:return store.rows('SELECT * FROM events WHERE id>? ORDER BY id LIMIT 200',(after,))
@app.on_event('startup')
def retry_saved_chat_archives():
    threading.Thread(target=archive_saved_chats,daemon=True).start()
@app.on_event('shutdown')
def shutdown():
    for r in list(book_pipeline.RUNTIME.values()):r['stop'].set()
    for r in list(manual_analysis.RUNTIME.values()):r['stop'].set()
    for c in list(controls.values()):
        if c.get('desktop') and c.get('at_boundary') and c['pause'].is_set():
            c['suspended']=True
        c['cancel'].set()
    for c in list(active_clients):c.close()
    if catalog_client:catalog_client.close()
    local_services.pool.close()
@app.post('/shutdown')
def stop():
    if runner:runner.should_exit=True
    else:shutdown()
    return {'ok':True}


class DesktopServer(uvicorn.Server):
    async def startup(self,sockets=None):
        await super().startup(sockets=sockets)
        if self.started:
            _session.ready(self,desktop_info(),TOKEN)


if __name__=='__main__':
    BASE=f'http://127.0.0.1:{_session.listener.getsockname()[1]}'
    runner=DesktopServer(uvicorn.Config(app,log_level='warning',access_log=False))
    try:
        runner.run(sockets=[_session.listener])
    except (Exception,SystemExit) as exc:
        if runner.started:
            raise
        core_startup.report_failure(exc)
        raise SystemExit(2) from None
