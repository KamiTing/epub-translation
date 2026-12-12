"""Compare full-source review against a completed selective canary, on identical drafts."""
import json,os,pathlib,shutil,sqlite3,subprocess,sys,tempfile,time,urllib.request
ROOT=pathlib.Path(__file__).resolve().parent.parent
source=pathlib.Path(sys.argv[1]).resolve();assert source.is_relative_to((ROOT/'tests/artifacts').resolve()) and source.name.startswith('review-live-')
evidence=json.loads((ROOT.parent/'draft-first-live-validation.json').read_text(encoding='utf8'));assert evidence['passed']
data=pathlib.Path(tempfile.mkdtemp(prefix='review-comparison-',dir=ROOT/'tests/artifacts'))/'data';shutil.copytree(source,data)
with sqlite3.connect(data/'library.sqlite') as db:
 snapshot=json.loads(db.execute('SELECT snapshot FROM chapter_reviews ORDER BY created DESC LIMIT 1').fetchone()[0]);bid=db.execute('SELECT id FROM books').fetchone()[0]
p=subprocess.Popen([sys.executable,str(ROOT/'core/server.py')],env=dict(os.environ,EPUB_DATA_DIR=str(data),PYTHONIOENCODING='utf8'),stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,encoding='utf8',creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
info=json.loads(p.stdout.readline());base=f'http://127.0.0.1:{info["port"]}'
def api(route,body=None):
 req=urllib.request.Request(base+route,data=json.dumps(body).encode() if body is not None else None,headers={'Authorization':'Bearer '+info['token'],'Content-Type':'application/json'})
 with urllib.request.urlopen(req,timeout=90) as r:return json.load(r)
def total(rows):
 return {'input_tokens':sum(r['data']['input_tokens'] for r in rows if r['data']['known']),'output_tokens':sum(r['data']['output_tokens'] for r in rows if r['data']['known']),'unknown':sum(not r['data']['known'] for r in rows)}
try:
 for _ in range(50):
  try:api('/health');break
  except Exception:time.sleep(.1)
 for c in snapshot['draft_chapters']:
  for u in c['units']:
   current=api('/units/'+u['unit_id'])
   if current['selected']!=u['revision']:api('/units/'+u['unit_id']+'/select',{'candidate':u['revision'],'version':current['version'],'locked':True})
 jid=api('/jobs',{'book':bid,'chapters':[c['chapter'] for c in snapshot['draft_chapters']],'review_mode':'full','config':{'backend':'codex','model':evidence['model'],'task':'review_chapters','max_source_chars':80000}})['id']
 deadline=time.monotonic()+1200;last=None
 while time.monotonic()<deadline:
  job=next(j for j in api('/jobs') if j['id']==jid)
  if job['state']!=last:print(json.dumps({'stage':'full-source comparison','state':job['state']}),flush=True);last=job['state']
  if job['state'] not in ('queued','running','paused'):break
  time.sleep(.5)
 assert job['state']=='completed',job
 row=api(f'/books/{bid}/chapter-reviews')[0]
 target=next(u['unit_id'] for c in snapshot['draft_chapters'] for u in c['units'] if '姊姊' in u['translation'])
 detected=any(f['unit']==target and '妹' in f['data']['evidence'] for f in row['findings']);assert detected,row
 with sqlite3.connect(data/'library.sqlite') as db:full=[{'data':json.loads(r[0])} for r in db.execute('SELECT data FROM model_usage WHERE job=?',(jid,))]
 initial=total([r for r in evidence['usage'] if r['stage']=='translate']);repair=total([r for r in evidence['usage'] if r['stage']=='repair_review']);selective=total([r for r in evidence['usage'] if r['stage']=='review_chapters']);full=total(full)
 totals={mode:{k:initial[k]+repair[k]+review[k] for k in initial} for mode,review in [('selective',selective),('full',full)]}
 result={'passed':True,'same_initial_draft':True,'user_book_sent':False,'model':evidence['model'],'initial_translation':initial,'same_one_unit_repair':repair,'selective_review':selective,'full_review':full,'pipeline_totals_with_shared_initial_and_repair':totals,'known_injected_errors':1,'selective_detected':1,'full_detected':int(detected),'full_findings':row['data']['issues'],'limitations':'Single synthetic sample. Totals include shared initial translation and same selected repair; other suggestions are not all repaired. Input counts include provider context overhead and may include cached input. This is not a price estimate or a general accuracy/savings guarantee.'}
 (ROOT.parent/'draft-first-usage-comparison.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8');print(json.dumps(result,ensure_ascii=True),flush=True)
finally:
 try:api('/shutdown',{})
 except Exception:pass
 try:p.wait(timeout=10)
 except subprocess.TimeoutExpired:p.terminate()
