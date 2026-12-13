// Off-screen Windows desktop. A synthetic work and a saved, replayed v3 reply.
const fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const assert=require('node:assert/strict');
const {execFileSync}=require('node:child_process');
const {_electron:electron}=require('playwright-core');
const root=path.resolve(__dirname,'..');
const dir=fs.mkdtempSync(path.join(os.tmpdir(),'workshop-c45-'));
console.log(dir);
execFileSync(path.join(root,'.runtime/python/Scripts/python.exe'),['-B','tests/seed_scene_reference.py',dir],
 {cwd:root,env:{...process.env,PYTHONPATH:'core;tests',PYTHONUTF8:'1',EPUB_DATA_DIR:path.join(dir,'fixture')},windowsHide:true});
let app,p;
const errors=[];
const click=name=>p.getByRole('button',{name,exact:true}).first().click();
const field=name=>p.getByLabel(name,{exact:true}).first();
const shot=async(name,where)=>{
 await where.scrollIntoViewIfNeeded();
 assert(await where.evaluate(el=>el.scrollWidth<=el.clientWidth+2));
 await p.screenshot({scale:'css',path:path.join(dir,name+'.png')});
};
async function run(){
 app=await electron.launch({executablePath:path.join(root,'.runtime/electron/electron.exe'),cwd:root,
   args:[root,'--disable-backgrounding-occluded-windows','--disable-renderer-backgrounding'],
   env:{...process.env,EPUB_DATA_DIR:dir},timeout:30000});
 p=await app.firstWindow();
 p.on('pageerror',e=>errors.push(e.message));
 p.setDefaultTimeout(7500);
 await app.evaluate(({BrowserWindow,screen})=>{
   const w=BrowserWindow.getAllWindows()[0];
   w.webContents.setBackgroundThrottling(false);w.unmaximize();
   w.setBounds({x:Math.min(...screen.getAllDisplays().map(d=>d.bounds.x))-2600,y:0,width:1320,height:905});
 });
 await click('繼續編輯');
 await click('上下文預覽');
 const area=p.locator('.wp-refs');
 await area.waitFor();
 if(!(await area.innerText()).includes('月島光走到星砂塔前'))await click('下一段');
 await area.getByText('月島光走到星砂塔前。',{exact:true}).waitFor();
 assert.match(await area.innerText(),/日中譯例/);
 assert.match(await area.innerText(),/月島ひかりは星砂の塔に着いた/);
 await shot('01-examples',area);
 for(const mode of ['terms','off','examples']){
  await field('本書的前卷參考').selectOption(mode);
  await p.waitForFunction(m=>document.querySelector('.wp-refs select')?.value===m&&
    (!!document.querySelector('.wp-refs .wp-evidence')===(m==='examples'))&&
    !document.querySelector('.wp-refs select').disabled,mode);
 }
 await click('長篇理解');
 await area.getByText('月島光走到星砂塔前。',{exact:true}).waitFor();
 await click('審核');
 await area.waitFor({state:'detached'});
 await click('關閉上下文預覽');
 await field('翻譯處理方式').selectOption('check');
 const history=p.locator('.scene-history').first();
 await history.locator('summary').click();
 await field('篩選證據').selectOption('questions');
 assert.equal(await history.locator('article').count(),1);
 assert.match(await history.innerText(),/動機尚不明/);
 assert.match(await history.locator('.counter').innerText(),/月を見上げた/);
 await shot('02-counter',history);
 await click('重新核對／調整範圍');
 await field('核對方式').selectOption('combined');
 const plan=p.locator('.scene-plan');
 await plan.locator('summary').click();
 assert.match(await plan.innerText(),/場景 1/);
 await shot('03-scenes',plan);
 await app.evaluate(({BrowserWindow})=>BrowserWindow.getAllWindows()[0].setSize(990,760));
 await shot('04-compact',history);
 await history.locator('.counter button').click();
 const marked=p.locator('mark.scene-highlight');
 await marked.waitFor();
 assert.equal(await marked.innerText(),'月を見上げた');
 await shot('05-return',marked);
 await click('↶ 回到證據');
 await marked.waitFor({state:'detached'});
 assert.equal(await field('篩選證據').inputValue(),'questions');
 assert.deepEqual(errors,[]);
 console.log('C04 coverage, support and counter-proof, navigation, C05 grants and three modes PASS');
}
run().catch(async error=>{
 console.error(error);
 if(p){
  console.error(await p.locator('.chapter-review-panel [role=status],.chapter-review-panel [role=alert],.wp-refs [role=alert]').allTextContents());
  console.error((await p.locator('body').innerText().catch(()=>'' )).slice(-1100));
  await p.screenshot({scale:'css',path:path.join(dir,'failed.png')}).catch(()=>{});
 }
 process.exitCode=1;
}).finally(async()=>{if(app)await app.close();});
