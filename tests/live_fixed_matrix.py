"""Four bounded subscription runs on one paragraph, sharing frozen drafts in pairs."""
import argparse, hashlib, html, io, json, os, pathlib, socket, sqlite3, sys, tempfile, threading, time, zipfile
ROOT=pathlib.Path(__file__).resolve().parents[1]
EVAL=ROOT.parent/'docs/evaluations'
sys.path.insert(0,str(ROOT/'core'))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('group',choices=list('ABCD'))
    group=parser.parse_args().group
    base=EVAL/'2026-12-06-fixed-draft-matrix'
    base.mkdir(exist_ok=True)
    folder=pathlib.Path(tempfile.mkdtemp(prefix=group+'-',dir=base))
    os.environ['EPUB_DATA_DIR']=str(folder)
    from test_core import make_epub
    import server, book_pipeline, understanding, uvicorn
    old=EVAL/'2026-12-05-water-matrix-quality'
    row=next(r for r in json.loads((old/'aligned-texts.json').read_text(encoding='utf-8')) if r['anchor']=='u08-p15')
    source=row['source'];initial=row['groups']['A' if group in 'AB' else 'C']['initial']
    reference=pathlib.Path(json.loads((old/'knowledge-and-metrics.json').read_text(encoding='utf-8'))[group]['database'])
    with sqlite3.connect(reference.as_uri()+'?mode=ro',uri=True) as db:
        profiles=json.loads(db.execute('select config from book_pipelines order by created limit 1').fetchone()[0])
    for role in ('understanding','audit'):
        profiles[role]['input_presentation']='markdown'
    bio=io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(make_epub('ja'))) as src,zipfile.ZipFile(bio,'w') as dest:
        for item in src.infolist():
            value=src.read(item)
            if item.filename=='OEBPS/chapter.xhtml':
                value=('<html xmlns="http://www.w3.org/1999/xhtml"><head><title>核對</title></head><body><p>'+html.escape(source)+'</p></body></html>').encode()
            dest.writestr(item,value)
    store=server.store;book=store.import_book(bio.getvalue(),'ja','source')
    unit=next(u for u in store.units(book)['items'] if understanding.plain(u)==source)
    store.revision(unit,initial,'凍結的既有初稿',select=True,expected=unit['version'])
    sock=socket.socket();sock.bind(('127.0.0.1',0))
    server.BASE='http://127.0.0.1:'+str(sock.getsockname()[1])
    http=uvicorn.Server(uvicorn.Config(server.app,log_level='error'));http_thread=threading.Thread(target=http.run,kwargs={'sockets':[sock]},daemon=True);http_thread.start()
    start=time.monotonic()
    try:
        while not http.started:
            if time.monotonic()-start>10:raise RuntimeError('測試核心啟動逾時')
            time.sleep(.05)
        run=book_pipeline.create(store,book,profiles,[unit['chapter']])
        book_pipeline.launch(store,run,profiles,server.pipeline_execute)
        book_pipeline.RUNTIME[run]['thread'].join()
        saved=store.db.execute('select state,error from book_pipelines where id=?',(run,)).fetchone()
        final=store.db.execute('select r.text from units u join revisions r on r.id=u.selected where u.id=?',(unit['id'],)).fetchone()[0]
        jobs=[]
        for r in store.db.execute('select j.config,j.state,j.error,t.seconds,m.data from jobs j left join pipeline_stage_times t on t.job=j.id left join model_usage m on m.job=j.id order by j.created'):
            c=json.loads(r['config'])
            jobs.append({'stage':c.get('_pipeline_stage'),'model':c['model'],'backend':c['backend'],'reasoning':c.get('reasoning_effort','auto'),'state':r['state'],'seconds':r['seconds'],'usage':json.loads(r['data']) if r['data'] else None})
        report={'group':group,'anchor':row['anchor'],'source':source,'initial':initial,'initial_sha256':hashlib.sha256(initial.encode()).hexdigest(),
                'final':final,'state':saved['state'],'error':saved['error'],'seconds':round(time.monotonic()-start,2),'jobs':jobs}
        (folder/'evaluation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(group,saved['state'],len(jobs),flush=True)
        if saved['state'] not in ('completed','completed_with_warnings','completed_with_issues'):raise RuntimeError(saved['error'] or saved['state'])
    finally:
        http.should_exit=True;http_thread.join(5)

if __name__=='__main__':main()
