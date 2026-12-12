const {_electron}=require('playwright-core'),fs=require('fs'),path=require('path'),assert=require('assert/strict');
const root=path.resolve(__dirname,'..'),data=fs.mkdtempSync(path.join(__dirname,'artifacts/close-save-'));
(async()=>{let app;async function open(){app=await _electron.launch({executablePath:path.join(root,'.runtime/electron/electron.exe'),args:[root],cwd:root,env:{...process.env,EPUB_DATA_DIR:data}});const p=await app.firstWindow();p.setDefaultTimeout(12000);await p.getByRole('heading',{name:'今天想處理哪一本書？'}).waitFor();console.log('Opened');return p;}
async function closeWindow(p){console.log('Closing window',await p.evaluate(()=>location.hash));const closed=p.waitForEvent('close');await app.evaluate(({BrowserWindow})=>{BrowserWindow.getAllWindows()[0].close();});await closed;console.log('Window closed');await app.close();app=null;console.log('Process closed');}
try{
 let p=await open();await p.getByRole('button',{name:'匯入 EPUB 或 TXT',exact:true}).click();await p.getByRole('button',{name:'使用自製範例書，先試用看看'}).click();await p.getByRole('button',{name:'設定翻譯',exact:true}).click();await p.getByRole('button',{name:'保存並下一步 →'}).click();const id=await p.evaluate(()=>location.hash.split('/')[2]);
 await p.getByLabel('模型名稱').first().fill('close-immediate-small');await p.getByLabel('模型名稱').last().fill('close-immediate-long');await closeWindow(p);
 p=await open();await p.evaluate(id=>location.hash=`/projects/${id}/setup/2`,id);await p.waitForFunction(()=>document.querySelector('[aria-label="模型名稱"]')?.value==='close-immediate-small');assert.equal(await p.getByLabel('模型名稱').last().inputValue(),'close-immediate-long');
 // The production validator rejects credentials in persistent endpoint URLs.
 await p.getByRole('button',{name:'Ollama 本機'}).first().click();await p.getByLabel('translation API網址').fill('http://test:synthetic@127.0.0.1:11434/v1');
 await app.evaluate(({dialog})=>{global.closeWarnings=0;dialog.showMessageBox=async()=>{global.closeWarnings++;return {response:0};};});
 await app.evaluate(({BrowserWindow})=>BrowserWindow.getAllWindows()[0].close());
 for(let n=0;n<60&&await app.evaluate(()=>global.closeWarnings)===0;n++)await new Promise(r=>setTimeout(r,100));
 assert.equal(await app.evaluate(()=>global.closeWarnings),1);assert.equal(p.isClosed(),false);
 await p.getByLabel('translation API網址').fill('http://127.0.0.1:11434/v1');await closeWindow(p);
 p=await open();await p.getByRole('button',{name:'回到上次專案'}).click();await p.getByRole('button',{name:'查看／修改工作稿'}).click();await p.getByLabel('譯文編輯').fill('關窗前立即輸入的草稿');await closeWindow(p);
 p=await open();await p.getByRole('button',{name:'回到上次專案'}).click();await p.getByRole('button',{name:'查看／修改工作稿'}).click();await p.waitForFunction(()=>document.querySelector('[aria-label="譯文編輯"]')?.value==='關窗前立即輸入的草稿');console.log('Immediate close saves settings/draft; failed save keeps window open; retry succeeds');
}catch(e){console.error('Test failure:',e);throw e;}finally{if(app)await app.close();}})().catch(e=>{console.error(e);process.exitCode=1;});
