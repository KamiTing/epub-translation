"""Explicit, bounded live Codex integration check; never run by unittest discovery."""
import argparse,json,os,pathlib,secrets,socket,sys,threading,time
ROOT=pathlib.Path(__file__).resolve().parents[1]
OUT=ROOT.parent/'docs/evaluations/2026-12-05-memory-mcp-live'
OUT.mkdir(parents=True,exist_ok=True)
DATA=OUT/('data-'+time.strftime('%H%M%S'))
os.environ['EPUB_DATA_DIR']=str(DATA)
sys.path.insert(0,str(ROOT/'core'))
import server,chapter_review,understanding,book_pipeline,memory_context,review_transport,context_plan
from store import uid,dumps
from providers import Codex
from understanding_fixture import fixture
import uvicorn

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--presentation',choices=['legacy','markdown','json'],default='markdown');options=parser.parse_args()
 config={'backend':'codex','model':'gpt-6-luna','task':chapter_review.TASK}
 if options.presentation!='legacy':config['input_presentation']=options.presentation
 store=server.store;bid=store.import_book(fixture(False),'ja','source')
 chapter=next(c['id'] for c in understanding.chapter_index(store,bid) if c['title']=='出発')
 selected=[u for u in store.units(bid)['items'] if u['chapter']==chapter]
 for u in selected:store.revision(u,u['source_text'],'測試初稿',select=True,expected=u['version'])
 graph={'entities':[{'id':'e1','kind':'person','canonical_source':'春人','target':'春人','description':'合成測試背景，不能當作原文事實。'*260,'evidence':{'unit_id':selected[0]['id'],'quote':'出発'}}],'aliases':[],'relations':[]}
 bases=[{k:store.unit(u['id'])[k] for k in ('id','selected','version','source_sha256')} for u in selected]
 with store.db:
  store.db.execute('INSERT INTO pipeline_memory VALUES(?,?,?,?,?)',('synthetic-background',chapter,bid,dumps(graph),dumps(bases)))
  snap=chapter_review.prepare(store,bid,[chapter],80000,[],mode='full')
  memory_context.attach(store,bid,snap)
  snap['output_contract']+='\n本次是工具整合驗收：提交前必須以 epub_review_memory 查詢「春人」，從 offset=0 開始讀完全部 next_offset 頁面。這份背景是合成測試資料，不能據此建立人物事實。完成後仍依原契約提交全章核對 JSON。'
  if not snap['machine_context_coverage']['omitted_chapters']:raise RuntimeError('此測試必須有未選入背景')
  snap=review_transport.prepare(snap,config)
  jid,rid=uid(),uid()
  store.db.execute('INSERT INTO jobs(id,book,config,state,total,created) VALUES(?,?,?,?,?,?)',(jid,bid,dumps(config),'running',1,time.time()))
  store.db.execute('INSERT INTO requests VALUES(?,?,?,?,?,NULL)',(rid,jid,0,selected[0]['id'],dumps(snap)))
  context_plan.save(store,rid,context_plan.build(snap,config,request_id=rid,book_id=bid))
 sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
 server.BASE=f'http://127.0.0.1:{port}';token=secrets.token_urlsafe(32);server.scopes[token]={'request':rid}
 http=uvicorn.Server(uvicorn.Config(server.app,log_level='error'));thread=threading.Thread(target=http.run,kwargs={'sockets':[sock]},daemon=True);thread.start()
 deadline=time.monotonic()+10
 while not http.started and time.monotonic()<deadline:time.sleep(.05)
 if not http.started:raise RuntimeError('隔離測試伺服器未就緒')
 report={'model':'gpt-6-luna','presentation':options.presentation,'data_dir':str(DATA),'book':bid,'request':rid,'memory_coverage':snap['machine_context_coverage'],'scope':'synthetic MCP memory paging integration, not translation quality'}
 start=time.monotonic()
 try:
  with Codex(ROOT,{'EPUB_CORE_URL':server.BASE,'EPUB_SCOPE_TOKEN':token}) as client:
   client.translate('gpt-6-luna',rid,threading.Event(),lambda message:print(message,flush=True),timeout=180)
   report['usage']=client.usage;report['tools']=client.mcp_status
  receipt=store.db.execute('SELECT receipt FROM requests WHERE id=?',(rid,)).fetchone()[0]
  report['receipt']=json.loads(receipt) if receipt else None
  report['memory_pages']=[dict(r) for r in store.db.execute('SELECT query,start,end,total FROM memory_page_reads WHERE request=? ORDER BY start',(rid,))]
  if not receipt or len(report['memory_pages'])<2:raise RuntimeError('未驗證到完整分頁讀取及提交')
  report['passed']=True
 except Exception as error:
  report.update(passed=False,error=str(error));raise
 finally:
  report['seconds']=time.monotonic()-start
  report['mcp_delivery']=context_plan.delivery_summary(store,rid)
  output=OUT/('result-'+options.presentation+'-'+DATA.name+'.json')
  output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
  http.should_exit=True;thread.join(5);server.scopes.pop(token,None)
  print(json.dumps({'passed':report.get('passed'),'seconds':report['seconds'],'report':str(output)},ensure_ascii=False),flush=True)

if __name__=='__main__':main()
