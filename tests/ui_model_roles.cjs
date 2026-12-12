// B03. Synthetic disposable desktop library. Catalog reads are optional.
// The test never submits a prompt to a remote model or opens the user's library.
const fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const {execFileSync}=require('node:child_process'),assert=require('node:assert/strict');
const {_electron:electron}=require('playwright-core');
const root=path.resolve(__dirname,'..'),dir=fs.mkdtempSync(path.join(os.tmpdir(),'workshop-model-roles-'));
const py=path.join(root,'.runtime/python/Scripts/python.exe');
const [book,zh,series,paused]=JSON.parse(execFileSync(py,['-B','-c',`
import sys,json,time
sys.path[:0]=['core','tests']
import book_pipeline,series_workshop
from store import Store,uid
from understanding_fixture import fixture
from test_core import make_epub
from test_model_roles import sample,JA,TRAD,profiles
s=Store(sys.argv[1])
a=s.import_book(sample(JA,TRAD),'ja','source')
b=s.import_book(make_epub(),'zh-Hans','context')
paused=s.import_book(fixture(False),'ja','context')
series_workshop.setup(s.db)
series=uid()
with s.db:
 s.db.execute('INSERT INTO series VALUES(?,?,?)',(series,'星霧之都',time.time()))
 s.db.execute('INSERT INTO series_books VALUES(?,?,?,?,?)',(series,b,1,'main',time.time()))
p=profiles()
p.pop('reference')
p['translation']={'backend':'codex','model':'old-paid-profile','reasoning_effort':'medium'}
p['chapter_languages']={'0':'ja'}
key=book_pipeline.create(s,paused,p,[0])
s.db.close()
print(json.dumps([a,b,series,paused]))`,dir],{cwd:root,windowsHide:true,encoding:'utf8',env:{...process.env,EPUB_DATA_DIR:path.join(dir,'fixture-env'),PYTHONUTF8:'1'}}));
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
  const roles=page.locator('.role-profile');
  const role=id=>page.locator('.role-profile[data-role="'+id+'"]');
  const pathFor=id=>'/books/'+id+'/session/setup';
  const wait=async check=>{const end=Date.now()+22000;while(Date.now()<end){if(await check())return;await page.waitForTimeout(100);}throw Error('timed out');};
  const tab=async(id,where)=>go('/projects/'+id+'/'+where);
  await tab(book,'workspace');
  await page.getByLabel('翻譯處理方式').waitFor();
  await button('模型設定').click();
  await role('reference').waitFor();
  assert.equal(await roles.count(),4);
  assert.equal(await role('translation').getByLabel('初譯服務').inputValue(),'sakura');
  assert.equal(await role('audit').getByLabel('審核服務').inputValue(),'antigravity');
  assert.match(await role('reference').innerText(),/服務預設/);
  assert.equal(await role('translation').locator('.effort-field').count(),0);
  assert.equal(await role('reference').locator('input[type=password]').count(),0);
  const long=role('understanding');
  const review=role('audit');
  if(process.argv.includes('--catalog')){
   await long.getByLabel('可用模型').waitFor({timeout:45000});
   assert.equal(await long.getByLabel('可用模型').inputValue(),'model:');
   const ids=await long.locator('[data-model-id]').evaluateAll(options=>options.map(o=>o.dataset.modelId));
   const sol=ids.find(id=>id.includes('-sol'));
   assert(sol&&ids.some(id=>id.includes('-astra')));
   await long.getByLabel('可用模型').selectOption('model:'+sol);
   await long.getByLabel('思考程度',{exact:true}).selectOption('medium',{timeout:45000});
   await long.locator('summary').filter({hasText:'進階設定與複查思考程度'}).click();
   await long.getByLabel('複查另設思考程度').check();
   await long.getByLabel('複查思考程度',{exact:true}).selectOption('high');
   await review.getByLabel('思考程度',{exact:true}).waitFor({timeout:45000});
   assert.equal(await review.getByLabel('可用模型').inputValue(),'model:gemini-4-neon');
   await review.getByLabel('思考程度',{exact:true}).selectOption('low');
   await shot('recheck');
   await long.locator('summary').filter({hasText:'進階設定與複查思考程度'}).click();
  }
  await page.locator('.modal.wide').evaluate(el=>el.scrollTop=0);
  await shot('profiles');
  if(process.argv.includes('--local')){
   // Opt-in. Requires the two installed local services; never send a book.
   const qwen=role('reference'),sakura=role('translation');
   const expand=r=>r.getByText('進階設定與本機測試',{exact:true}).click();
   const localButton=(r,name)=>r.getByRole('button',{name,exact:true});
   for(const r of [qwen,sakura]){
    await expand(r);
    await localButton(r,'查詢運行狀態').click();
    await r.getByText(/服務未啟動/).waitFor();
   }
   await localButton(qwen,'啟動並測試').click();
   await qwen.getByRole('status').filter({hasText:/載入本機模型/}).waitFor();
   await localButton(sakura,'啟動並測試').click();
   await sakura.getByRole('status').filter({hasText:/等待本機/}).waitFor();
   await shot('queued');
   for(const [r,passed,file] of [[qwen,/結構化 JSON 通過/,'qwen'],[sakura,/已回傳一行譯文/,'sakura']]){
    await r.locator('.model-test-result').waitFor({timeout:150000});
    const description=await r.innerText();
    assert.match(description,passed);
    assert.match(description,/首個正文片段 [0-9.]+ 秒/);
    assert.match(description,/工房啟動/);
    await r.locator('.model-test-result').scrollIntoViewIfNeeded();
    await shot(file);
    await expand(r);
   }
   assert.equal((await call('/jobs')).length,0);
  }
  await button('儲存設定').click();
  await role('reference').waitFor({state:'detached'});
  const saved=(await call(pathFor(book))).data.profiles;
  assert.equal(saved.translation.protocol,'llama_completion');
  assert.equal(saved.reference.protocol,'basalt_chat');
  if(process.argv.includes('--catalog')){
   assert.equal(saved.understanding.recheck_effort,'high');
   assert.equal(saved.understanding.reasoning_effort,'medium');
   assert.equal(saved.audit.reasoning_effort,'low');
  }
  assert(!JSON.stringify(saved).includes('api_key'));
  await page.getByLabel('翻譯工作範圍').selectOption('book');
  await page.getByLabel('第 2 章語言').waitFor();
  assert(await page.getByRole('button',{name:/開始翻譯/}).first().isDisabled());
  assert.match(await page.locator('.language-check').innerText(),/螢幕/);
  await shot('language');
  await page.getByLabel('第 2 章語言').selectOption('zh-Hant');
  if(process.argv.includes('--catalog'))await wait(()=>page.getByRole('button',{name:'開始翻譯 2 章'}).isEnabled({timeout:1000}).catch(()=>false));
  await wait(async()=>((await call(pathFor(book))).data.language_overrides||{})[1]==='zh-Hant');
  assert.equal((await call('/jobs')).length,0);
  await tab(zh,'workspace');
  await page.getByRole('button',{name:'開始本機整理 1 章'}).click();
  await wait(async()=>(await call('/jobs')).some(j=>j.book===zh&&j.state==='completed'&&j.backend==='convert'));
  assert(!(await call('/jobs')).some(j=>j.backend!=='convert'));
  await shot('local-only');
  await go('/series/'+series);
  await button('分析參考譯本').click();
  await role('reference').waitFor();
  assert.equal(await roles.count(),1);
  assert.match(await role('reference').innerText(),/外送 0 段/);
  assert((await role('reference').boundingBox()).width>520);
  await role('reference').getByText('進階設定與本機測試',{exact:true}).click();
  await page.getByLabel('reference API網址').fill('http://127.0.0.1:19582/v1');
  await button('查詢運行狀態').click();
  await role('reference').getByText(/自訂端點尚未啟動/).waitFor();
  await role('reference').getByRole('button',{name:'測試已啟動的服務'}).waitFor();
  await shot('reference');
  await button('儲存設定').click();
  await button('分析參考譯本').waitFor();
  assert.equal((await call(pathFor(zh))).data.profiles.reference.base_url,'http://127.0.0.1:19582/v1');
  await tab(paused,'workspace');
  await button('依原設定繼續').waitFor();
  assert.match(await page.locator('.work-request-bar').innerText(),/old-paid-profile/);
  await button('查看原範圍').click();
  await shot('paused');
  await close();await open();
  await tab(book,'workspace');
  await page.getByLabel('翻譯處理方式').waitFor();
  await button('模型設定').click();
  await role('reference').waitFor();
  if(process.argv.includes('--catalog')){
   const restored=role('understanding');
   await restored.getByLabel('可用模型').waitFor({timeout:45000});
   assert.equal(await restored.getByLabel('思考程度',{exact:true}).inputValue(),'medium');
   assert.match(await restored.innerText(),/複查另設為 高/);
  }
  await role('translation').getByLabel('初譯服務').selectOption('basalt');
  assert.match(await role('translation').innerText(),/關閉思考/);
  assert.doesNotMatch(await role('reference').innerText(),/初譯要求關閉/);
  page.once('dialog',d=>d.accept());
  await button('取消').click();
  await role('reference').waitFor({state:'detached'});
  assert.deepEqual((await call(pathFor(book))).data.profiles,saved);
  assert.equal((await call('/jobs')).length,1);
  assert.deepEqual(errors,[]);
  await close();console.log('B03 UI PASS');
 }catch(e){
  process.exitCode=1;console.error(e,errors);
  if(page&&!page.isClosed()){
   console.error((await page.locator('body').innerText()).slice(-960));await shot('failure');
  }
 }finally{
  if(app){
   if(process.exitCode)await app.evaluate(({app})=>app.exit(1)).catch(()=>{});
   await app.close();
  }
 }
})().catch(e=>{console.error(e);process.exitCode=1;});
