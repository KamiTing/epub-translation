// D01. A real Electron session, seeded with synthetic receipts from the queue.
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const {execFileSync}=require('node:child_process');
const {_electron:electron}=require('playwright-core');
const root=path.resolve(__dirname,'..');
const dir=fs.mkdtempSync(path.join(os.tmpdir(),'workshop-checks-029-'));
console.log('Synthetic library',dir);
execFileSync(path.join(root,'.runtime/python/Scripts/python.exe'),['-B','-c',String.raw`
import sys
sys.path[:0]=['tests','core']
from test_independent_checks import Delivery
c=Delivery()
c.initialize(sys.argv[1])
try:
    run=c.execute()
    assert run['state']=='completed_with_issues',run.get('error')
finally:
    c.doCleanups()
`,dir],{cwd:root,env:{...process.env,EPUB_DATA_DIR:path.join(dir,'seed'),PYTHONUTF8:'1'},windowsHide:true});
let app,page;
const errors=[];
const button=name=>page.getByRole('button',{name,exact:true}).first();
const snap=key=>page.screenshot({path:path.join(dir,key+'.png')});
async function resize(width){
 await app.evaluate(({BrowserWindow,screen},w)=>{
  const win=BrowserWindow.getAllWindows()[0];win.webContents.setBackgroundThrottling(false);win.unmaximize();
  win.setBounds({x:Math.min(...screen.getAllDisplays().map(d=>d.bounds.x))-3000,y:0,width:w,height:900});
 },width);
}
async function run(){
 app=await electron.launch({executablePath:path.join(root,'.runtime/electron/electron.exe'),cwd:root,
  args:[root,'--disable-backgrounding-occluded-windows','--disable-renderer-backgrounding'],
  env:{...process.env,EPUB_DATA_DIR:dir},timeout:30000});
 page=await app.firstWindow();
 page.setDefaultTimeout(9000);
 page.on('pageerror',e=>errors.push(e.message));
 await resize(1350);
 await button('開啟書庫').click();
 await page.locator('.book-card').first().click();
 await button('開啟工作區').click();
 await button('進度').click();
 await button('查看審核紀錄').click();
 const dialog=page.getByRole('dialog',{name:'四階段審核紀錄'});
 await dialog.waitFor();
 const row=dialog.locator('article.audit-decision');
 const audit=row.filter({hasText:'修改候選'}).first();
 const kept=row.filter({hasText:'保留的現稿'}).first();
 assert.match(await audit.innerText(),/未通過/);
 assert.match(await audit.innerText(),/「有。」/);
 assert.equal(await audit.locator('del,ins').count()>0,true);
 await audit.scrollIntoViewIfNeeded();
 await snap('audit');
 await kept.scrollIntoViewIfNeeded();
 assert.match(await kept.innerText(),/候選已駁回/);
 assert.match(await kept.innerText(),/通過的是現稿/);
 assert.match(await kept.innerText(),/「沒有。」/);
 assert.doesNotMatch(await kept.innerText(),/「有。」/);
 await snap('retained');
 await resize(1040);
 const evidence=row.filter({hasText:'反證 1 處'}).last();
 assert.match(await evidence.innerText(),/未採用，仍待確認/);
 await evidence.locator('.decision-proofs summary').click();
 await evidence.locator('.decision-proofs').scrollIntoViewIfNeeded();
 assert.match(await evidence.innerText(),/別人だった/);
 assert.equal(await dialog.evaluate(d=>d.scrollWidth<=d.clientWidth+2),true);
 await snap('counter');
 const jump=evidence.getByRole('button',{name:'前往引句所在區塊'}).first();
 await jump.click();
 await dialog.waitFor({state:'hidden'});
 await page.locator('.tree-unit.selected').filter({hasText:'門を守る'}).waitFor();
 await snap('jump');
 assert.deepEqual(errors,[]);
 console.log('D01 audit diff, retained draft, narrow display, opposing evidence and navigation PASS');
}
run().catch(async e=>{
 if(page&&!page.isClosed()){
  await snap('failure').catch(()=>{});
  console.error((await page.locator('body').innerText()).slice(0,700));
 }
 console.error(e);process.exitCode=1;
}).finally(async()=>{if(app)await app.close();});
