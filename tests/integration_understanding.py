"""Live Codex canary; sends only the self-authored two-chapter fixture."""
import json,os,pathlib,subprocess,sys,tempfile,time,urllib.request
from understanding_fixture import fixture
ROOT=pathlib.Path(__file__).resolve().parent.parent
artifacts=ROOT/'tests/artifacts';artifacts.mkdir(exist_ok=True);data=pathlib.Path(tempfile.mkdtemp(prefix='understanding-live-',dir=artifacts));book=data/'source.epub';book.write_bytes(fixture())
p=subprocess.Popen([sys.executable,str(ROOT/'core/server.py')],env=dict(os.environ,EPUB_DATA_DIR=str(data),PYTHONIOENCODING='utf8'),stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,encoding='utf8',creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
info=json.loads(p.stdout.readline());base=f'http://127.0.0.1:{info["port"]}'
def api(route,body=None):
    req=urllib.request.Request(base+route,data=json.dumps(body).encode() if body is not None else None,headers={'Authorization':'Bearer '+info['token'],'Content-Type':'application/json'})
    with urllib.request.urlopen(req,timeout=90) as r:return json.load(r)
try:
    for _ in range(50):
        try:api('/health');break
        except Exception:time.sleep(.1)
    bid=api('/import',{'path':str(book),'language':'ja','grouping':'source'})['id'];index=api(f'/books/{bid}/understanding-chapters');chapters=[c['id'] for c in index if c['title'] in ('出発','真相')]
    catalog=api('/models',{'backend':'codex'});assert catalog['logged_in'];model=catalog['models'][0]['id']
    jid=api('/jobs',{'book':bid,'chapters':chapters,'config':{'backend':'codex','model':model,'task':'understand_chapters','max_source_chars':80000}})['id']
    deadline=time.monotonic()+1200;last=None
    while time.monotonic()<deadline:
        job=next(j for j in api('/jobs') if j['id']==jid);state=(job['state'],job['done'])
        if state!=last:print(json.dumps({'progress':state}),flush=True);last=state
        if job['state'] not in ('running','queued','paused'):break
        time.sleep(.5)
    assert job['state']=='completed',job
    rows=api(f'/books/{bid}/understandings');assert len(rows)==1;row=rows[0];assert row['chapters']==chapters and not row['active_chapters']
    terms=api(f'/books/{bid}/catalog-proposals');assert terms and not api(f'/books/{bid}/terms')
    assert not set(t['source'] for t in terms).intersection({'図書館','剣','薬草','地図','袋'})
    assert all(not u['selected'] for u in api(f'/books/{bid}/units')['items'])
    result={'passed':True,'backend':'codex','model':model,'input':'self-authored two complete chapters; includes a late clarification of a character title','user_book_sent':False,'chapters':chapters,'result':row,'term_proposals':terms,'translation_written':False}
    (ROOT.parent/'understanding-live-validation.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8');print(json.dumps({'passed':True,'model':model,'chapters':len(chapters),'important_terms':len(terms)}),flush=True)
finally:
    try:api('/shutdown',{})
    except Exception:pass
    try:p.wait(timeout=10)
    except subprocess.TimeoutExpired:p.terminate()
