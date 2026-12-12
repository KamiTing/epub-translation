"""Real Codex canary: only self-authored source; includes an injected unreported error."""
import argparse,base64,json,os,pathlib,re,sqlite3,subprocess,sys,tempfile,time,urllib.request
from review_fixture import fixture
ROOT=pathlib.Path(__file__).resolve().parent.parent
parser=argparse.ArgumentParser();parser.add_argument('--small-model');parser.add_argument('--long-model');parser.add_argument('--output',default='draft-first-live-validation');args=parser.parse_args()
assert re.fullmatch(r'[a-z0-9-]+',args.output)
artifacts=ROOT/'tests/artifacts';artifacts.mkdir(exist_ok=True);data=pathlib.Path(tempfile.mkdtemp(prefix='review-live-',dir=artifacts));book=data/'source.epub';book.write_bytes(fixture())
p=subprocess.Popen([sys.executable,str(ROOT/'core/server.py')],env=dict(os.environ,EPUB_DATA_DIR=str(data),PYTHONIOENCODING='utf8'),stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,encoding='utf8',creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
info=json.loads(p.stdout.readline());base=f'http://127.0.0.1:{info["port"]}'
def api(route,body=None):
 req=urllib.request.Request(base+route,data=json.dumps(body).encode() if body is not None else None,headers={'Authorization':'Bearer '+info['token'],'Content-Type':'application/json'})
 try:
  with urllib.request.urlopen(req,timeout=90) as r:return json.load(r)
 except urllib.error.HTTPError as e:raise RuntimeError(e.read().decode()) from None
def wait(jid,stage):
 deadline=time.monotonic()+1800;last=None
 while time.monotonic()<deadline:
  job=next(j for j in api('/jobs') if j['id']==jid);state=(job['state'],job['done'])
  if state!=last:print(json.dumps({'stage':stage,'progress':state,'total':job['total']}),flush=True);last=state
  if job['state'] not in ('queued','running','paused'):
   assert job['state']=='completed',job
   return job
  time.sleep(.5)
 raise AssertionError('Live job timeout: '+stage)
try:
 for _ in range(50):
  try:api('/health');break
  except Exception:time.sleep(.1)
 bid=api('/import',{'path':str(book),'language':'ja','grouping':'source'})['id'];index=api(f'/books/{bid}/review-chapters');chapters=[c['id'] for c in index if c['title'] in ('旅立ち','再会')]
 catalog=api('/models',{'backend':'codex'});assert catalog['logged_in'];available={m['id'] for m in catalog['models']};model=args.long_model or catalog['models'][0]['id'];small_model=args.small_model or model;assert model in available and small_model in available
 config={'backend':'codex','model':model};small_config={'backend':'codex','model':small_model}
 print(json.dumps({'small_model':small_model,'long_model':model,'data':str(data)}),flush=True)
 initial=api('/jobs',{'book':bid,'scope':'book','config':dict(small_config,task='translate')})['id'];wait(initial,'initial translation')
 initial_units=api(f'/books/{bid}/units')['items'];assert all(u['selected'] for u in initial_units)
 target=next(u for u in initial_units if 'ミナは春人の妹だった。' in u['source_text']);assert '妹妹' in target['translation'],target['translation']
 # Deliberately inject a realistic error after genuine initial translation. No doubt is recorded.
 api('/units/'+target['id']+'/edit',{'text':target['translation'].replace('妹妹','姊姊'),'version':target['version']});before=api('/units/'+target['id'])
 jid=api('/jobs',{'book':bid,'chapters':chapters,'review_mode':'selective','config':dict(config,task='review_chapters',max_source_chars=80000)})['id'];wait(jid,'chapter review')
 row=api(f'/books/{bid}/chapter-reviews')[0];findings=[f for f in row['findings'] if f['unit']==target['id'] and '妹' in f['data']['evidence']]
 assert findings,row
 proposals=api(f'/books/{bid}/catalog-proposals');assert not set(t['source'] for t in proposals).intersection({'図書館','薬草','革袋','地図'})
 assert api('/units/'+target['id'])['selected']==before['selected'];assert not api(f'/books/{bid}/terms')
 for f in findings:api(f'/books/{bid}/review-findings/{f["id"]}',{'action':'accept','version':f['version']})
 repair=api(f'/books/{bid}/repair-findings',{'ids':[f['id'] for f in findings],'config':small_config});assert repair['units']==1;wait(repair['id'],'targeted repair')
 newrow=api(f'/books/{bid}/chapter-reviews')[0];f=next(f for f in newrow['findings'] if f['id']==findings[0]['id']);assert f['candidate']
 revisions=api(f'/units/{target["id"]}/revisions');candidate=next(r for r in revisions if r['id']==f['candidate']);assert '妹妹' in candidate['text'] and '姊姊' not in candidate['text'],candidate
 assert api('/units/'+target['id'])['selected']==before['selected']
 api('/units/'+target['id']+'/select',{'candidate':candidate['id'],'version':before['version'],'locked':True})
 exported=api(f'/books/{bid}/export',{'bilingual':True,'draft':False});assert not exported['missing'];(data/'translated.epub').write_bytes(base64.b64decode(exported['data']))
 with sqlite3.connect(data/'library.sqlite') as db:
  reports=db.execute('SELECT COUNT(*) FROM draft_signals').fetchone()[0];access=db.execute("SELECT kind,COUNT(*) FROM review_access GROUP BY kind").fetchall()
  assert reports==len(initial_units)
  assert sum(n for kind,n in access if kind in ('source','search'))>0
 usage=api(f'/books/{bid}/model-usage')
 result={'passed':True,'backend':'codex','model':model,'small_model':small_model,'long_model':model,'data':str(data),'user_book_sent':False,'source':'self-authored two-chapter fantasy story','initial_units':len(initial_units),'initial_translations':[{'source':u['source_text'],'translation':u['translation']} for u in initial_units],'draft_signal_records':reports,'injected_error':'妹 translated as 姊姊; no self-reported doubt','review':row,'repair_units':repair['units'],'repaired_text':candidate['text'],'source_access':access,'usage':usage,'epub_exported':True}
 (ROOT.parent/(args.output+'.json')).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8');print(json.dumps({'passed':True,'small_model':small_model,'long_model':model,'initial_units':len(initial_units),'findings':len(row['findings']),'repair_units':1}),flush=True)
finally:
 try:api('/shutdown',{})
 except Exception:pass
 try:p.wait(timeout=10)
 except subprocess.TimeoutExpired:p.terminate()
