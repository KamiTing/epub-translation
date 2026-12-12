"""Run one subscription audit against frozen paragraph translations, with no answer key in the prompt."""
import html, io, json, os, pathlib, secrets, socket, sys, tempfile, threading, time, zipfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
EVAL = ROOT.parent/'docs/evaluations'
OUT = EVAL/'2026-12-06-fixed-paragraph-audit'
OUT.mkdir(exist_ok=True)
DATA = pathlib.Path(tempfile.mkdtemp(prefix='audit-', dir=OUT))
os.environ['EPUB_DATA_DIR'] = str(DATA)
sys.path.insert(0,str(ROOT/'core'))
from test_core import make_epub
import server, book_pipeline, chapter_review, understanding, review_transport, context_plan
from store import uid, dumps
from providers import Codex
import uvicorn


def main():
    rows = {r['anchor']:r for r in json.loads((EVAL/'2026-12-05-water-matrix-quality/aligned-texts.json').read_text(encoding='utf-8-sig'))}
    selected = [('u01-p01','A'),('u05-p13','B'),('u07-p10','D'),('u08-p15','A'),('u09-p14','C')]
    by_source = {rows[a]['source']:(a,g,rows[a]['groups'][g]['final']) for a,g in selected}
    body = ''.join('<p>'+html.escape(s)+'</p>' for s in by_source)
    data = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(make_epub('ja'))) as src,zipfile.ZipFile(data,'w') as dest:
        for entry in src.infolist():
            raw = src.read(entry)
            if entry.filename=='OEBPS/chapter.xhtml':
                raw = ('<html xmlns="http://www.w3.org/1999/xhtml"><head><title>試驗</title></head><body>'+body+'</body></html>').encode()
            dest.writestr(entry,raw)
    store=server.store;bid=store.import_book(data.getvalue(),'ja','source');ids={}
    for unit in store.units(bid)['items']:
        s=understanding.plain(unit)
        if s not in by_source:continue
        anchor,group,target=by_source[s]
        store.revision(unit,target,'既有實驗選稿',select=True,expected=unit['version'])
        ids[unit['id']]=dict(anchor=anchor,group=group)
        chapter=unit['chapter']
    assert len(ids)==len(selected)
    cfg={'backend':'codex','model':'gpt-6.2-sol','task':chapter_review.TASK,'input_presentation':'markdown',
         '_pipeline_id':uid(),'_pipeline_chapter':chapter,'_pipeline_stage':'audit'}
    snap=chapter_review.prepare(store,bid,[chapter],80000,[],mode='combined')
    rid,jid,rev=uid(),uid(),uid()
    with store.db:
        store.db.execute('INSERT INTO chapter_reviews VALUES(?,?,?,?,?,?,?)',(rev,bid,None,dumps(snap),dumps({'entity_graph':{'entities':[],'aliases':[],'relations':[]},'candidates':[]}),None,time.time()))
        snap=review_transport.prepare(book_pipeline.check_snapshot(store,rev,'audit'),cfg)
        store.db.execute('INSERT INTO jobs(id,book,config,state,total,created) VALUES(?,?,?,?,?,?)',(jid,bid,dumps(cfg),'running',1,time.time()))
        store.db.execute('INSERT INTO requests VALUES(?,?,?,?,?,NULL)',(rid,jid,0,next(iter(ids)),dumps(snap)))
        context_plan.save(store,rid,context_plan.build(snap,cfg,request_id=rid,book_id=bid))
    sock=socket.socket();sock.bind(('127.0.0.1',0))
    server.BASE='http://127.0.0.1:'+str(sock.getsockname()[1]);token=secrets.token_urlsafe(32);server.scopes[token]={'request':rid}
    http=uvicorn.Server(uvicorn.Config(server.app,log_level='error'));t=threading.Thread(target=http.run,kwargs={'sockets':[sock]},daemon=True);t.start()
    started=time.monotonic()
    try:
        while not http.started:
            if time.monotonic()-started>10:raise RuntimeError('測試核心啟動逾時')
            time.sleep(.05)
        with Codex(ROOT,{'EPUB_CORE_URL':server.BASE,'EPUB_SCOPE_TOKEN':token}) as client:
            client.translate(cfg['model'],rid,threading.Event(),lambda m:None,timeout=240)
            usage=client.usage
        saved=store.db.execute('SELECT data FROM pipeline_checks WHERE request=?',(rid,)).fetchone()
        if not saved:raise RuntimeError('模型未保存審核回執')
        decisions=json.loads(saved[0])['decisions']
        report={'model':cfg['model'],'elapsed_seconds':round(time.monotonic()-started,2),'usage':usage,
                'input':'凍結選稿與日文原句，無研究標籤或建議譯法','decisions':[dict(d,**ids[d['id'][5:]]) for d in decisions]}
        (DATA/'evaluation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(DATA,[(d['anchor'],d['verdict']) for d in report['decisions']])
    finally:
        http.should_exit=True;t.join(5);server.scopes.pop(token,None)

if __name__=='__main__':main()
