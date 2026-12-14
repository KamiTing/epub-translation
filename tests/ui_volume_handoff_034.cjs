// Release smoke. Two local-only chapters in a disposable Electron profile.
const assert=require('node:assert/strict');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const {execFileSync}=require('node:child_process');
const {_electron:electron}=require('playwright-core');
const root=process.env.EPUB_APP_ROOT||path.resolve(__dirname,'..');
const dir=fs.mkdtempSync(path.join(os.tmpdir(),'workshop-handoff-034-'));
const env={...process.env,EPUB_DATA_DIR:dir,PYTHONUTF8:'1',PYTHONDONTWRITEBYTECODE:'1'};
console.log('Isolated library',dir);
const seed=String.raw`
import sys,json
sys.path[:0]=['tests','core']
import server,book_pipeline as flow
from test_model_roles import sample,TRAD
from test_volume_handoff import split
s=server.store
bid=s.import_book(sample(TRAD,'森林裡有一座小小的木屋。'),'zh-Hans','source')
split(s,bid,1)
profiles=dict(translation=dict(backend='convert',model=''),understanding={},audit={},
              chapter_languages={'0':'zh-Hant','1':'zh-Hant'})
rid=flow.create(s,bid,profiles,[0,1])
def first(run,row,profiles):
    flow.action(s,rid,'pause_volume',before=1)
    return server.pipeline_execute(run,row,profiles)
flow.launch(s,rid,profiles,first)
flow.RUNTIME[rid]['thread'].join(10)
status=flow.snapshot(s,bid)[0]
assert status['state']=='paused' and [r['stage'] for r in status['chapters']]==['done','translate'],status
print(json.dumps([bid,rid,status['chapters'][0]['job'],server.BUILD['build_id']]))
s.db.close()
`;
const [bid,rid,firstJob,build]=JSON.parse(execFileSync(path.join(root,'.runtime/python/Scripts/python.exe'),
 ['-B','-c',seed],{env,cwd:root,windowsHide:true,encoding:'utf8'}));
let app,page;
const errors=[];
const shot=key=>page.screenshot({scale:'css',path:path.join(dir,key+'.png')});
const button=name=>page.getByRole('button',{name,exact:true}).first();
const workspace=id=>page.evaluate(id=>{location.hash='/projects/'+id+'/workspace'},id);
const api=(p,b)=>page.evaluate(([p,b])=>window.epub.api(b?'POST':'GET',p,b||undefined),[p,b]);
async function run(){
 app=await electron.launch({executablePath:process.env.EPUB_TEST_ELECTRON||path.join(root,'.runtime/electron/electron.exe'),
  args:[root,'--disable-backgrounding-occluded-windows','--disable-renderer-backgrounding','--window-position=-5100,0'],
  cwd:root,env,timeout:30000});
 await app.evaluate(({app,BrowserWindow,screen})=>{
  const place=w=>{w.setFocusable(false);w.setSkipTaskbar(true);w.webContents.setBackgroundThrottling(false);
   w.setBounds({x:Math.min(...screen.getAllDisplays().map(d=>d.bounds.x))-3000,y:0,width:1230,height:900});};
  app.on('browser-window-created',(_,w)=>place(w));
  BrowserWindow.getAllWindows().forEach(place);
 });
 page=await app.firstWindow();page.setDefaultTimeout(9000);
 page.on('pageerror',e=>errors.push(e.message));
 await page.getByRole('heading',{name:'今天想處理哪一本書？'}).waitFor();

 await workspace(bid);
 const status=page.locator('.work-request-bar .volume-handoff');
 await status.waitFor();
 assert.match(await status.innerText(),/下卷/);
 await status.locator('summary').click();
 assert.match(await status.innerText(),/上卷.*已處理 1／1/);
 assert.match(await status.innerText(),/下卷.*已處理 0／1/);
 await shot('handoff');
 await button('依原設定繼續').click();
 await status.waitFor({state:'detached',timeout:15000});
 const [done]=await api('/books/'+bid+'/pipeline');
 assert.equal(done.id,rid);
 assert.equal(done.state,'completed');
 assert.equal(done.chapters[0].job,firstJob);
 assert.deepEqual(done.handoff.visits.map(v=>v.done),[1,1]);
 assert.equal(done.usage.length,2);
 assert.deepEqual(errors,[]);
 console.log('PASS Electron',build,'one local job per chapter, first job unchanged, both volumes complete');
}
run().catch(async e=>{
 console.error(e,errors);if(page&&!page.isClosed())await shot('failure').catch(()=>{});
 process.exitCode=1;
}).finally(async()=>{if(app)await app.close()});
