// Synthetic desktop fixture. Delay delivery of a real manual-save response;
// all reads and writes go through the normal desktop IPC in a disposable library.
const fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const {execFileSync}=require('node:child_process'),assert=require('node:assert/strict');
const {_electron:electron}=require('playwright-core');
const root=path.resolve(__dirname,'..'),dir=fs.mkdtempSync(path.join(os.tmpdir(),'workshop-reliability-'));
const py=path.join(root,'.runtime/python/Scripts/python.exe');
const [book,unit,gap,work,ready,held,recoveredUnit]=JSON.parse(execFileSync(py,['-B','-c',`
import sys,json
sys.path[:0]=['core','tests']
from test_source_coverage import book,MIXED
from store import Store
s=Store(sys.argv[1])
a=s.import_book(book(MIXED),'ja','source')
b=s.import_book(book('<table>未歸類的說明<tr><td>內文</td></tr></table>'),'ja','source')
u=s.units(b)['items'][0]
s.edit(u['id'],'內容',0)
unit=s.units(a)['items'][0]['id']
s.db.close()
from test_reliable_dispatch import Recovery
case=Recovery()
case.seed(sys.argv[1])
target=case.u['id']
ready=case.interrupt()
case.u=case.units[-1]
held=case.interrupt(before=True)
with case.store.db:
 case.store.db.execute("UPDATE jobs SET state='cancelled',epoch=epoch+1 WHERE id=?",(case.jid,))
print(json.dumps([a,unit,b,case.book,ready,held,target]))
case.doCleanups()`,dir],{cwd:root,windowsHide:true,encoding:'utf8',env:{...process.env,EPUB_DATA_DIR:path.join(dir,'fixture-env'),PYTHONUTF8:'1'}}));
let app,page;
const errors=[];
async function open(){
 app=await electron.launch({executablePath:process.env.EPUB_TEST_ELECTRON||path.join(root,'.runtime/electron/electron.exe'),
  cwd:root,args:[root,'--disable-backgrounding-occluded-windows','--disable-renderer-backgrounding'],
  env:{...process.env,EPUB_DATA_DIR:dir},timeout:30000});
 page=await app.firstWindow();
 page.on('pageerror',e=>errors.push(e.message));page.setDefaultTimeout(12000);
 await app.evaluate(({BrowserWindow,screen})=>{
  const w=BrowserWindow.getAllWindows()[0];
  w.webContents.setBackgroundThrottling(false);w.unmaximize();
  w.setBounds({x:Math.min(...screen.getAllDisplays().map(d=>d.bounds.x))-2450,y:0,width:1240,height:900});
 });
 await page.getByRole('heading',{name:'今天想處理哪一本書？'}).waitFor();
}
async function close(){
 const closed=page.waitForEvent('close');
 await app.evaluate(({BrowserWindow})=>BrowserWindow.getAllWindows()[0].close());
 await closed;await app.close();app=null;
}
const go=route=>page.evaluate(route=>{location.hash=route;},route);
const call=(p,b)=>page.evaluate(([p,b])=>window.epub.api(b?'POST':'GET',p,b||undefined),[p,b]);
const button=name=>page.getByRole('button',{name,exact:true}).first();
const shot=name=>page.screenshot({path:path.join(dir,name+'.png')});
(async()=>{
 try{
  console.log('Isolated library',dir);
  await open();
  await go('/projects/'+gap+'/export');
  await page.getByLabel('來源文字待確認').waitFor();
  const create=button('以已保存版本建立閱讀成品');
  assert(await create.isDisabled());
  await page.getByLabel('原文與繁中雙語').check();
  assert(await create.isDisabled());
  await page.getByLabel(/試閱草稿/).check();
  assert(await create.isDisabled());
  await page.getByLabel(/我了解來源不完整/).check();
  assert(await create.isEnabled());
  await shot('coverage');
  await button('查看來源位置').click();
  await page.locator('#source-location').getByText('未歸類的說明').waitFor();
  console.log('Export blocked, incomplete explicitly acknowledged, original text located');
  await go('/projects/'+book+'/export');
  await page.getByText('查看缺稿與疑點章節').click();
  await button('前往第一個缺稿段落').click();
  const editor=()=>page.getByLabel('譯文編輯',{exact:true});
  await editor().waitFor();
  await editor().fill('已定案的雨。');
  await page.getByText('草稿已暫存，尚未選稿',{exact:true}).waitFor();
  await app.evaluate(()=>{
   const original=globalThis.fetch;
   globalThis.fetch=async(url,options)=>{
    const result=await original(url,options);
    if(String(url).endsWith('/edit')&&options?.method==='POST'){
     globalThis.fetch=original;
     await new Promise(resolve=>{globalThis.finishSave=resolve;});
    }
    return result;
   };
  });
  await button('保存人工稿').click();
  for(let i=0;i<80&&!await app.evaluate(()=>!!globalThis.finishSave);i++)await page.waitForTimeout(50);
  assert(await app.evaluate(()=>!!globalThis.finishSave));
  await editor().fill('繼續寫的新草稿。');
  await app.evaluate(()=>globalThis.finishSave());
  await page.getByText('草稿已暫存，尚未選稿',{exact:true}).waitFor();
  let data=await call('/units/'+unit+'/draft');
  assert.equal(data.data.text,'繼續寫的新草稿。');assert.equal(data.data.version,1);
  assert.equal((await call('/units/'+unit)).translation,'已定案的雨。');
  console.log('Continued typing while manual save was in flight');
  await close();await open();
  await go('/projects/'+book+'/workspace');
  await editor().waitFor();
  assert.equal(await editor().inputValue(),'繼續寫的新草稿。');
  await button('保存人工稿').click();
  await page.getByText('人工稿已保存並鎖定。',{exact:true}).waitFor();
  assert.equal((await call('/units/'+unit+'/draft')).data,null);
  const post=text=>call('/units/'+unit+'/draft',{version:0,data:{version:0,text}});
  assert((await post('繼續寫的新草稿。')).already_saved);
  assert((await post('另一視窗的修改。')).recovery);
  await close();await open();
  await go('/projects/'+book+'/workspace');
  await page.getByRole('button',{name:/比較暫存與選稿/}).click();
  const modal=page.getByRole('dialog',{name:'比較暫存與選稿'});
  await modal.getByText('另一視窗的修改。',{exact:true}).waitFor();
  await modal.getByText('繼續寫的新草稿。',{exact:true}).waitFor();
  await shot('copies');
  await button('採用這份文字為新人工稿').click();
  await modal.waitFor({state:'hidden'});
  const u=await call('/units/'+unit);
  assert(u.locked);assert.equal(u.translation,'另一視窗的修改。');assert.equal(u.version,3);
  assert.deepEqual(await call('/books/'+book+'/draft-copies'),[]);
  assert.deepEqual(errors,[]);
  console.log('Two cold restarts, delayed duplicate and explicit conflicting copy adoption passed');
  await go('/projects/'+work+'/workspace');
  await button('派送待確認 · 2 筆').click();
  const panel=page.getByRole('dialog',{name:'派送紀錄'});
  const picker=panel.getByLabel('待確認的派送');
  await picker.selectOption(held);
  await panel.getByRole('heading',{name:/原工作已取消/}).waitFor();
  await button('放棄舊結果…').click();
  const ack=panel.getByLabel('我了解再次派送可能重複消耗額度');
  await ack.check();
  await picker.selectOption(ready);
  await panel.getByRole('heading',{name:/已收到，待驗證/}).waitFor();
  assert.equal(await ack.count(),0);
  await shot('receipt');
  await button('在本機驗證回覆').click();
  await panel.getByText('已驗證並保存，沒有重新呼叫模型。').waitFor();
  const log=()=>call('/books/'+work+'/dispatches');
  assert.equal((await log()).pending.length,1);
  assert.equal((await call('/units/'+recoveredUnit)).translation,'星霧之都。');
  await button('保留等待').click();
  await close();await open();
  await go('/projects/'+work+'/workspace');
  await button('派送待確認 · 1 筆').click();
  const current=page.getByRole('dialog',{name:'派送紀錄'});
  await current.getByRole('heading',{name:/原工作已取消/}).waitFor();
  assert.equal(await current.getByText('在本機驗證回覆').count(),0);
  await button('放棄舊結果…').click();
  const abandon=button('確認放棄，不重新派送');
  assert(await abandon.isDisabled());
  await current.getByLabel('我了解再次派送可能重複消耗額度').check();
  await shot('decision');
  await abandon.click();
  await current.getByText('目前沒有待處理的派送。').waitFor();
  await button('返回工作區').click();
  await page.getByText('更多工具',{exact:true}).click();
  await button('派送紀錄').click();
  await current.getByText(/已放棄，未重送/).waitFor();
  await current.getByText(/已有回執/).waitFor();
  const final=await log();
  assert.deepEqual(final.pending,[]);assert.equal(final.history.length,2);
  assert.deepEqual(errors,[]);
  console.log('Receipt recovered, cancelled task retained after restart, explicit abandonment without retry passed');
  await close();
 }catch(e){
  console.error(e,errors);
  process.exitCode=1;
  if(page&&!page.isClosed()){
   console.error((await page.locator('body').innerText()).slice(0,470));await shot('failure');
  }
 }finally{if(app){await app.evaluate(()=>globalThis.finishSave?.()).catch(()=>{});await app.close();}}
})().catch(e=>{console.error(e);process.exitCode=1;});
