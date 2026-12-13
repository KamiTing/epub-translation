// Synthetic desktop regression. The only draft server is this process on a random loopback port.
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),http=require('node:http');
const {execFileSync}=require('node:child_process'),assert=require('node:assert/strict');
const {_electron:electron}=require('playwright-core');
const root=path.resolve(__dirname,'..');
const dir=fs.mkdtempSync(path.join(os.tmpdir(),'workshop-integration-'));
const py=path.join(root,'.runtime/python/Scripts/python.exe');
const [mixed,remaining,legacy,bad,good,positions]=JSON.parse(execFileSync(py,['-B','-c',`
import sys,json
sys.path[:0]=['core','tests']
import project_state,review_state
from store import Store
from test_route_integrity import mixed
from test_model_roles import JA,sample,profiles
from test_publication_links import detached
from test_source_coverage import book
s=Store(sys.argv[1])
a=s.import_book(sample(mixed(),JA),'ja','context')
b=s.import_book(sample('花。',JA),'ja','context')
first=s.units(b,0)['items'][0]['id']
s.edit(first,'花。',0)
review_state.verify_unit(s,first,dict(basis=review_state.projection(s,b)['_unit_basis'][first]))
c=s.import_book(sample(JA,JA),'ja','source')
cfg=profiles()
cfg.pop('reference')
cfg['translation']=dict(backend='chat',local_only=True,model='qwen4-mtp:128k',base_url='http://127.0.0.1:11441/v1',output_mode='structured')
project_state.save(s,c,'setup',dict(data={'profiles':cfg},version=0))
d=s.import_book(detached(href='notes.xhtml#gone'),'ja','source')
e=s.import_book(detached(),'ja','source')
for bid in [d,e]:
 for u in s.units(bid)['items']:
  s.edit(u['id'],'試譯'+u['source_text'],0)
f=s.import_book(book('<div>前文<p>中段</p>後文</div><aside>直接註釋</aside>'),'ja','source')
s.db.close()
print(json.dumps([a,b,c,d,e,f]))`,dir],{cwd:root,windowsHide:true,encoding:'utf8',
 env:{...process.env,EPUB_DATA_DIR:path.join(dir,'fixture-env'),PYTHONUTF8:'1'}}));
