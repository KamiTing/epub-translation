"""One real Luna request on an original paragraph; no user book access."""
import io,json,os,pathlib,subprocess,sys,tempfile,time,urllib.request,zipfile,re
ROOT=pathlib.Path(__file__).resolve().parent.parent
data=pathlib.Path(tempfile.mkdtemp(prefix='name-forms-live-',dir=ROOT/'tests/artifacts'))
source='山田春人は名乗った。「ハル、こっち！」とミナが呼んだ。「ハルちゃん、待って」と妹が笑う。村人は彼を「夜の支配者」と呼んだ。'
with zipfile.ZipFile(data/'source.epub','w') as z:
 z.writestr('mimetype','application/epub+zip');z.writestr('META-INF/container.xml','<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="book.opf"/></rootfiles></container>')
 z.writestr('book.opf','<package xmlns="http://www.idpf.org/2007/opf"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>稱呼保真自製測試</dc:title></metadata><manifest><item id="c" href="chapter.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="c"/></spine></package>')
 z.writestr('chapter.xhtml','<html xmlns="http://www.w3.org/1999/xhtml"><body><p>'+source+'</p></body></html>')
p=subprocess.Popen([sys.executable,str(ROOT/'core/server.py')],env=dict(os.environ,EPUB_DATA_DIR=str(data),PYTHONIOENCODING='utf8'),stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,encoding='utf8',creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
info=json.loads(p.stdout.readline());base='http://127.0.0.1:'+str(info['port'])
def api(route,body=None):
 req=urllib.request.Request(base+route,data=json.dumps(body).encode() if body is not None else None,headers={'Authorization':'Bearer '+info['token'],'Content-Type':'application/json'})
 try:
  with urllib.request.urlopen(req,timeout=90) as r:return json.load(r)
 except urllib.error.HTTPError as e:raise RuntimeError(e.read().decode()) from None
try:
 bid=api('/import',{'path':str(data/'source.epub'),'language':'ja','grouping':'source'})['id']
 api(f'/books/{bid}/terms',{'source':'山田春人','target':'山田春人','kind':'人物','aliases':['ハル','ハルちゃん','夜の支配者'],'name_forms':[{'source':'ハル','target':'春','kind':'簡稱'},{'source':'ハルちゃん','target':'小春','kind':'小名'},{'source':'夜の支配者','target':'黑夜的支配者','kind':'稱號'}]})
 models=api('/models',{'backend':'codex'});assert 'gpt-6-luna' in {m['id'] for m in models['models']}
 jid=api('/jobs',{'book':bid,'scope':'book','config':{'backend':'codex','model':'gpt-6-luna','task':'translate'}})['id'];end=time.monotonic()+420
 print(json.dumps({'stage':'name forms translation','model':'gpt-6-luna'}),flush=True)
 while time.monotonic()<end:
  job=next(j for j in api('/jobs') if j['id']==jid)
  if job['state'] not in ('queued','running','paused'):break
  time.sleep(.5)
 assert job['state']=='completed',job
 text=api(f'/books/{bid}/units')['items'][0]['translation']
 checks={'full_name_once':text.count('山田春人')==1,'short_name_preserved':bool(re.search(r'[「『]春[，、,！!]',text)),'nickname_preserved':'小春' in text,'title_preserved':'黑夜的支配者' in text}
 result={'passed':all(checks.values()),'checks':checks,'model':'gpt-6-luna','source':source,'translation':text,'user_book_sent':False,'data':str(data),'usage':api(f'/books/{bid}/model-usage')}
 (ROOT.parent/'name-forms-live-validation.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8');print(json.dumps({'passed':result['passed'],'checks':checks}),flush=True);assert result['passed'],text
finally:
 try:api('/shutdown',{})
 except Exception:pass
 try:p.wait(timeout=10)
 except subprocess.TimeoutExpired:p.terminate()
