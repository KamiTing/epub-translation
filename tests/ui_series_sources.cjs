// Windows desktop acceptance. Fixed synthetic files, isolated library, no model access.
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict');
const {execFileSync}=require('node:child_process');
const {_electron:electron}=require('playwright-core');
const root=path.resolve(__dirname,'..');
const dir=fs.mkdtempSync(path.join(os.tmpdir(),'workshop-c01-'));
const input=path.join(dir,'input');
fs.mkdirSync(input);
const txt=path.join(input,'星砂_正確.txt'),jp=path.join(input,'星砂 - 01.epub'),art=path.join(input,'彩頁 - 01.epub');
execFileSync(path.join(root,'.runtime/python/Scripts/python.exe'),['-B','-c',`
import sys
from pathlib import Path
sys.path[:0]=['tests','core']
from test_series_sources import TXT,BODY,book,fixture
Path(sys.argv[1]).write_bytes(TXT.replace('晨星塔的守門人帶著星砂來了。','晨星塔的守門人帶著星砂來了。'*17+'𠮷野').encode('utf8'))
Path(sys.argv[2]).write_bytes(book(BODY))
Path(sys.argv[3]).write_bytes(fixture())
`,txt,jp,art],{cwd:root,env:{...process.env,EPUB_DATA_DIR:path.join(dir,'fixture-env')},windowsHide:true});
const errors=[];
let app,page;
const button=name=>page.getByRole('button',{name,exact:true}).first();
const field=name=>page.getByLabel(name,{exact:true}).first();
const text=name=>page.getByText(name,{exact:true}).first();
const shot=name=>page.screenshot({path:path.join(dir,name+'.png')});
const call=route=>page.evaluate(p=>window.epub.api('GET',p),route);
const fit=async()=>{
 const overflow=await page.evaluate(()=>document.documentElement.scrollWidth-document.documentElement.clientWidth);
 assert(overflow<=2,'horizontal overflow '+overflow);
};
async function opener(){
 app=await electron.launch({executablePath:path.join(root,'.runtime/electron/electron.exe'),cwd:root,
   args:[root,'--disable-backgrounding-occluded-windows','--disable-renderer-backgrounding'],
   env:{...process.env,EPUB_DATA_DIR:dir,EPUB_TEST_IMPORT:txt},timeout:30000});
 page=await app.firstWindow();
 page.on('pageerror',e=>errors.push(e.message));
 page.on('dialog',dialog=>dialog.accept());
 page.setDefaultTimeout(10000);
 await app.evaluate(({BrowserWindow,screen})=>{
  const w=BrowserWindow.getAllWindows()[0];
  w.webContents.setBackgroundThrottling(false);w.unmaximize();
  w.setBounds({x:Math.min(...screen.getAllDisplays().map(d=>d.bounds.x))-2700,y:0,width:1330,height:960});
 });
 await page.getByRole('heading',{name:'今天想處理哪一本書？'}).waitFor();
}
async function close(){
 const closed=page.waitForEvent('close');
 await app.evaluate(({BrowserWindow})=>BrowserWindow.getAllWindows()[0].close());
 await closed;await app.close();app=null;
}
async function choose(file){
 await app.evaluate(({app},file)=>{process.env.EPUB_TEST_IMPORT=file;},file);
 await button('加入檔案').click();
 await button('儲存來源').waitFor();
}
async function selectBlock(name,n=1){
 const select=field(name+'段落');
 await select.locator('option').nth(n).waitFor({state:'attached'});
 await select.selectOption({index:n});
}
async function tab(name){
 await page.locator('.src-tabs').getByRole('button',{name:new RegExp(name)}).click();
}
async function openSeries(){
 await button('開啟書庫').click();
 await page.locator('.workshop-series-shelf button').filter({hasText:'星砂實驗'}).click();
 await button('來源與對照').click();
 await button('編輯來源').waitFor();
}
async function run(){
 console.log('Isolated C01 library',dir);
 await opener();
 await button('匯入 EPUB 或 TXT').click();
 await button('選擇 EPUB 或 TXT（可多選）').click();
 await button('指定來源與對照').waitFor();
 assert(!(await field('建立翻譯工作').isChecked()));
 await field('系列名稱').fill('星砂實驗');
 await button('指定來源與對照').click();
 await button('中文譯本').click();
 assert.equal(await page.getByRole('region',{name:/來源範圍/}).count(),4);
 assert.equal(await page.getByRole('region',{name:'來源範圍 3'}).getByLabel('卷別',{exact:true}).inputValue(),'extra');
 await page.getByRole('navigation',{name:'快速前往來源範圍'}).getByRole('button',{name:'短篇 2'}).click();
 assert(await page.getByRole('region',{name:'來源範圍 3'}).evaluate(s=>s===document.activeElement));
 await field('用途').selectOption('reference');
 await field('語言').selectOption('zh-Hant');
 await page.locator('.src-range').getByText('本機讀取',{exact:true}).first().click();
 await page.locator('.src-range').getByText('信任來源',{exact:true}).first().click();
 await page.locator('.src-range').getByText('允許引用',{exact:true}).first().click();
 await fit();await shot('01-ranges');
 await button('儲存來源').click();
 await button('編輯來源').waitFor();
 assert.deepEqual(await call('/books'),[]);
 const series=(await call('/library/series'))[0].id;
 const url='/library/series/'+series+'/sources';
 assert.equal((await call(url)).sources[0].areas.length,4);
 await fit();await shot('02-references');
 await button('預覽段落').click();
 await selectBlock('預覽',2);
 await page.locator('.src-cursor blockquote').filter({hasText:'𠮷野'}).waitFor();
 await button('收起段落').click();
 await close();
 await opener();await openSeries();
 assert.equal((await call(url)).sources[0].areas[0].read,true);
 console.log('Reference-only TXT, two independent extras and cold reopen PASS');
 await choose(jp);
 await button('Web 版').click();
 await field('用途').selectOption('body');
 await field('語言').selectOption('ja');
 await button('儲存來源').click();
 await button('為此範圍建立翻譯工作').click();
 await button('開啟已建立的工作').waitFor();
 assert.equal((await call('/books')).length,1);
 assert.deepEqual(await call('/jobs'),[]);
 await tab('翻譯工作');
 await button('標記工作版本').click();
 await field('版本名稱').fill('Web 增訂版');
 await button('儲存工作版本').click();
 await button('標記工作版本').waitFor();
 await tab('配對範圍');await button('新增配對範圍').click();
 await field('對應結束章').selectOption({index:1});
 await button('儲存配對範圍').click();
 await text('部分範圍 · 日中').waitFor();
 await shot('03-pair');
 console.log('Explicit body work only and partial pair without alignment PASS');
 await tab('揭露位置');await button('新增揭露位置').click();
 await selectBlock('證據',2);
 await page.locator('.src-cursor mark').filter({hasText:'𠮷野'}).waitFor();
 await field('至第幾字（含）').fill('3');
 await page.locator('.src-cursor mark').filter({hasText:/^晨星塔$/}).waitFor();
 await field('可見起點章節').selectOption({index:1});
 await selectBlock('可見起點',2);
 await field('可見起點第幾字').fill('3');
 await field('我已核對來源證據與目標讀者可見的位置').check();
 await fit();await shot('04-disclosure');
 await button('儲存揭露設定').click();
 await button('檢查可見範圍').click();
 await selectBlock('測試位置',2);
 await page.getByText(/尚未到達可見起點/).waitFor();
 await field('測試位置章節').selectOption({index:2});
 await selectBlock('測試位置',2);
 await page.getByText(/位置和權限符合/).waitFor();
 await field('一併檢查外送權限（不送出資料）').check();
 await page.getByText(/未允許外送/).waitFor();
 await shot('05-boundary');
 await button('調整揭露位置').click();
 await page.locator('.src-cursor mark').filter({hasText:/^晨星塔$/}).waitFor();
 assert.equal(await field('可見起點第幾字').inputValue(),'3');
 assert(await button('儲存揭露設定').isDisabled());
 await field('可見起點第幾字').fill('4');
 await field('我已核對來源證據與目標讀者可見的位置').check();
 await button('儲存揭露設定').click();
 await button('撤回設定').waitFor();
 const revised=(await call(url)).rules.find(r=>r.kind==='disclosure');
 assert.equal(revised.revision,2);
 assert.equal(revised.target.offset,3);
 assert.deepEqual(revised.origin.cp,[0,3]);
 await button('撤回設定').click();
 await page.getByText(/尚未指定揭露位置/).waitFor();
 console.log('Earlier, later, remote denial and withdrawal PASS');
 await tab('來源檔案');await choose(art);
 await button('文庫版').click();
 await field('用途').selectOption('original');
 await button('兼作圖源').click();
 assert.equal(await page.getByLabel('用途',{exact:true}).nth(1).inputValue(),'images');
 await button('儲存來源').click();
 await button('查看圖片').first().click();
 await page.locator('.src-image img').waitFor();
 await page.locator('.src-image').getByText(/原書位置/).waitFor();
 assert.equal(await field('選擇圖片位置').inputValue(),'0');
 await shot('06-picture');
 await page.locator('nav[aria-label="來源檔案清單"] button').filter({hasText:'星砂_正確.txt'}).click();
 await button('停用來源').click();
 await button('重新啟用（不恢復權限）').waitFor();
 await tab('配對範圍');await text('版本或權限已變更，設定失效').waitFor();
 await fit();await shot('07-revoked');
 const end=await call(url);
 assert.equal(end.sources.length,3);
 assert.equal(end.works.length,1);
 assert.deepEqual(end.actual,{extracted:0,sent:0,cited:0});
 assert.deepEqual(await call('/jobs'),[]);
 assert.deepEqual(errors,[]);
 await close();
 console.log('Images, disabled source, stale pair and zero model jobs PASS');
}
run().catch(async e=>{
 console.error(e);
 if(page&&!page.isClosed()){
  console.error('Page errors',errors);
  console.error((await page.locator('body').innerText().catch(()=>'' )).slice(0,1200));
  await shot('error').catch(()=>{});
 }
 if(app)await app.evaluate(({BrowserWindow})=>{
  // Only dispose the isolated test window. A native save prompt must not hold CI open.
  for(const win of BrowserWindow.getAllWindows())win.destroy();
 }).catch(()=>{});
 if(app)await app.close().catch(()=>{});
 process.exitCode=1;
});
