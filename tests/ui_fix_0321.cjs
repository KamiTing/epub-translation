// Exercise the release UI with an isolated library. Every provider reply is a fixture.
const assert=require('node:assert/strict');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const {execFileSync}=require('node:child_process');
const {_electron:electron}=require('playwright-core');
const root=process.env.EPUB_APP_ROOT||path.resolve(__dirname,'..');
const dir=fs.mkdtempSync(path.join(os.tmpdir(),'workshop-fix-0321-'));
const env={...process.env,EPUB_DATA_DIR:dir,PYTHONUTF8:'1',PYTHONDONTWRITEBYTECODE:'1'};
console.log('Isolated library',dir);
const seed=String.raw`
import sys,json
from unittest.mock import patch
sys.path[:0]=['tests','core']
import server,review_provider,book_pipeline
from test_machine_resolution import MachineResolutionTests
from test_check_coverage import Coverage
from test_core import make_epub
from understanding_fixture import fixture
s=server.store
case=MachineResolutionTests()
case.store=s
case.bid=s.import_book(fixture(),'ja','source')
case.calls=[]
case.fail_once=case.uncertain_entities=False
case.profiles={'translation':{'backend':'chat','model':'fixture-short'},
               'understanding':{'backend':'chat','model':'fixture-long','max_source_chars':80000}}
case.configure('defer')
case.pause_on='judge'
with patch.object(server,'translate_api',side_effect=case.initial),patch.object(review_provider,'api_call',side_effect=case.model):
    run=case.launch([0])
    assert case.wait(run)['state']=='paused'
coverage=Coverage()
coverage.setUp()
c=coverage.c
temp=c.store
try:
    c.store=server.store=s
    coverage.db=s.db
    coverage.setup_book()
    report=coverage.complete()
    skipped=list(report['chapters'][0]['result']['obligations']['not_required']['recheck'])
    key=skipped[-1]
    coverage.cfg['sampling']['extra']={key:'指定段落'}
    c.scope([key])
    c.reviewMock.stop()
    with patch.object(review_provider,'api_call',side_effect=coverage.reject):
        report=c.execute()
    assert len(coverage.ledger(report)['follow_up'])==7
    positions=[coverage.ids.index(k)+1 for k in skipped]
finally:
    c.store=temp
    coverage.doCleanups()
book=s.import_book(make_epub(),'zh-Hans','source')
keys=[u['id'] for u in s.units(book)['items'][1:3]]
for k in keys:
    s.edit(k,'小春抬頭望向夜空。',0)
s.db.close()
print(json.dumps([case.bid,c.bid,positions,book,keys]))
`;
const [paused,coverage,positions,book,keys]=JSON.parse(execFileSync(path.join(root,'.runtime/python/Scripts/python.exe'),
 ['-B','-c',seed],{env,cwd:root,windowsHide:true,encoding:'utf8'}));
let app,page;
const errors=[];
const shot=key=>page.screenshot({path:path.join(dir,key+'.png')});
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
 await workspace(paused);
 await button('變更審查方式').click();
 const policy=page.getByRole('dialog',{name:'變更審查方式'});
 await policy.getByText('進階檢查設定',{exact:true}).click();
 await policy.getByLabel('自動修正上限').selectOption('2');
 await policy.getByLabel('重試先前未解決的疑點').check();
 await button('預覽變更影響').click();
 await button('儲存審查方式').waitFor();
 const info=await policy.innerText();
 assert.match(info,/1 輪 → 2 輪/);
 assert.match(info,/已用 1 輪/);
 assert.match(info,/重新嘗試，最多 2 輪/);
 const lastRow=await policy.getByText(/已用 1 輪/).first().boundingBox();
 const controls=await button('儲存審查方式').boundingBox();
 assert(lastRow.y>0&&lastRow.y+lastRow.height<controls.y,'the save button must not cover the retry preview');
 await shot('01-retry');
 await button('儲存審查方式').click();
 await policy.waitFor({state:'hidden'});
 await button('依原設定繼續').waitFor();
 console.log('Policy preview and save without automatic resume PASS');
 await workspace(coverage);
 await button('進度').click();
 await button('查看審核紀錄').click();
 const selection=page.locator('.selection-record').first();
 await selection.locator('summary').click();
 const detail=await selection.innerText();
 assert.match(detail,/7 段在本次範圍外/);
 assert.match(detail,/本次未追加派送，另列 7 段待補查/);
 const shown=await selection.getByRole('button').allInnerTexts();
 assert.deepEqual(shown.map(s=>Number(s.match(/[0-9]+/)[0])).sort((a,b)=>a-b),positions.sort((a,b)=>a-b));
 await selection.scrollIntoViewIfNeeded();
 await shot('02-selection');
 console.log('Seven out-of-scope obligations and actual chapter positions PASS');
 await page.keyboard.press('Escape');
 await workspace(book);
 await page.locator('.workspace-menu summary').click();
 await button('批次修改譯名').click();
 await page.getByLabel('舊譯名').fill('小春');
 await page.getByLabel('新譯名').fill('春人');
 await button('預覽影響').click();
 const boxes=page.locator('.diff-list input[type="checkbox"]');
 await boxes.first().waitFor();
 assert.equal(await boxes.count(),2);
 for(const check of await boxes.all()){
  assert.equal(await check.isChecked(),false);
  await check.check();
 }
 await api('/units/'+keys[0]+'/edit',{text:'另一個視窗已保存的新稿。',version:1});
 await button('套用勾選的 2 段').click();
 await button('重新預覽').waitFor();
 assert.match(await page.locator('.modal').innerText(),/已修改 1 段，另有 1 段衝突/);
 assert.match(await page.locator('.modal').innerText(),/未套用的修改/);
 await shot('03-conflict');
 await button('重新預覽').click();
 await button('套用勾選的 0 段').waitFor();
 assert.equal((await api('/units/'+keys[0])).translation,'另一個視窗已保存的新稿。');
 assert.equal((await api('/units/'+keys[1])).translation,'春人抬頭望向夜空。');
 assert.deepEqual(errors,[]);
 console.log('Rename, conflicting selection, re-preview and saved text PASS');
}
run().catch(async e=>{
 console.error(e);if(page&&!page.isClosed())await shot('failure').catch(()=>{});
 process.exitCode=1;
}).finally(async()=>{if(app)await app.close()});