const model='qwen4-mtp:128k',requests=[],errors=[];
const server=http.createServer((req,res)=>{
 const finish=value=>{res.setHeader('Content-Type','application/json');res.end(JSON.stringify(value));};
 if(req.url==='/health')return finish({service:'basalt',model,loaded:true});
 if(req.url==='/v1/models')return finish({data:[{id:model}]});
 if(req.url!=='/v1/chat/completions'){res.statusCode=404;return finish({});}
 let raw='';req.setEncoding('utf8');req.on('data',s=>raw+=s);
 req.on('end',()=>{
  const sent=JSON.parse(raw);
  requests.push({model:sent.model,thinking:sent.enable_thinking,schema:!!sent.response_format,matched:JSON.stringify(sent.messages).includes('明日は旅に出ますか')});
  finish({model,reasoning_effort:'on',choices:[{finish_reason:'stop',message:{content:'「明天要出門嗎？」少女問。庭院裡的白花隨風搖曳。'}}],usage:{prompt_tokens:27,completion_tokens:18}});
 });
});
let app,page;
const button=name=>page.getByRole('button',{name,exact:true}).first();
const role=()=>page.locator('.role-profile[data-role="translation"]');
const prefs=()=>call('/books/'+legacy+'/session/setup');
const call=route=>page.evaluate(p=>window.epub.api('GET',p),route);
const go=async (bid,part='workspace')=>{
 await page.evaluate(p=>{location.hash=p;},'/projects/'+bid+'/'+part);
 if(part==='workspace')await page.getByLabel('翻譯處理方式').waitFor();
};
async function open(bid){
 app=await electron.launch({executablePath:path.join(root,'.runtime/electron/electron.exe'),cwd:root,
   args:[root,'--disable-backgrounding-occluded-windows','--disable-renderer-backgrounding'],env:{...process.env,EPUB_DATA_DIR:dir},timeout:30000});
 page=await app.firstWindow();
 page.on('pageerror',e=>errors.push(e.message));
 page.setDefaultTimeout(12000);
 await app.evaluate(({BrowserWindow,screen})=>{
  const w=BrowserWindow.getAllWindows()[0];
  w.webContents.setBackgroundThrottling(false);w.unmaximize();
  w.setBounds({x:Math.min(...screen.getAllDisplays().map(d=>d.bounds.x))-2600,y:0,width:1360,height:900});
 });
 await page.getByRole('heading',{name:'今天想處理哪一本書？'}).waitFor();
 await go(bid);
}
async function close(){
 const closed=page.waitForEvent('close');
 await app.evaluate(({BrowserWindow})=>BrowserWindow.getAllWindows()[0].close());
 await closed;await app.close();app=null;
}
async function wait(check){
 const end=Date.now()+15000;
 while(Date.now()<end){if(await check())return;await page.waitForTimeout(120);}
 throw Error('condition not met');
}
const shot=key=>page.screenshot({path:path.join(dir,key+'.png')});
(async()=>{
 try{
  console.log('Isolated library',dir);
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  const url='http://127.0.0.1:'+server.address().port+'/v1';
  await open(mixed);
  await page.getByLabel('第 1 章語言').waitFor();
  assert.match(await page.locator('.language-option').first().innerText(),/第 5 段 · 繁中/);
  assert(await page.getByRole('button',{name:/開始翻譯/}).first().isDisabled());
  await shot('language');
  await go(remaining);
  await page.getByLabel('翻譯工作範圍').selectOption('remaining');
  await page.getByText('待處理 1 章 · 略過已完成 1 章').waitFor();
  assert.equal(await page.getByLabel('第 1 章語言').count(),0);
  assert.equal((await call('/jobs')).length,0);
  await shot('remaining');
  console.log('Mixed evidence and remaining-only scope PASS');
  await go(legacy);
  await button('模型設定').click();
  assert.equal(await role().getByLabel('初譯服務').inputValue(),'basalt');
  await role().getByText('進階設定與本機測試',{exact:true}).click();
  await role().getByLabel('translation API網址').fill(url);
  for(const format of ['plain','structured','plain']){
   await role().getByLabel('模型輸出格式').selectOption(format);
   assert.equal(await role().getByLabel('初譯服務').inputValue(),'basalt');
   assert.equal(await role().getByLabel('translation API網址').inputValue(),url);
  }
  await button('儲存設定').click();await role().waitFor({state:'detached'});
  await wait(async()=>((await prefs()).data.profiles.translation.base_url===url));
  await close();
  await open(legacy);
  const cfg=(await prefs()).data.profiles.translation;
  assert.deepEqual([cfg.service_kind,cfg.protocol,cfg.model,cfg.base_url,cfg.output_mode,cfg.local_only],
                    ['basalt','basalt_chat',model,url,'plain',true]);
  await page.getByLabel('翻譯處理方式').selectOption('translate');
  await page.locator('#translation-scope').selectOption('chapter');
  page.once('dialog',dialog=>dialog.accept());
  await button('開始翻譯').click();
  await wait(async()=>{
   const job=(await call('/jobs')).find(j=>j.book===legacy);
   if(job?.state==='failed')throw Error(job.error);
   return job?.state==='completed';
  });
  assert.deepEqual(requests,[{model,thinking:false,schema:false,matched:true}]);
  await page.locator('details.workspace-menu summary').click();
  await button('派送紀錄').click();
  await page.getByText(/推理設定不符 · 1 筆待確認/).waitFor();
  await shot('effort');
  await button('確認已知悉差異').click();
  await page.getByLabel('推理設定待確認').waitFor({state:'detached'});
  assert.equal((await call('/books/'+legacy+'/dispatches')).effort_alerts.length,0);
  assert.equal(requests.length,1);
  await button('返回工作區').click();
  console.log('Legacy Basalt, cold restart, HTTP delivery and acknowledgement without resend PASS');
  await go(positions);
  await button('上下文預覽').click();
  const location=page.locator('.wp-location');
  await location.getByText('整理後的工作位置').waitFor({state:'attached'});
  for(let n=0;n<2;n++){
   await button('下一段').click();
   await page.locator('.wp-nav b').filter({hasText:'第 '+(n+2)+' / 4 段'}).waitFor();
  }
  await page.getByText('原文位置與可見範圍',{exact:true}).click();
  await location.getByText(/tail \[/).waitFor();
  await location.getByText('整理後的工作位置').click();
  await shot('locations');
  await button('關閉上下文預覽').click();
  console.log('Physical and working positions PASS');
  await go(bad,'layout');
  await page.getByLabel('註腳與連結').getByText(/chapter.xhtml → notes.xhtml#gone/).waitFor();
  assert(await button('建立原文整理版').isDisabled());
  await page.getByLabel(/已檢查目標/).check();
  await button('建立原文整理版').click();
  await page.getByLabel('註腳與連結').getByText(/整理版已略過/).waitFor();
  for(const id of [bad,good]){
   await go(id,'export');
   const panel=page.getByLabel('註腳與連結');
   const create=button('以已保存版本建立閱讀成品');
   if(id===bad){
    await panel.getByText(/chapter.xhtml → notes.xhtml#gone/).waitFor();
    assert(await create.isDisabled());
    await page.getByLabel(/試閱草稿：未翻譯區塊/).check();
    assert(await create.isDisabled());
    await page.getByLabel(/我已檢查上方缺漏/).check();
    await shot('missing-link');
   }else{
    await panel.getByText(/保留 1 則原書註腳/).waitFor();
    const ack=page.getByLabel(/我確認以目前已保存版本/);
    if(await ack.count())await ack.check();
   }
   await create.click();
   await button('開始閱讀').waitFor();
   if(id===bad)await panel.getByText(/試閱草稿已略過/).waitFor();
   else await panel.getByText(/保留 1 則原書註腳/).waitFor();
   await button('開始閱讀').click();
   await page.waitForURL(/editions\/[^/]+\/read/);
  }
  assert.deepEqual(errors,[]);assert.equal(requests.length,1);
  console.log('Broken link preflight, acknowledged draft, preserved note and reader reopening PASS');
  await close();
 }catch(error){
  if(page&&!page.isClosed()){
   console.error((await page.locator('body').innerText()).slice(-950),errors);
   await shot('failure').catch(()=>{});
  }
  console.error(error);process.exitCode=1;
 }finally{if(app)await app.close().catch(()=>{});server.closeAllConnections();server.close();}
})();
