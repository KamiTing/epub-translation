// Desktop test. Use an isolated library and never start inference.
const fs=require('node:fs');
const path=require('node:path');
const os=require('node:os');
const assert=require('node:assert/strict');
const {execFileSync}=require('node:child_process');
const {_electron:electron}=require('playwright-core');
const root=path.resolve(__dirname,'..');
const dir=fs.mkdtempSync(path.join(os.tmpdir(),'workshop-ruby-'));
const input=process.argv[2]?path.resolve(process.argv[2]):path.join(dir,'雪夜.epub');
if(!process.argv[2]){
 execFileSync(path.join(root,'.runtime/python/Scripts/python.exe'),
   ['-B',path.join(__dirname,'test_inline_groups.py'),'--fixture',input],{cwd:root,windowsHide:true});
}
async function run(){
 const app=await electron.launch({
  executablePath:process.env.EPUB_TEST_ELECTRON||path.join(root,'.runtime/electron/electron.exe'),
  args:[root,'--disable-backgrounding-occluded-windows','--disable-renderer-backgrounding'],
  cwd:root,env:{...process.env,EPUB_DATA_DIR:dir,EPUB_TEST_IMPORT:input},timeout:30000
 });
 try{
  const p=await app.firstWindow();
  p.setDefaultTimeout(28000);
  const errors=[];
  p.on('pageerror',e=>errors.push(e.message));
  const button=name=>p.getByRole('button',{name,exact:true}).first();
  const click=name=>button(name).click();
  const modal=p.getByRole('dialog',{name:'上下文預覽'});
  const ready=async()=>modal.locator('.wp-copy').waitFor();
  const shot=async file=>{
   assert(await modal.evaluate(el=>[el,...el.querySelectorAll('.wp-copy,.wp-ruby')].every(
    e=>e.scrollWidth<=e.clientWidth+1)));
   await p.screenshot({path:path.join(dir,file+'.png')});
  };
  await app.evaluate(({BrowserWindow,screen})=>{
   const w=BrowserWindow.getAllWindows()[0];
   w.webContents.setBackgroundThrottling(false);
   w.unmaximize();
   w.setBounds({x:Math.min(...screen.getAllDisplays().map(d=>d.bounds.x))-2500,y:0,width:1320,height:950});
  });
  try{
   for(const label of ['匯入 EPUB 或 TXT','選擇 EPUB 或 TXT（可多選）','建立系列工作專案（1 本）',
                        '開啟系列','開啟工作區','上下文預覽'])await click(label);
   await ready();
   const notes=modal.locator('.wp-ruby');
   for(let i=0;i<20&&!await notes.count()&&await button('下一窗').isEnabled();i++){
    const current=await modal.locator('.wp-nav b').innerText();
    await click('下一窗');
    await p.waitForFunction(prev=>{
     const n=document.querySelector('.wp-dialog .wp-nav b');
     return n&&n.innerText!==prev;
    },current);
    await ready();
   }
   const note=notes.first();
   await note.waitFor({timeout:4000});
   assert.equal(await note.evaluate(el=>el.open),false);
   await note.locator('summary').click();
   await note.locator('div').first().waitFor();
   const ruby=await note.innerText();
   assert.match(ruby,/原稿讀音/);
   assert.doesNotMatch(await modal.innerText(),/\[\[[a-f0-9]{8}:|<rt\b|<rp\b/);
   if(!process.argv[2]){
    assert.match(ruby,/王都.*ルミナ/);
    assert.match(ruby,/特殊讀法/);
    assert.equal(await modal.locator('.wp-passage p').first().innerText(),'「王都へ帰ろう？」');
   }
   await note.evaluate(el=>el.scrollIntoView({block:'center'}));
   await shot('readings');
   await app.evaluate(({BrowserWindow})=>BrowserWindow.getAllWindows()[0].setSize(760,780));
   await p.waitForFunction(()=>innerWidth<=760);
   await note.evaluate(el=>el.scrollIntoView({block:'center'}));
   await shot('compact');
   await note.locator('summary').click();
   assert.equal(await note.evaluate(el=>el.open),false);
   await p.keyboard.press('Escape');
   await modal.waitFor({state:'detached'});
   assert.deepEqual(errors,[]);
   console.log(JSON.stringify({dir,passed:true}));
  }catch(error){
   await p.screenshot({path:path.join(dir,'failure.png')});
   console.error('Test screenshots',dir);
   throw error;
  }
 }finally{await app.close();}
}
run().catch(e=>{console.error(e);process.exitCode=1;});
