// Disposable, offscreen desktop. Only the synthetic model boundary is replaced.
const assert=require('node:assert/strict');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const {execFileSync}=require('node:child_process');
const {_electron:electron}=require('playwright-core');
const root=process.env.EPUB_APP_ROOT||path.resolve(__dirname,'..');
const dir=fs.mkdtempSync(path.join(os.tmpdir(),'workshop-modes-036-'));
const env={...process.env,EPUB_DATA_DIR:dir,PYTHONUTF8:'1',PYTHONDONTWRITEBYTECODE:'1'};
console.log('Isolated library',dir);
const seed=String.raw`
import sys,json
sys.path[:0]=['tests','core']
import os,test_workflow_036 as t
t.server.store.db.close()
q=t.Modes('test_twelve')
q.initialize=lambda _:t.fixture.Delivery.initialize(q,os.environ['EPUB_DATA_DIR'])
try:
 q.setUp()
 first=q.run_queue()
 assert first['state']=='completed_with_warnings',first.get('error')
 with q.store.db:q.store.db.execute("UPDATE book_pipelines SET state='paused' WHERE id=?",(first['id'],))
 print(json.dumps([q.bid,first['id'],len(first['usage']),t.server.BUILD['build_id']]))
finally:
 q.doCleanups()
`;
const [bid,rid,jobs,build]=JSON.parse(execFileSync(path.join(root,'.runtime/python/Scripts/python.exe'),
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
 await button('變更審查方式').click();
 const dialog=page.getByRole('dialog',{name:'變更審查方式'});
 await dialog.getByRole('button',{name:/由我確認/}).click();
 await dialog.getByLabel('人工確認範圍').selectOption('all');
 await button('預覽變更影響').click();
 await dialog.getByText(/待親閱 10 段/).first().waitFor();
 await button('儲存審查方式').click();
 await dialog.waitFor({state:'hidden'});
 const view=page.locator('.personal-review');
 await view.getByText('待親閱 10 段',{exact:true}).waitFor();
 await view.getByText('其中 1 段待處理',{exact:true}).waitFor();
 await button('前往首個可確認段落').click();
 await button('對照建議與證據').click();
 const evidence=page.getByRole('dialog',{name:'本段建議與證據'});
 await evidence.locator('.audit-decision').last().waitFor();
 assert.equal(await evidence.locator('.audit-decision').count(),2);
 await button('關閉本段對照').click();
 await button('保留待判').click();
 await view.getByText('其中 2 段待處理',{exact:true}).waitFor();
 await button('確認並前往下一段').click();
 await view.getByText('已定案 3 / 12',{exact:true}).waitFor();
 await button('駁回建議').click();
 await view.getByLabel('駁回理由').fill('待查稱呼');
 await button('駁回並保留現稿').click();
 await view.getByText('其中 3 段待處理',{exact:true}).waitFor();
 const selected=page.locator('.editor-top b').first();
 await page.waitForFunction(()=>document.querySelector('.editor-top b')?.innerText==='區塊 5');
 const here=await selected.innerText();
 const [prior]=await api('/books/'+bid+'/pipeline');
 const expected=prior.personal.pending.find(p=>p.ordinal===4).unit;
 await page.waitForFunction(async ({bid,expected})=>{
  const session=await window.epub.api('GET','/books/'+bid+'/session/workspace');
  return session.data?.unit===expected;
 },{bid,expected});
 assert.equal((await api('/books/'+bid+'/session/workspace')).data.unit,expected);
 await page.reload();
 await view.getByText('已定案 3 / 12',{exact:true}).waitFor();
 assert.equal(await selected.innerText(),here);
 const [done]=await api('/books/'+bid+'/pipeline');
 assert.equal(done.id,rid);assert.equal(done.state,'paused');
 assert.equal(done.personal.remaining,9);
 assert.equal(done.usage.length,jobs);
 assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
 assert.deepEqual(errors,[]);
 console.log('PASS Electron',build,'10 to 9 pending, 3 confirmed, 3 held, same editor position after reload, no extra model jobs');
}
run().catch(async e=>{
 console.error(e,errors);if(page&&!page.isClosed()){
  console.error((await page.locator('body').innerText()).slice(-450));
  await shot('failure').catch(()=>{});
 }
 process.exitCode=1;
}).finally(async()=>{
 if(app)await app.close();
 if(!process.exitCode&&path.dirname(dir)===path.resolve(os.tmpdir())&&path.basename(dir).startsWith('workshop-modes-036-'))
  fs.rmSync(dir,{recursive:true,force:true,maxRetries:4,retryDelay:250});
});
