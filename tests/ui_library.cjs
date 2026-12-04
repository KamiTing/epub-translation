const {_electron}=require('playwright-core'),fs=require('fs'),path=require('path'),assert=require('assert/strict'),{spawnSync}=require('child_process');
const root=path.resolve(__dirname,'..'),data=fs.mkdtempSync(path.join(__dirname,'artifacts/library-'));
const seeded=spawnSync(path.join(root,'.runtime/python/Scripts/python.exe'),[path.join(__dirname,'test_library.py'),data],{windowsHide:true});assert.equal(seeded.status,0,seeded.stderr.toString());
(async()=>{let app;try{
 app=await _electron.launch({executablePath:path.join(root,'.runtime/electron/electron.exe'),args:[root],cwd:root,env:{...process.env,EPUB_DATA_DIR:data}});const p=await app.firstWindow();p.setDefaultTimeout(15000);await p.setViewportSize({width:1100,height:720});
 console.log('Opening library');await p.getByRole('button',{name:'開啟書庫',exact:true}).click();await p.locator('.book-card').first().waitFor();assert.equal(await p.locator('.book-card').count(),24);
 await p.getByRole('button',{name:'下一頁書籍'}).click();await p.getByRole('navigation',{name:'書庫分頁'}).filter({hasText:'第 2／3 頁'}).waitFor();assert.equal(await p.locator('.book-card').count(),24);
 console.log('Second page loaded');await p.evaluate(()=>window.scrollTo(0,450));await p.waitForFunction(()=>window.scrollY===450);await p.waitForFunction(()=>JSON.parse(localStorage.getItem('library-views')).projects.scrollTop===450);
 console.log('Scroll stored');
 // Route changes without clicking a header that would first scroll to the top.
 await p.evaluate(()=>location.hash='/home');await p.getByRole('button',{name:'開啟書庫',exact:true}).click();await p.getByRole('navigation',{name:'書庫分頁'}).filter({hasText:'第 2／3 頁'}).waitFor();await p.waitForFunction(()=>window.scrollY===450);
 await p.getByLabel('搜尋書庫').fill('060');await p.waitForFunction(()=>document.querySelectorAll('.book-card').length===1);assert.match(await p.locator('.book-card').innerText(),/060/);
 console.log('61-book library pagination, search and return scroll passed');
}catch(e){console.error('Library test failed before cleanup:',e);throw e;}finally{if(app)await app.close();}})().catch(e=>{console.error(e);process.exitCode=1;});
