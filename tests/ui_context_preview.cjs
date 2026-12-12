// Desktop acceptance for the read-only context planner. All data is synthetic.
const fs=require('node:fs');
const path=require('node:path');
const os=require('node:os');
const assert=require('node:assert/strict');
const {_electron:electron}=require('playwright-core');
const root=path.resolve(__dirname,'..');
const dir=fs.mkdtempSync(path.join(os.tmpdir(),'workshop-preview-'));
const input=path.join(dir,'雪夜の手紙.txt');
fs.writeFileSync(input,[
 '第一章　雪夜の手紙','「ルナさん、星霧の都へ帰るの？」','「ううん、明日の朝までここにいるよ」',
 'とルナは答えた。','白い塔の鐘が二度鳴った。窓の外には薄い雪が舞っていた。',
 '「この手紙、もう読んだ？」','「まだだよ。誰から？」','少年は封筒を机に置いた。銀の封蝋が月明かりを映した。',
 '「夜明け前に、古い橋のところで待っていて」','ルナは青い外套を手に取った。',
 '少年は扉を押し開けた。積もった雪の下で石畳が光っていた。','街灯の炎が揺れた。',
 '「これが最後の約束だよ」','彼女は小さくうなずいた。','薄暗い廊下の奥で誰かが走り出した。',
 '「待って！」','「大丈夫。道は覚えているよ」','と少年は笑った。','橋の向こうには森が広がっていた。',
 '「今度こそ会えるといいね」','◆◆◆','その頃、塔の上では朝を告げる鐘が鳴り始めていた。',
 '第二章　花のしおり','旅人は小さな宿で目を覚ました。'
].join('\r\n'),'utf8');

async function run(){
 const app=await electron.launch({
  executablePath:process.env.EPUB_TEST_ELECTRON||path.join(root,'.runtime/electron/electron.exe'),
  args:[root,'--disable-backgrounding-occluded-windows','--disable-renderer-backgrounding'],
  cwd:root,env:{...process.env,EPUB_DATA_DIR:dir,EPUB_TEST_IMPORT:input},timeout:30000
 });
 try{
  const p=await app.firstWindow();
  p.setDefaultTimeout(12000);
  const errors=[];
  p.on('pageerror',e=>errors.push(e.message));
  const button=name=>p.getByRole('button',{name,exact:true}).first();
  const click=name=>button(name).click();
  const modal=p.getByRole('dialog',{name:'上下文預覽'});
  const point=async()=>await modal.locator('.wp-nav b').innerText();
  const ready=async()=>await modal.locator('.wp-copy').waitFor();
  const shot=async file=>{
   await ready();
   assert(await modal.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
   await p.screenshot({path:path.join(dir,file+'.png')});
  };
  const resize=async(width,height)=>app.evaluate(({BrowserWindow},[w,h])=>{
   const target=BrowserWindow.getAllWindows()[0];
   target.unmaximize();target.setSize(w,h);
  },[width,height]);
  await app.evaluate(({BrowserWindow,screen})=>{
   const w=BrowserWindow.getAllWindows()[0];
   w.webContents.setBackgroundThrottling(false);
   w.setPosition(Math.min(...screen.getAllDisplays().map(d=>d.bounds.x))-2500,0);
  });
  for(const label of ['匯入 EPUB 或 TXT','選擇 EPUB 或 TXT（可多選）','建立系列工作專案（1 本）',
                       '開啟系列','開啟工作區','上下文預覽','下一段'])await click(label);
  const anchor=await point();
  assert.match(anchor,/第 2 \/ 22 段/);
  const cards=modal.locator('article.wp-passage');
  assert(!(await cards.first().innerText()).includes('可能回答'));
  assert((await cards.nth(1).innerText()).includes('可能回答'));
  assert((await cards.nth(2).innerText()).includes('說話者候選 · ルナ'));
  await shot('initial');
  await click('下一窗');assert.notEqual(await point(),anchor);
  await click('上一窗');assert.equal(await point(),anchor);
  await click('回到游標');assert.match(await point(),/第 1 \/ 22 段/);
  await click('下一段');
  const stages=['長篇理解','審核','複查','局部修正','初譯'];
  for(const name of stages){
   await click(name);await ready();
   assert.equal(await point(),anchor);
   if(name==='長篇理解'){
    await modal.getByText('容量與保留量',{exact:true}).click();
    await shot('long');
   }
  }
  await resize(760,720);await p.waitForFunction(()=>innerWidth<=760);await shot('narrow');
  await p.keyboard.press('Escape');await modal.waitFor({state:'detached'});
  await resize(1260,870);
  await p.locator('.chapter-tree button').filter({hasText:'ルナさん'}).first().click();
  const editor=p.getByRole('textbox',{name:'譯文編輯'});
  await p.waitForFunction(()=>document.querySelector('textarea[aria-label="譯文編輯"]')?.value.includes('ルナさん'));
  await editor.focus();await p.keyboard.press('Control+Home');await p.keyboard.insertText('測試');
  assert(await button('上下文預覽').isDisabled());
  await click('保存人工稿');await click('確認目前譯稿並定案');
  await p.getByText('已記錄此版本的人工確認',{exact:false}).first().waitFor();
  await click('上下文預覽');
  for(const name of stages){
   await click(name);await ready();
   await modal.getByText('已人工定案，僅供檢視',{exact:true}).waitFor();
   assert.equal(await modal.locator('.wp-ok').count(),0);
  }
  await click('關閉上下文預覽');
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({stages,anchor,dir,protected:true,errors}));
 }finally{await app.close();}
}
run().catch(e=>{console.error(e);process.exitCode=1;});
