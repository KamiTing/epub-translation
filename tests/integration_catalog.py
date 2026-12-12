import os,pathlib,subprocess,json,time,urllib.request,tempfile,sys
ROOT=pathlib.Path(__file__).resolve().parent.parent
out=ROOT.parent;data=tempfile.mkdtemp(prefix='discovery-',dir=ROOT/'tests/artifacts')
p=subprocess.Popen([sys.executable,str(ROOT/'core/server.py')],env=dict(os.environ,EPUB_DATA_DIR=data,PYTHONIOENCODING='utf8'),stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,encoding='utf8')
info=json.loads(p.stdout.readline());base=f'http://127.0.0.1:{info["port"]}'
def api(route,body=None):
    req=urllib.request.Request(base+route,data=json.dumps(body).encode() if body is not None else None,headers={'Authorization':'Bearer '+info['token'],'Content-Type':'application/json'})
    with urllib.request.urlopen(req,timeout=90) as r:return json.load(r)
try:
    for _ in range(50):
        try:api('/health');break
        except Exception:time.sleep(.1)
    bid=api('/import',{'path':str(ROOT/'fixtures/fantasy-ja.epub'),'language':'ja'})['id']
    assert api('/books/'+bid+'/terms')==[]
    catalog=api('/models',{'backend':'codex'});assert catalog['logged_in'] and catalog['models'];model=catalog['models'][0]['id']
    jid=api('/jobs',{'book':bid,'scope':'chapter','chapter':0,'config':{'backend':'codex','model':model,'task':'extract_catalog'}})['id']
    end=time.monotonic()+600;last=None
    while time.monotonic()<end:
        job=next(j for j in api('/jobs') if j['id']==jid)
        label=(job['state'],job['done'])
        if label!=last:print('progress',label,flush=True);last=label
        if job['state'] not in ('running','queued','paused'):break
        time.sleep(.5)
    assert job['state']=='completed',job
    proposals=api('/books/'+bid+'/catalog-proposals');assert proposals
    sources=[r['source'] for r in proposals]
    expected=['春人','リュミエール','月影の森','星詠みの欠片','黎明の雫','ヴァルネリア','蒼穹の羅針盤','ミオ']
    covered={word:any(word in source for source in sources) for word in expected}
    ordinary={'図書館','地図','革袋','霊薬','石碑','森','都市'};false_positives=sorted(ordinary.intersection(sources))
    assert all(covered.values()) and not false_positives,(covered,false_positives)
    assert api('/books/'+bid+'/terms')==[]
    units=api('/books/'+bid+'/units')['items'];assert all(u['selected'] is None for u in units)
    review=api('/books/'+bid+'/catalog-proposals/review',{'ids':[r['id'] for r in proposals],'action':'accept'})
    terms=api('/books/'+bid+'/terms');assert review['accepted']==len(terms)>0
    result={'passed':True,'model':model,'backend':'codex','input':'self-authored fantasy-ja.epub','initial_catalog_empty':True,'source_units':[u['source_text'] for u in units if u['chapter']==0],'job_done':job['done'],'proposals':proposals,'coverage':covered,'ordinary_noun_false_positives':false_positives,'translation_revisions_created':0,'review':review,'approved_terms':terms}
    (out/'model-discovery-live.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps({'passed':True,'model':model,'proposals':len(proposals),'review':review,'coverage':covered},ensure_ascii=False),flush=True)
finally:
    try:api('/shutdown',{})
    except Exception:pass
    try:p.wait(timeout=10)
    except subprocess.TimeoutExpired:p.terminate()
