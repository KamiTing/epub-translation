// E03a / E01. Real Electron controls in a throw-away library. All replies stay on loopback.
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),http=require('node:http');
const assert=require('node:assert/strict');
const {_electron:electron}=require('playwright-core');
const root=process.env.EPUB_APP_ROOT||path.resolve(__dirname,'..');
const dir=fs.mkdtempSync(path.join(os.tmpdir(),'single-volume-'));
const source=path.join(dir,'潮の合図.txt'),dest=path.join(dir,'潮汐.epub');
const scenes=JSON.parse(fs.readFileSync(path.join(__dirname,'fixtures','review_scenes.json'),'utf8'));
const map=new Map([['第一章 潮の合図','第一章 潮汐的信號'],...scenes[0].pairs,...scenes[3].pairs]);
const sampling=process.argv.includes('--sampling');
if(sampling){
 map.clear();map.set('第一章 潮の合図','第一章 潮汐的信號');
 for(const word of ['波','風','海','鳥','空','潮','星','雲','雨','船']){
  map.set(word+'の音に耳を澄ませた。朝の光が海辺の道を照らしていた。', '靜心聆聽'+word+'的聲音。清晨的陽光照在海邊的小徑上。');
 }
}
fs.writeFileSync(source,['第一章 潮の合図','臺版 轉自 星光小組','錄入：海月',...[...map.keys()].slice(1)].map((s,i)=>i>2?'    '+s:s).join('\r\n\r\n\r\n'),'utf8');
console.log('Isolated library:',dir);
const calls=[],errors=[],steps=[];
const legacy=process.argv.includes('--legacy');
let app,page,release,started=performance.now();
const button=name=>page.getByRole('button',{name,exact:typeof name==='string'}).first();
const label=name=>page.getByLabel(name,{exact:true}).first();
const click=name=>button(name).click();
const shot=name=>page.screenshot({path:path.join(dir,name+'.png')});
const mark=name=>{steps.push({name,seconds:+((performance.now()-started)/1000).toFixed(2)});console.log(name);};
const summary=async()=>console.log((await page.locator('body').innerText()).slice(-880));
function readReview(raw){
 const blocks=new Map(),snapshot={draft_chapters:[]};
 for(const line of raw.split('\n')){
  if(!line.startsWith('{"fragment"'))continue;
  const {fragment:f,text}=JSON.parse(line);
  const block=blocks.get(f.block_id)||{f,text:''};
  assert.equal([...block.text].length,f.start_cp);
  block.text+=text;blocks.set(f.block_id,block);
 }
 for(const {f,text} of blocks.values()){
  assert.equal([...text].length,f.total_cp);
  const [key,n,,i]=f.path;
  if(f.kind==='chapter')snapshot.draft_chapters[n]={...JSON.parse(text),units:[]};
  if(f.kind==='unit')snapshot.draft_chapters[n].units[i]=JSON.parse(text);
  if(f.kind==='source')snapshot.draft_chapters[n].units[i].source_text=text;
  if(key==='check_stage'||key==='check_items')snapshot[key]=f.encoding==='json'?JSON.parse(text):text;
 }
 assert(snapshot.draft_chapters.length);
 return snapshot;
}
const service=http.createServer((req,res)=>{
 const finish=content=>{res.setHeader('Content-Type','application/json');res.end(JSON.stringify(content));};
 if(req.url==='/v1/models')return finish({data:['translation','understanding','audit'].map(id=>({id}))});
 if(req.url!=='/v1/chat/completions'){res.statusCode=404;return finish({});}
 let text='';req.setEncoding('utf8');req.on('data',s=>text+=s);
 req.on('end',()=>{
  try{
   const payload=JSON.parse(text), raw=payload.messages.at(-1).content;
   assert(!raw.includes('錄入：海月')&&!raw.includes('臺版 轉自'));
   const snap=payload.model==='translation'?JSON.parse(raw.slice(raw.indexOf('{'))):readReview(raw);
   const stage=snap.check_stage||(payload.model==='translation'?'translate':'understand');
   let result;
   const record={stage,model:payload.model};
   if(stage==='translate'){
    assert.equal(payload.model,'translation');
    record.targets=snap.targets.map(t=>t.text||t.source);
    result={translations:snap.targets.map((t,i)=>{
     const original=record.targets[i].trim();assert(map.has(original),original);
     return {id:t.id,text:map.get(original)};
    })};
    for(const key of payload.response_format?.json_schema?.schema?.required||[]){
     if(!(key in result))result[key]=[];
    }
   }else if(stage==='understand'){
    assert.equal(payload.model,'understanding');
    record.units=snap.draft_chapters.flatMap(c=>c.units.map(u=>u.unit_id));
    result={contract_version:'entity-relations-v3',outline:'',
     chapters:snap.draft_chapters.map(c=>({chapter:c.chapter,summary:''})),
     entities:[],aliases:[],relations:[],uncertainties:[],evidence:[],claims:[],summary_sentences:[],patches:[]};
   }else{
    assert.equal(payload.model,stage==='audit'?'audit':'understanding');
    const units=snap.draft_chapters.flatMap(c=>c.units);
    record.units=snap.check_items.map(i=>i.unit_id);
    result={decisions:snap.check_items.map(i=>{
     const row=units.find(u=>u.unit_id===i.unit_id);
     return {id:i.id,target_version:i.target_version,verdict:'approved',reason:'僅驗證覆蓋範圍',
      evidence:{unit_id:i.unit_id,quote:row.source_text.slice(0,16)}};
    })};
   }
   calls.push(record);
   const send=()=>finish({model:payload.model,choices:[{finish_reason:'stop',message:{content:JSON.stringify(result)}}]});
   if(stage==='understand'&&calls.filter(c=>c.stage==='understand').length===1)release=send;else send();
  }catch(e){errors.push('Fixture: '+e.message.slice(0,128)+' / '+JSON.parse(text).messages.at(-1).content.slice(0,445));res.statusCode=422;finish({error:{message:e.message}});}
 });
});
async function open(){
 app=await electron.launch({executablePath:process.env.EPUB_TEST_ELECTRON||path.join(root,'.runtime/electron/electron.exe'),cwd:root,
  args:[root,'--disable-backgrounding-occluded-windows','--disable-renderer-backgrounding'],
  env:{...process.env,EPUB_DATA_DIR:dir,EPUB_TEST_IMPORT:source,EPUB_TEST_EXPORT:dest},timeout:30000});
 page=await app.firstWindow();page.setDefaultTimeout(6700);
 page.on('pageerror',e=>errors.push(e.message));
 page.on('dialog',async d=>d.accept());
 await app.evaluate(({BrowserWindow,screen})=>{
  const w=BrowserWindow.getAllWindows()[0];w.webContents.setBackgroundThrottling(false);w.unmaximize();
  w.setBounds({x:Math.min(...screen.getAllDisplays().map(d=>d.bounds.x))-3100,y:0,width:1340,height:940});
 });
 await page.getByRole('heading',{name:'今天想處理哪一本書？'}).waitFor();
}
async function quit(){
 if(!app)return;
 const closed=page.waitForEvent('close');
 await app.evaluate(({BrowserWindow})=>BrowserWindow.getAllWindows()[0].close());
 await closed;await app.close();app=null;
}
async function configure(){
 await click('模型設定');
 for(const id of ['translation','understanding','audit']){
  const card=page.locator('.role-profile[data-role="'+id+'"]');
  await card.locator('select[aria-label$="服務"]').selectOption('chat');
  const input=label(id+' API網址');
  if(!await input.isVisible())await card.locator('summary').first().click();
  await input.fill('http://127.0.0.1:'+service.address().port+'/v1');
  if(id!=='translation')await card.getByLabel('模型閱讀格式').selectOption('json');
  await card.getByLabel('模型名稱',{exact:true}).fill(id);
 }
 await click('儲存設定');
 await page.locator('.role-profile').first().waitFor({state:'detached'});
}
async function run(){
 await new Promise(r=>service.listen(0,'127.0.0.1',r));
 await open();
 await click('匯入 EPUB 或 TXT');await click('選擇 EPUB 或 TXT（可多選）');
 await label('系列名稱').fill('潮の合図');
 await label('建立翻譯工作').check();
 await click('查看清理對照');await page.getByRole('dialog',{name:'清理前後對照'}).waitFor();await shot('01-cleanup');
 await click('套用到預覽');await click('檢查整理預覽');
 await click('建立系列工作專案（1 本）');await click('開啟系列');await click('開啟工作區');
 await label('翻譯處理方式').waitFor();mark('import');
 await configure();
 mark('profiles');
 if(sampling){
  const menu=page.locator('.review-policy details > summary');
  await menu.click();
  assert.equal(await label('複查範圍').inputValue(),'full');
  await label('複查範圍').selectOption('selective');
  await label('低風險抽查比例').selectOption('20');
  await label('追加複查目前段落').check();
  await shot('02-sampling');
  await menu.click();
 }
 await click('上下文預覽');await click('關閉上下文預覽');
 await button('開始翻譯 1 章').waitFor();
 assert((await page.locator('.work-model-summary').innerText()).includes('translation'));
 await shot('02-plan');mark('preview');
 await click('開始翻譯 1 章');
 const until=Date.now()+9500;
 while(!release&&!errors.length&&Date.now()<until)await page.waitForTimeout(80);
 assert(release,'No analysis: '+JSON.stringify(errors).slice(0,270));
 await click('本階段完成後暫停');release();release=null;
 await button('依原設定繼續').waitFor();mark('pause');await shot('03-pause');
 await quit();await open();await click('開啟書庫');
 await page.locator('.tree-toggle').first().click();
 await page.locator('.tree-shelf-card .book-card').first().click();
 await click('開啟工作區');
 await click('依原設定繼續');
 await button('查看本次結果').waitFor({timeout:12500});
 mark('resume');await shot('04-done');
 assert.deepEqual(calls.filter(c=>c.stage!=='translate').map(c=>c.stage),['understand','audit','recheck']);
 assert.deepEqual(calls.filter(c=>c.stage==='translate').flatMap(c=>c.targets),[...map.keys()]);
 if(sampling){
  assert(calls.at(-1).units.length<calls.at(-2).units.length);
  assert(calls.at(-1).units.includes(calls.at(-2).units[0]));
 }else assert.deepEqual(calls.at(-1).units,calls.at(-2).units);
 await click('進度');await click('查看審核紀錄');
 await page.getByRole('dialog',{name:'四階段審核紀錄'}).waitFor();await shot('05-both-checks');
 if(sampling){
  const history=await page.getByRole('dialog',{name:'四階段審核紀錄'}).innerText();
  assert.match(history,/依抽查設定完成，1 段僅經首查/);
  assert.doesNotMatch(history,/本章所選模型檢查通過/);
  const menu=page.locator('.selection-record');
  await menu.locator('summary').click();
  assert.match(await menu.innerText(),/僅經首查/);
  assert.match(await menu.innerText(),/人工追加/);
  assert.equal(await menu.locator('.selection-row').count(),calls.at(-2).units.length);
  await shot('06-selection');await click('關閉審核紀錄');await click('收起工作工具');
  const options=page.locator('.review-policy details > summary');
  await options.click();
  assert.equal(await label('複查範圍').inputValue(),'selective');
  await label('複查範圍').selectOption('full');
  await options.click();
  await button('開始翻譯 1 章').waitFor();
  const offset=calls.length;
  await click('開始翻譯 1 章');
  await page.waitForFunction(()=>document.querySelector('.work-request-bar')?.innerText.includes('查看本次結果'));
  await page.waitForTimeout(350);
  const delta=calls.slice(offset);
  assert(delta.length&&delta.every(c=>c.stage==='recheck'),JSON.stringify(delta.map(c=>c.stage)));
  const seen=[...calls[offset-1].units,...delta.flatMap(c=>c.units)];
  assert.deepEqual(seen.sort(),[...calls[offset-2].units].sort());
  assert.deepEqual(errors,[]);
  mark('sampling-and-top-up');await shot('07-upgraded');await quit();return;
 }
 await click('關閉審核紀錄');await click('收起工作工具');
 mark('review');
 const editor=label('譯文編輯');
 await editor.waitFor();const before=await editor.inputValue();
 assert.equal(before.trim(),'第一章 潮汐的信號');
 await editor.fill('第一章 潮聲的暗號');await click('保存人工稿');
 await page.getByText('人工選稿',{exact:true}).waitFor();
 await click('確認目前譯稿並定案');
 await page.getByText(/已記錄此版本的人工確認/).waitFor();
 mark('manual');
 await page.locator('details.workspace-menu summary').click();
 await click('匯出閱讀成品');
 const preview=page.getByLabel('匯出品質摘要');
 await preview.waitFor();
 const split=await page.getByLabel('出版檢查').count()>0;
 if(split){
  await preview.getByText('正文待確認 0 項 · 執行中工作 0 個',{exact:true}).waitFor();
  assert.match(await page.getByLabel('出版檢查').innerText(),/3／3 段/);
  assert.equal(await page.getByLabel(/我確認以目前已保存版本建立成品/).count(),0);
 }else{
  await page.getByText(/待人工驗證 [0-9]+ 項 · 執行中工作 0 個/).waitFor();
 }
 await shot('06-export');
 if(!split&&legacy){
  await page.getByText(/待人工驗證 1 項/).waitFor();
  await page.getByLabel(/我確認以目前已保存版本建立成品/).check();
 }else if(!split){
  await page.getByText(/待人工驗證 0 項/).waitFor();
 }
 await label('版本名稱（選填）').fill('潮汐校閱本');
 await click('以已保存版本建立閱讀成品');await click('開始閱讀');
 await page.locator('.edition-reader').getByText('唯讀成品',{exact:true}).waitFor();
 await page.getByText('第一章 潮聲的暗號',{exact:true}).first().waitFor();
 assert.equal(await label('譯文編輯').count(),0);
 await shot('07-immutable');mark('edition');
 await click('開啟來源專案');await click('開啟工作區');
 await click('版本紀錄');
 await page.locator('article.revision').filter({hasText:'第一章 潮汐的信號'}).getByRole('button',{name:'選用這一版'}).click();
 await page.waitForFunction(()=>document.querySelector('[aria-label="譯文編輯"]')?.value.trim()==='第一章 潮汐的信號');
 mark('restore');
 await quit();await open();await click('開啟書庫');
 await page.locator('.book-card').filter({hasText:'潮汐校閱本'}).click();
 await page.locator('.edition-reader').getByText('第一章 潮聲的暗號',{exact:true}).first().waitFor();
 assert.equal(await label('譯文編輯').count(),0);
 assert.equal(calls.length,6);assert.deepEqual(errors,[]);
 mark('reopen');await quit();
}
run().catch(async e=>{
 console.error(e.message,errors.slice(0,3),calls.map(c=>c.stage));if(page&&!page.isClosed()){await summary();await shot('error');}
 process.exitCode=1;
}).finally(async()=>{
 if(release)release();
 if(app)await app.close();
 service.closeAllConnections();service.close();
 fs.writeFileSync(path.join(dir,'trace.json'),JSON.stringify({calls,errors,steps},null,2));
});
