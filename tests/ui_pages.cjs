const {_electron}=require('playwright-core'),fs=require('fs'),path=require('path'),assert=require('assert/strict');
const root=process.env.EPUB_APP_ROOT||path.resolve(__dirname,'..'),out=path.resolve(root,'..');
fs.mkdirSync(path.join(__dirname,'artifacts'),{recursive:true});const data=fs.mkdtempSync(path.join(__dirname,'artifacts/pages-'));
(async()=>{let app;const errors=[];try{
 app=await _electron.launch({executablePath:path.join(root,'.runtime/electron/electron.exe'),args:[root],cwd:root,env:{...process.env,EPUB_DATA_DIR:data,EPUB_TEST_EXPORT:path.join(data,'..',path.basename(data)+'-copy.epub')}});
 const p=await app.firstWindow();p.setDefaultTimeout(15000);p.on('pageerror',e=>errors.push(e.message));await p.setViewportSize({width:1440,height:940});
 await p.getByRole('heading',{name:'今天想處理哪一本書？'}).waitFor();await p.getByRole('button',{name:'開啟書庫',exact:true}).click();await p.getByRole('heading',{name:'書庫',exact:true}).waitFor();
 await p.getByRole('button',{name:'匯入 EPUB',exact:true}).click();await p.getByRole('button',{name:'使用自製範例書，先試用看看'}).click();await p.getByRole('button',{name:'設定翻譯',exact:true}).waitFor();
 await p.getByRole('button',{name:'設定翻譯',exact:true}).click();await p.getByRole('heading',{name:'翻譯需求',exact:true}).waitFor();await p.getByRole('button',{name:'保存並下一步 →'}).click();
 const small=p.locator('.setup-card').filter({has:p.getByRole('heading',{name:'小段翻譯模型',exact:true})}),long=p.locator('.setup-card').filter({has:p.getByRole('heading',{name:'長篇理解模型',exact:true})});
 await small.getByRole('button',{name:'Ollama 本機'}).click();assert.equal(await small.getByLabel('translation API網址').inputValue(),'http://127.0.0.1:11434/v1');
 await small.getByLabel('模型名稱').fill('synthetic-small');await long.getByLabel('模型名稱').fill('synthetic-long');await p.getByRole('button',{name:'保存並下一步 →'}).click();
 await p.getByRole('heading',{name:'確認範圍並開始',exact:true}).waitFor();await p.getByRole('button',{name:'上一步',exact:true}).click();assert.equal(await p.getByLabel('模型名稱').first().inputValue(),'synthetic-small');
 // Leave through the header without using the explicit save button.
 await small.getByLabel('模型名稱').fill('synthetic-return');
 const projectId=await p.evaluate(()=>location.hash.split('/')[2]);
 await p.locator('.page-header').getByRole('button',{name:'書庫',exact:true}).click();
 await p.getByRole('heading',{name:'書庫',exact:true}).waitFor();
 const stored=await p.evaluate(async id=>window.epub.api('GET',`/books/${id}/session/setup`),projectId);
 assert.equal(stored.data.profiles.translation.model,'synthetic-return');
 await p.evaluate(id=>location.hash=`/projects/${id}/setup/2`,projectId);
 await p.getByRole('heading',{name:'選擇兩組模型',exact:true}).waitFor();
 await p.waitForFunction(()=>document.querySelector('[aria-label="模型名稱"]')?.value==='synthetic-return');
 await p.getByRole('button',{name:'保存並下一步 →'}).click();await p.getByRole('button',{name:'保存設定，稍後開始'}).click();
 const count=await p.evaluate(async()=> (await window.epub.api('GET','/jobs')).length);assert.equal(count,0);await p.screenshot({path:path.join(out,'pages-setup-preview.png')});
 // Navigate with visible parent controls, then create an explicitly incomplete reading edition.
 await p.getByRole('button',{name:'返回',exact:true}).click();await p.getByRole('button',{name:'返回',exact:true}).click();await p.getByRole('button',{name:'返回',exact:true}).click();
 await p.getByRole('button',{name:'確認範圍並開始',exact:true}).waitFor();await p.getByRole('button',{name:'確認範圍並開始',exact:true}).click();await p.getByRole('heading',{name:'確認範圍並開始',exact:true}).waitFor();assert.equal((await p.evaluate(()=>window.epub.api('GET','/jobs'))).length,0);await p.getByRole('button',{name:'返回',exact:true}).click();await p.getByRole('button',{name:'返回',exact:true}).click();await p.getByRole('button',{name:'返回',exact:true}).click();
 // Seed an unsaved draft to prove export acknowledgement preserves it.
 await p.evaluate(async id=>{const page=await window.epub.api('GET',`/books/${id}/units?limit=1`),u=page.items[0];await window.epub.api('POST',`/units/${u.id}/draft`,{version:0,data:{text:'待保存測試',version:u.version,bookId:id,unitId:u.id,sourceHash:u.source_sha256}});},projectId);
 await p.getByRole('button',{name:'匯出閱讀成品',exact:true}).click();await p.getByLabel('匯出品質摘要').waitFor();
 assert.equal(await p.getByRole('button',{name:'以已保存版本建立閱讀成品'}).isDisabled(),true);
 await p.getByLabel('我確認以目前已保存版本建立成品，保留未保存草稿及待驗證項目').check();await p.getByLabel('試閱草稿：未翻譯區塊保留原文').check();await p.getByRole('button',{name:'以已保存版本建立閱讀成品'}).click();await p.getByRole('button',{name:'開始閱讀',exact:true}).click();
 await p.getByLabel('沉浸閱讀區',{exact:true}).waitFor();await p.getByRole('button',{name:'另存 EPUB 副本',exact:true}).click();await p.getByRole('button',{name:'開啟副本位置',exact:true}).waitFor();const editionId=await p.evaluate(()=>location.hash.split('/')[2]);const metadata=await p.evaluate(id=>window.epub.api('GET',`/editions/${id}`),editionId);const copy=fs.readFileSync(path.join(data,'..',path.basename(data)+'-copy.epub'));assert.equal(require('crypto').createHash('sha256').update(copy).digest('hex'),metadata.sha256);assert.equal(await p.getByLabel('譯文編輯').count(),0);assert.equal(await p.getByLabel('閱讀內容').count(),0);await p.screenshot({path:path.join(out,'pages-edition-reader.png')});
 await p.getByRole('button',{name:'新增書籤',exact:true}).click();await p.locator('.reader-bookmarks summary').filter({hasText:'書籤（1）'}).waitFor();
 await p.getByRole('button',{name:'返回',exact:true}).click();await p.getByRole('button',{name:'查看／修改工作稿',exact:true}).waitFor();await p.locator('.page-header').getByRole('button',{name:'書庫',exact:true}).click();await p.getByRole('tab',{name:'閱讀成品',exact:true}).waitFor();assert.equal(await p.getByRole('tab',{name:'閱讀成品',exact:true}).getAttribute('aria-selected'),'true');
 await p.getByLabel('搜尋書庫').fill('成品搜尋');await p.getByLabel('書庫排序').selectOption('title');await p.getByRole('tab',{name:'工作專案',exact:true}).click();assert.equal(await p.getByLabel('搜尋書庫').inputValue(),'');
 await p.getByLabel('工作專案篩選').selectOption('unfinished');await p.locator('.book-card').first().waitFor();assert.match(await p.locator('.book-card').first().innerText(),/流程未完成/);
 await p.getByRole('tab',{name:'閱讀成品',exact:true}).click();assert.equal(await p.getByLabel('搜尋書庫').inputValue(),'成品搜尋');assert.equal(await p.getByLabel('書庫排序').inputValue(),'title');
 await p.locator('.page-brand').click();await p.getByRole('button',{name:'回到上次閱讀',exact:true}).click();await p.getByLabel('沉浸閱讀區',{exact:true}).waitFor();
 await p.locator('.reader-bookmarks summary').filter({hasText:'書籤（1）'}).waitFor();const readerState=await p.evaluate(id=>window.epub.api('GET',`/editions/${id}/reading-state`),editionId);assert.equal(readerState.data.prefs.bookmarks.length,1);assert.equal((await p.evaluate(id=>window.epub.api('GET',`/editions/${id}`),editionId)).sha256,metadata.sha256);
 assert.deepEqual(errors,[]);fs.writeFileSync(path.join(out,'pages-ui-validation.json'),JSON.stringify({passed:true,model_calls:0,checks:['independent home and library','import to project page','three setup steps','Ollama preset','settings survive previous step','unsaved settings survive header exit and remount','setup never starts job','independent draft edition','export warns about unsaved drafts','read-only reader','external edition copy matches frozen hash','library filters and independent tab preferences','recent reading entry'],errors},null,2));console.log('Page navigation and edition reader passed; model calls 0');
 }finally{if(app)await app.close();}})().catch(e=>{console.error(e);process.exitCode=1;});
