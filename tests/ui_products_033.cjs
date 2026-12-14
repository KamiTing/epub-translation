// Exercise the release UI with an isolated library. Every provider reply is a fixture.
const assert=require('node:assert/strict');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const {execFileSync}=require('node:child_process');
const {_electron:electron}=require('playwright-core');
const root=process.env.EPUB_APP_ROOT||path.resolve(__dirname,'..');
const dir=fs.mkdtempSync(path.join(os.tmpdir(),'workshop-products-033-'));
const env={...process.env,EPUB_DATA_DIR:dir,PYTHONUTF8:'1',PYTHONDONTWRITEBYTECODE:'1'};
console.log('Isolated library',dir);
const seed=String.raw`
import sys,json
import os
sys.path[:0]=['tests','core']
from test_chapter_products import Workflow
def make(mode):
    c=Workflow()
    c.initialize(os.environ['EPUB_DATA_DIR'])
    try:
        c.profiles['workflow'] = dict(review_mode='machine')
        c.packets = []
        c.uncertain=['claims:open','entities:1','claims:c2']
        c.behavior='finish' if mode=='denied' else 'partial'
        c.reject={'claims:c2'} if mode=='denied' else set()
        c.dependency='c2'
        if mode=='independent':
            c.uncertain=['claims:open','entities:0','claims:c1']
        first=c.run_queue()
        assert first['state']==('completed_with_warnings' if mode=='denied' else 'paused'), first.get('error')
        return c.bid
    finally:
        c.doCleanups()
print(json.dumps([make('independent'),make('held'),make('denied')]))
`;
const [ready,held,denied]=JSON.parse(execFileSync(path.join(root,'.runtime/python/Scripts/python.exe'),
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

 await workspace(ready);
 const products=page.locator('.chapter-products').first();
 await page.getByText('正文 6／6 段可用',{exact:true}).first().waitFor();
 assert.match(await products.innerText(),/記憶 判定中/);
 assert.match(await page.locator('.tree-progress').first().innerText(),/已暫停/);
 await shot('01-workspace');
 await button('返回書籍首頁').click();
 await button('匯出閱讀成品').click();
 const create=button('以已保存版本建立閱讀成品');
 const report=page.getByLabel('出版檢查',{exact:true});
 await report.waitFor();
 assert.match(await report.innerText(),/3 項待判/);
 assert.equal(await create.isEnabled(),true);
 await create.click();
 await page.getByRole('heading',{name:'閱讀成品已建立'}).waitFor();
 assert.match(await report.innerText(),/已通過/);
 await shot('02-published');
 await button('開始閱讀').click();
 await page.getByText(/鐘響了兩聲/).first().waitFor();
 console.log('Independent adoption, export and reading PASS');
 await workspace(held);
 await page.getByText('正文 5／6 段可用 · 1 段待判',{exact:true}).first().waitFor();
 await button('返回書籍首頁').click();
 await button('匯出閱讀成品').click();
 await report.waitFor();
 assert.match(await report.innerText(),/1 段譯法待判/);
 await page.getByText(/正文待確認 1 項/).waitFor();
 await page.getByText('查看缺稿與疑點章節').click();
 await button('前往待判譯文').waitFor();
 assert.equal(await create.isDisabled(),true);
 await page.getByLabel('試閱草稿：未翻譯區塊保留原文').check();
 await page.getByLabel('我確認以目前已保存版本建立成品，保留未保存草稿及待驗證項目').check();
 assert.equal(await create.isEnabled(),true);
 await shot('03-held');
 console.log('Dependent text and explicit trial confirmation PASS');
 await workspace(denied);
 await page.locator('.tree-issue').filter({hasText:'機器保留疑點'}).first().click();
 const modal=page.getByRole('dialog',{name:'人工驗證清單'});
 await modal.getByText('譯法等待身分或關係判定').first().waitFor();
 assert.match(await modal.innerText(),/原文第 2–4 字/);
 assert.match(await modal.innerText(),/名字是田中涼/);
 await modal.getByRole('button',{name:'前往判定「名字是田中涼」'}).first().scrollIntoViewIfNeeded();
 await shot('04-dependent');
 await button('前往判定「名字是田中涼」').click();
 await modal.getByText('名字是田中涼',{exact:true}).waitFor();
 await modal.locator('.claim-detail').first().waitFor();
 assert.match(await modal.innerText(),/田中涼/);
 await shot('05-claim');
 assert.deepEqual(errors,[]);
 console.log('Local proof and affected position in human review PASS');
}
run().catch(async e=>{
 console.error(e,errors);if(page&&!page.isClosed())await shot('failure').catch(()=>{});
 process.exitCode=1;
}).finally(async()=>{if(app)await app.close()});
