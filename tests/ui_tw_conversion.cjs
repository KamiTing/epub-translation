// Disposable, offscreen desktop. No model or external account required.
const assert=require('node:assert/strict');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const {execFileSync}=require('node:child_process');
const {_electron:electron}=require('playwright-core');
const root=process.env.EPUB_APP_ROOT||path.resolve(__dirname,'..');
const dir=fs.mkdtempSync(path.join(os.tmpdir(),'workshop-tw-037-'));
const env={...process.env,EPUB_DATA_DIR:dir,PYTHONUTF8:'1',PYTHONDONTWRITEBYTECODE:'1'};
console.log('Isolated library',dir);
const seed=String.raw`
import sys,json
sys.path[:0]=['tests','core']
from test_model_roles import JA,sample,server
print(json.dumps([server.store.import_book(sample(JA,JA),'ja','source')]))
server.store.db.close()
`;
const [bid]=JSON.parse(execFileSync(path.join(root,'.runtime/python/Scripts/python.exe'),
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

 const setup=()=>page.evaluate(id=>{location.hash='/projects/'+id+'/setup/2'},bid);
 await setup();
 const select=page.getByLabel('初譯的繁中轉換');
 await select.waitFor();
 assert.equal(await select.inputValue(),'taiwan_phrases');
 await select.selectOption('breeze');
 await button('儲存設定').click();
 await select.waitFor({state:'detached'});
 await setup();
 await select.waitFor();
 assert.equal(await select.inputValue(),'breeze');
 assert.deepEqual(errors,[]);
 console.log('正式桌面設定保存及重開確認成功');
}
run().catch(e=>{console.error(e);process.exitCode=1;}).finally(async()=>{
 if(app)await app.close();
 if(path.dirname(dir)===path.resolve(os.tmpdir())&&path.basename(dir).startsWith('workshop-tw-037-'))
  fs.rmSync(dir,{recursive:true,force:true,maxRetries:4,retryDelay:250});
});
