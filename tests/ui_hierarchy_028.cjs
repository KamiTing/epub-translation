// Windows Electron. Seed two synthetic TWBook works, then use only visible controls.
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const {execFileSync}=require('node:child_process');
const {_electron:electron}=require('playwright-core');
const root=path.resolve(__dirname,'..');
const dir=fs.mkdtempSync(path.join(os.tmpdir(),'workshop-028-'));
console.log('Synthetic library',dir);
execFileSync(path.join(root,'.runtime/python/Scripts/python.exe'),['-B','-c',String.raw`
import sys
from pathlib import Path
sys.path[:0]=['tests','core']
import test_hierarchy as t
from series_workshop import Workshop
from store import Store
c=t.fixtures.SourceFixture()
c.root=Path(sys.argv[1])/'synthetic'
c.root.mkdir()
c.s=Store(sys.argv[1]);c.w=Workshop(c.s);c.sid='new'
for i in (1,2):
    book=t.publish(c,i)
    import project_state
    project_state.save(c.s,book,'setup',dict(version=0,data={'language_overrides':{str(k):'zh-Hans' for k in range(4)}}))
c.s.db.close()
`,dir],{cwd:root,env:{...process.env,EPUB_DATA_DIR:path.join(dir,'seed'),PYTHONUTF8:'1'},windowsHide:true});

