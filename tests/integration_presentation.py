"""Live Codex rendering canary using only self-authored fixtures and recorded initial drafts."""
import base64,json,os,pathlib,re,subprocess,sys,tempfile,time,urllib.request
from review_fixture import fixture
ROOT=pathlib.Path(__file__).resolve().parent.parent
prior=json.loads((ROOT/'tests/fixtures/initial-luna-drafts.json').read_text(encoding='utf8'))
data=pathlib.Path(tempfile.mkdtemp(prefix='presentation-live-',dir=ROOT/'tests/artifacts'));epub=data/'source.epub';epub.write_bytes(fixture())
p=subprocess.Popen([sys.executable,str(ROOT/'core/server.py')],env=dict(os.environ,EPUB_DATA_DIR=str(data),PYTHONIOENCODING='utf8'),stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,encoding='utf8',creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
info=json.loads(p.stdout.readline());base='http://127.0.0.1:'+str(info['port'])
def api(route,body=None):
 req=urllib.request.Request(base+route,data=json.dumps(body).encode() if body is not None else None,headers={'Authorization':'Bearer '+info['token'],'Content-Type':'application/json'})
 try:
  with urllib.request.urlopen(req,timeout=90) as r:return json.load(r)
 except urllib.error.HTTPError as e:raise RuntimeError(e.read().decode()) from None
def wait(jid):
 end=time.monotonic()+1500;last=None
 while time.monotonic()<end:
  j=next(j for j in api('/jobs') if j['id']==jid)
  if (j['state'],j['done'])!=last:print(json.dumps({k:j[k] for k in ('state','done','total','task')},ensure_ascii=True),flush=True);last=(j['state'],j['done'])
  if j['state'] not in ('queued','running','paused'):
   assert j['state']=='completed',j;return
  time.sleep(.5)
 raise AssertionError('timeout')
def normalize(s):return re.sub(r'\[\[[a-f0-9]{8}:\d+\]\]','[[FORMAT]]',s)
try:
 bid=api('/import',{'path':str(epub),'language':'ja','grouping':'source'})['id'];units=api(f'/books/{bid}/units')['items'];recorded={normalize(u['source']):u for u in prior['initial_translations']}
 for u in units:
  old=recorded[normalize(u['source_text'])];text=old['translation'];oldmarks=re.findall(r'\[\[[a-f0-9]{8}:\d+\]\]',old['source']);newmarks=re.findall(r'\[\[[a-f0-9]{8}:\d+\]\]',u['source_text']);assert len(oldmarks)==len(newmarks)
  for a,b in zip(oldmarks,newmarks):text=text.replace(a,b)
  if 'ミナは春人の妹だった。' in u['source_text']:text=text.replace('妹妹','姊姊');target=u['id']
  api('/units/'+u['id']+'/edit',{'text':text,'version':u['version']})
 # Initial signals belong to the recorded generation, not these manual fixture revisions.
 # Add no forged signals: v2 must still discover source-grounded terms beyond an empty candidate list.
 catalog=api('/models',{'backend':'codex'});available={m['id'] for m in catalog['models']};assert {'gpt-6-luna','gpt-6.2-sol'}<=available
 chapters=[c['id'] for c in api(f'/books/{bid}/review-chapters') if c['units']]
 j=api('/jobs',{'book':bid,'chapters':chapters,'review_mode':'selective','config':{'backend':'codex','model':'gpt-6.2-sol','task':'review_chapters','input_presentation':'markdown','term_analysis':True,'max_source_chars':80000}});wait(j['id'])
 review=api(f'/books/{bid}/chapter-reviews')[0];assert review['presentation']['presentation']=='markdown';assert 'candidate_review' in review['data']
 findings=[f for f in review['findings'] if f['unit']==target and '妹' in f['data']['evidence']];assert findings,review
 f=findings[0];api(f'/books/{bid}/review-findings/{f["id"]}',{'version':f['version'],'action':'accept'})
 before=api('/units/'+target)
 j=api(f'/books/{bid}/repair-findings',{'ids':[f['id']],'config':{'backend':'codex','model':'gpt-6-luna'}});assert j['units']==1;wait(j['id'])
 row=api(f'/books/{bid}/chapter-reviews')[0];f=next(x for x in row['findings'] if x['id']==f['id']);candidate=next(r for r in api(f'/units/{target}/revisions') if r['id']==f['candidate'])
 assert '妹妹' in candidate['text'] and '姊姊' not in candidate['text'];assert api('/units/'+target)['selected']==before['selected']
 api('/units/'+target+'/select',{'candidate':candidate['id'],'version':before['version'],'locked':True})
 exported=api(f'/books/{bid}/export',{'bilingual':True,'draft':False});assert not exported['missing'];(data/'translated.epub').write_bytes(base64.b64decode(exported['data']))
 result={'passed':True,'data':str(data),'user_book_sent':False,'initial_drafts':'reused recorded Luna translations of self-authored fixture; no initial inference this run','long_model':'gpt-6.2-sol','small_model':'gpt-6-luna','format':'markdown','contract':'v2','review':review,'repair_units':1,'usage':api(f'/books/{bid}/model-usage'),'exported':True}
 (ROOT.parent/'presentation-live-validation.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8');print(json.dumps({'passed':True,'data':str(data),'findings':len(review['findings']),'repair_units':1}),flush=True)
finally:
 try:api('/shutdown',{})
 except Exception:pass
 try:p.wait(timeout=10)
 except subprocess.TimeoutExpired:p.terminate()
