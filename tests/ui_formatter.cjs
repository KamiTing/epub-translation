/* Off-screen desktop acceptance. By default, all input and the entire library are synthetic. */
const { _electron:electron }=require('playwright-core');
const assert=require('node:assert/strict');
const path=require('node:path'), fs=require('node:fs'), os=require('node:os');
const root=path.resolve(__dirname,'..');
const dir=fs.mkdtempSync(path.join(os.tmpdir(),'workshop-format-'));
const sample=process.argv[2];
const input=sample?path.resolve(sample):path.join(dir,'星霧の都.txt');
const source=['第一章 星霧の都','臺版 轉自 星光小組','錄入：海月',
  ...Array.from({length:30},(_,n)=>'    雪夜，少年走進森林深處，聽見了第'+(n+1)+'聲鐘響。'),'＊　＊　＊','    山谷回到寂靜。'];
if(!sample)fs.writeFileSync(input,source.join('\r\n\r\n'),'utf8');
assert(fs.statSync(input).isFile()&&/\.(txt|epub)$/i.test(input));
async function run(){
 const app=await electron.launch({
  executablePath:process.env.EPUB_TEST_ELECTRON||path.join(root,'.runtime/electron/electron.exe'),
  args:[root,'--disable-backgrounding-occluded-windows','--disable-renderer-backgrounding'],
  cwd:root,env:{...process.env,EPUB_DATA_DIR:dir,EPUB_TEST_IMPORT:input},timeout:30000
 });
 try{
  const p=await app.firstWindow();
  p.setDefaultTimeout(sample?75000:15000);
  const errors=[];
  p.on('pageerror',e=>errors.push(e.message));
  await app.evaluate(({BrowserWindow,screen})=>{
   const w=BrowserWindow.getAllWindows()[0];
   w.webContents.setBackgroundThrottling(false);
   w.unmaximize();w.setSize(1240,860);
   w.setPosition(Math.min(...screen.getAllDisplays().map(d=>d.bounds.x))-2800,0);
  });
  const click=name=>p.getByRole('button',{name,exact:true}).first().click();
  const modal=p.getByRole('dialog',{name:'清理前後對照'});
  const summary=p.locator('.fmt-summary p');
  const shot=async name=>{
    await modal.waitFor();
    const overflow=await modal.evaluate(el=>[el,...el.querySelectorAll('.fmt-pane,.fmt-pair,.fmt-items,footer')].some(n=>n.scrollWidth>n.clientWidth+2));
    assert(!overflow,'dialog clipped');
    await modal.screenshot({path:path.join(dir,name+'.png')});
  };
  await click('匯入 EPUB 或 TXT');await click('選擇 EPUB 或 TXT（可多選）');
  await click('查看清理對照');
  const baseline=await summary.innerText();
  const candidates=modal.locator('.fmt-items button');
  const size=await candidates.count();
  assert(size>0);
  if(size>1)await candidates.nth(1).click();
  await shot('groups');
  await click('保留這組');await click('取消');
  assert.equal(await summary.innerText(),baseline);
  await click('查看清理對照');
  if(size>1)await candidates.nth(1).click();
  await click('保留這組');await click('套用到預覽');
  assert.notEqual(await summary.innerText(),baseline);
  await click('檢查整理預覽');
  const result=p.locator('.workshop-review [role="status"]').filter({hasText:'不計空白行'}).first();
  const restored=await result.innerText();
  await click('查看清理對照');
  await click('恢復自動設定');await click('換行與縮排');
  const spacing=modal.getByRole('checkbox',{name:'整理多餘換行與縮排'});
  const left=modal.locator('.fmt-pair').first().locator('pre').first();
  const right=modal.locator('.fmt-pair').first().locator('pre').last();
  assert.notEqual(await left.textContent(),await right.textContent());
  await shot('spacing');
  await spacing.uncheck();assert.equal(await left.textContent(),await right.textContent());
  await spacing.check();
  await app.evaluate(({BrowserWindow})=>BrowserWindow.getAllWindows()[0].setSize(960,710));
  await shot('narrow');
  await click('套用到預覽');
  assert.equal(await summary.innerText(),baseline);
  await click('檢查整理預覽');
  const cleaned=await result.innerText();
  assert.notEqual(cleaned,restored);
  await click('建立系列工作專案（1 本）');await click('開啟系列');await click('整理與匯出');
  await p.locator('.fmt-summary').waitFor();
  assert.equal(await summary.innerText(),baseline);
  await click('查看清理對照');await p.keyboard.press('Escape');await modal.waitFor({state:'hidden'});
  if(!sample){
   await click('建立原文整理版');
   await p.getByRole('button',{name:'另存整理 TXT（UTF-8）'}).waitFor();
   assert.equal(fs.readFileSync(input,'utf8'),source.join('\r\n\r\n'));
  }
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({baseline,groups:size,restored,cleaned,errors,dir,preview:true,publish:true}));
 }finally{await app.close()}
}
run().catch(e=>{console.error(e.message.slice(0,480));process.exitCode=1});