let app,page;
const errors=[];
const button=name=>page.getByRole('button',{name,exact:true}).first();
const label=name=>page.getByLabel(name,{exact:true}).first();
const text=t=>page.getByText(t,{exact:true}).first();
const snap=key=>page.screenshot({path:path.join(dir,key+'.png')});
const box=()=>page.locator('dialog[open]');
const tree=()=>page.locator('.chapter-tree');
async function resize(width){
 await app.evaluate(({BrowserWindow,screen},w)=>{
  const win=BrowserWindow.getAllWindows()[0];win.webContents.setBackgroundThrottling(false);win.unmaximize();
  win.setBounds({x:Math.min(...screen.getAllDisplays().map(d=>d.bounds.x))-3000,y:0,width:w,height:900});
 },width);
}
async function open(){
 app=await electron.launch({executablePath:path.join(root,'.runtime/electron/electron.exe'),cwd:root,
  args:[root,'--disable-backgrounding-occluded-windows','--disable-renderer-backgrounding'],
  env:{...process.env,EPUB_DATA_DIR:dir},timeout:30000});
 page=await app.firstWindow();
 page.setDefaultTimeout(11000);
 page.on('pageerror',e=>errors.push(e.message));
 await resize(1340);
 await button('開啟書庫').click();
}
async function quit(){
 const closed=page.waitForEvent('close');
 await app.evaluate(({BrowserWindow})=>BrowserWindow.getAllWindows()[0].close());
 await closed;await app.close();app=null;
}
async function fits(css){
 const result=await page.locator(css).first().evaluate(el=>el.scrollWidth-el.clientWidth);
 assert(result<=2,css+' horizontal overflow '+result);
}
async function dialogue(){
 await button('預覽影響').click();await page.locator('.volume-impact').waitFor();
}
async function save(){
 await button('儲存分卷').click();await box().waitFor({state:'hidden'});
}
async function run(){
 await open();
 await button('展開系列與卷').or(page.locator('.tree-toggle')).first().click();
 await page.locator('.tree-link').first().waitFor();
 assert.equal(await page.locator('.tree-link').count(),2);
 await snap('shelf');
 await button('選取翻譯範圍').click();
 await label('選取整個系列').check();
 await page.getByText(/2 個工作檔 · 20 段 · 16 區塊/).waitFor();
 await snap('range');
 await button('清除勾選').click();
 await box().locator('.hier-heading button[aria-label^="顯示段落"]').first().click();
 await label('第 1 章第 3 段').check();
 await page.getByText(/1 個工作檔 · 1 段 · 1 區塊/).waitFor();
 await button('套用範圍').click();
 await button('開始本機整理 1 段').waitFor();
 await tree().getByText(/小雅在图书馆/).first().click();
 await page.locator('.part-locator').filter({hasText:'章內第 3 段'}).waitFor();
 await snap('one');
 await button('開始本機整理 1 段').click();
 await page.getByText(/最近一次自動流程.*已完成/).first().waitFor();
 await tree().getByText('局部已保存',{exact:false}).first().waitFor();
 await page.locator('.part-locator').filter({hasText:'圖書館'}).waitFor();
 await tree().getByText('初譯 1／4 段',{exact:true}).waitFor();
 await button('無需重跑').waitFor();
 assert(await button('無需重跑').isDisabled());
 await text('本段已保存').waitFor();
 await page.getByText(/原文底稿 · 待同區塊補齊/).waitFor();
 await snap('partial');
 console.log('One original paragraph saved through offline pipeline and no-op disabled PASS');
 await button('管理分卷').click();
 await label('新卷起始章節').selectOption({index:2});await button('從這章分卷').click();
 await label('卷名 1').fill('風鈴之城');await label('卷名 2').fill('王都');
 await dialogue();await page.getByText('移動 2 章',{exact:true}).waitFor();await save();
 await tree().locator('.tree-volume-title').filter({hasText:'王都'}).waitFor();
 await button('管理分卷').click();
 await label('要移動的章節').selectOption('0');await label('移到哪一卷').selectOption('1');
 await button('移動章節').click();await dialogue();
 await text('移動 1 章').waitFor();await snap('impact');await save();
 await button('管理分卷').click();await button('還原上次變更').click();
 await text('還原上次分卷').waitFor();await save();
 await button('卷內設定').click();
 await page.getByLabel('翻譯指引').fill('只在本卷使用宮廷敬稱。');
 await button('儲存本卷設定').click();await box().waitFor({state:'hidden'});
 await button('卷內設定').click();
 await page.getByText(/目前生效 2 章/).waitFor();await button('取消').click();
 await tree().locator('.tree-volume-title').filter({hasText:'王都'}).click();
 await tree().locator('.tree-volume-title[aria-expanded=false]').filter({hasText:'王都'}).waitFor();
 await snap('tree');
 await button('重選範圍').click();await label('整章 第1卷 序章').check();
 await box().locator('.hier-heading button[aria-label^="顯示段落"]').first().click();
 await label('第 1 章第 3 段').uncheck();
 await page.getByText(/1 個工作檔 · 3 段 · 2 區塊/).waitFor();
 await resize(780);await fits('.hier-dialog');await fits('.hier-scroll');await snap('narrow');
 await resize(1340);await button('取消').click();
 console.log('Split, move, impact, undo, scoped note and narrow dialog PASS');
 await quit();await open();
 await page.locator('.tree-link').first().waitFor();
 await page.locator('.tree-shelf-card .book-card').first().click();
 await button('開啟工作區').click();
 await tree().locator('.tree-volume-title[aria-expanded=false]').filter({hasText:'王都'}).waitFor();
 await tree().locator('.tree-unit.selected').filter({hasText:'小雅'}).waitFor();
 await page.locator('.part-locator').filter({hasText:'圖書館'}).waitFor();
 await tree().locator('.tree-volume-title').filter({hasText:'風鈴之城'}).click();
 await button('定位目前章節').click();
 await tree().locator('.tree-unit.selected').filter({hasText:'小雅'}).waitFor();
 await button('重選範圍').click();await label('選取整個系列').check();
 await page.getByText(/2 個工作檔 · 20 段 · 16 區塊/).waitFor();await button('套用範圍').click();
 await page.locator('summary').filter({hasText:'系列範圍'}).click();
 await button('切換工作檔').click();
 await tree().getByText(/第2卷 序章/).first().waitFor();
 await page.locator('.hier-preview').filter({hasText:'已選 10 段'}).waitFor();
 await fits('.workspace-navigation');await snap('other');
 assert.deepEqual(errors,[]);
 console.log('Restart, original selection, collapsed volumes and cross-work handoff PASS');
 await quit();
}
run().catch(async e=>{
 console.error(e,errors);
 if(page&&!page.isClosed()){
  console.error((await page.locator('body').innerText().catch(()=>'' )).slice(-1050));
  await snap('error').catch(()=>{});
 }
 process.exitCode=1;
}).finally(async()=>{
 if(app){
  await app.evaluate(({BrowserWindow})=>{for(const w of BrowserWindow.getAllWindows())w.destroy();}).catch(()=>{});
  await app.close().catch(()=>{});
 }
});
