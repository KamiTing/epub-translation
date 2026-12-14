// Windows desktop acceptance. All book content and provider responses are synthetic.
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),http=require('node:http');
const assert=require('node:assert/strict');
const {execFileSync}=require('node:child_process');
const {_electron:electron}=require('playwright-core');
const root=process.env.EPUB_APP_ROOT||path.resolve(__dirname,'..');
const stage=process.argv[2]||'all';
const dir=process.env.EPUB_E03B_DIR||fs.mkdtempSync(path.join(os.tmpdir(),'workshop-e03b-'));
if(!fs.existsSync(dir))fs.mkdirSync(dir);
const marker=path.join(dir,'synthetic-e03b');
if(!fs.readdirSync(dir).length)fs.writeFileSync(marker,'isolated');
assert.equal(fs.readFileSync(marker,'utf8'),'isolated');
const source=path.join(dir,'input','霧笛航路.epub'),txt=path.join(dir,'input','外傳.txt'),dest=path.join(dir,'上卷.epub');
const progress=path.join(dir,'trace.json');
const state=fs.existsSync(progress)?JSON.parse(fs.readFileSync(progress,'utf8')):{steps:[],calls:[]};
const {calls,steps}=state,errors=[];
if(stage==='all')assert(!steps.length,'Use an empty synthetic library for a complete run.');
const env={...process.env,EPUB_DATA_DIR:dir,PYTHONUTF8:'1',PYTHONDONTWRITEBYTECODE:'1'};
const setup=arg=>execFileSync(path.join(root,'.runtime/python/Scripts/python.exe'),['-B',path.join(__dirname,'volume_sample.py'),arg],{cwd:root,env,encoding:'utf8',windowsHide:true});
const button=name=>page.getByRole('button',{name,exact:typeof name==='string'}).first();
const label=name=>page.getByLabel(name,{exact:true}).first();
const click=name=>button(name).click();
const read=route=>page.evaluate(p=>window.epub.api('GET',p),route);
const shot=name=>page.screenshot({scale:'css',path:path.join(dir,name+'.png')});
let page,app,release,started=performance.now();
function mark(name){
 steps.push({name,seconds:+((performance.now()-started)/1000).toFixed(2)});
 console.log(name,steps.at(-1).seconds,'s');
 started=performance.now();
 fs.writeFileSync(progress,JSON.stringify(state,null,2));
}
async function open(){
 app=await electron.launch({executablePath:path.join(root,'.runtime/electron/electron.exe'),cwd:root,
  args:[root,'--disable-backgrounding-occluded-windows','--disable-renderer-backgrounding','--window-position=-5100,0'],
  env:{...env,EPUB_TEST_IMPORT:source,EPUB_TEST_EXPORT:dest},timeout:30000});
 await app.evaluate(({BrowserWindow,screen,app})=>{
  function place(w){w.setFocusable(false);w.setSkipTaskbar(true);w.webContents.setBackgroundThrottling(false);w.unmaximize();
   w.setBounds({x:Math.min(...screen.getAllDisplays().map(d=>d.bounds.x))-3100,y:0,width:1430,height:980});}
  app.on('browser-window-created',(_,w)=>place(w));BrowserWindow.getAllWindows().forEach(place);
 });
 page=await app.firstWindow();page.setDefaultTimeout(8000);
 page.on('pageerror',e=>errors.push(e.message));
 page.on('dialog',async d=>d.accept());
 await page.getByRole('heading',{name:'今天想處理哪一本書？'}).waitFor();
}
async function quit(){
 if(!app)return;
 const closed=page.waitForEvent('close');
 await app.evaluate(({BrowserWindow})=>BrowserWindow.getAllWindows()[0].close());
 await closed;await app.close();app=null;
}
async function importWorks(){
 if(!fs.existsSync(source))setup('prepare');
 await open();
 const works=await read('/books');
 if(!works.length){
  await click('匯入 EPUB 或 TXT');await click('選擇 EPUB 或 TXT（可多選）');
  await button('指定來源與對照').waitFor();
  await label('系列名稱').fill('霧港紀行');
  await click('指定來源與對照');
 }else{
  await openSeries();
 }
 for(let i=works.length;i<2;i++){
  if(i){
   await app.evaluate(({app},file)=>{process.env.EPUB_TEST_IMPORT=file;},txt);
   await click('加入檔案');
  }
  await button('儲存來源').waitFor();await click('Web 版');
  await label('用途').selectOption('body');await label('語言').selectOption('ja');
  await click('儲存來源');await click('為此範圍建立翻譯工作');
  await button('開啟已建立的工作').waitFor();
  assert.equal((await read('/books')).length,i+1);
 }
 await shot('01-import');
 assert.equal((await read('/jobs')).length,0);
 await quit();mark('import');
}
async function openSeries(){
 await click('開啟書庫');await page.getByRole('tab',{name:'工作專案',exact:true}).click();await page.locator('.tree-shelf-card .book-card').first().click();
 await click('來源與對照');await button('編輯來源').waitFor();
}
async function reference(){
 Object.assign(state,JSON.parse(setup('reference')));mark('approved-fixture');
}


async function shelf(){
 await click('開啟書庫');await page.getByRole('tab',{name:'工作專案',exact:true}).click();
 const toggle=page.locator('.tree-toggle').first();await toggle.waitFor();
 if(await toggle.getAttribute('aria-expanded')!=='true')await toggle.click();
 await page.locator('.tree-link').first().waitFor();
}
async function workspace(){
 await shelf();await page.locator('.tree-link').first().click();
 await label('翻譯處理方式').waitFor();
}
async function guide(n,value,allow){
 await click('卷內設定');
 const modal=page.locator('dialog[open]');
 await modal.locator('select').first().selectOption({index:n});
 await modal.locator('textarea').fill(value);
 await modal.getByRole('checkbox').setChecked(allow);
 await click('儲存本卷設定');await modal.waitFor({state:'hidden'});
}
async function split(){
 await open();await workspace();
 const books=await read('/library/series');
 const works=(await read('/library/series/'+books[0].id+'/sources')).works;
 const first=works.find(x=>x.sections.length===3);
 assert(first, JSON.stringify(works.map(w=>w.sections.map(v=>v.title))));
 state.a=first.book;state.b=works.find(w=>w!==first).book;state.series=books[0].id;
 if((await read('/books/'+state.a+'/volumes')).volumes.length===1){
  await click('管理分卷');await label('新卷起始章節').selectOption({index:2});await click('從這章分卷');
  await label('卷名 1').fill('上卷 港灣');await label('卷名 2').fill('下卷 群島');
  await click('預覽影響');await page.locator('.volume-impact').waitFor();
  await click('儲存分卷');await page.locator('dialog[open]').waitFor({state:'hidden'});
 }
 assert.deepEqual((await read('/books/'+state.a+'/volumes')).volumes.map(v=>v.chapters),[[0,1],[2]]);
 await guide(0,'上卷指引：霧笛用低鳴。',true);
 await guide(1,'下卷指引：巡航用慢行。',true);
 const editor=label('譯文編輯');
 if((await editor.inputValue()).trim()!=='第一章 海港清晨'){
  await editor.fill('第一章 海港清晨');await click('保存人工稿');
  await page.getByText('人工選稿',{exact:true}).waitFor();
  await click('確認目前譯稿並定案');
  await page.getByText(/已記錄此版本的人工確認/).waitFor();
 }
 await shot('02-manual');await quit();mark('split-and-human-lock');
}
async function choose(){
 await open();await shelf();await click('選取翻譯範圍');
 const box=page.locator('dialog[open]');
 await label('選取整個系列').check();
 await box.getByText(/2 個工作檔 · /).waitFor();
 await click('清除勾選');
 const volumes=box.locator('.hier-volume');
 await volumes.nth(0).locator('input').first().check();
 for (const i of [1,2]){
  const head=volumes.nth(i).locator('button').first();
  if(await head.getAttribute('aria-expanded')==='false')await head.click();
 }
 await volumes.nth(1).locator('input[aria-label^="整章"]').first().check();
 await volumes.nth(2).locator('button[aria-label^="顯示段落"]').first().click();
 await volumes.nth(2).locator('.hier-parts input').nth(1).check();
 await box.getByText(/2 個工作檔 · /).waitFor();await shot('03-selection');
 console.log('Selected',await box.locator('footer').innerText());
 await click('套用範圍');
 await label('翻譯處理方式').waitFor();
 await page.locator('.series-queue').first().waitFor();
 await page.locator('.series-queue summary').click();await shot('04-queue');
 assert.equal((await read('/books/'+state.b+'/pipeline')).length,0);
 await quit();mark('selection');
}

const pairs=[
 ['光は港に立った。海は静かだった。','光站在港口。海面一片平靜。'],
 ['次の灯台へ','前往下一座燈塔'],['第二章 白い灯台','第二章 白色燈塔'],
 ['月島ひかりは灯台の扉を開けた。','小光推開燈塔的門。'],
 ['第三章 遠い島','第三章 遠方的島嶼'],['月島ひかりは港を出て遠い島へ向かった。','小光離港前往遠方的島嶼。'],
 ['鳴き声が聞こえた。夏の花が咲いた。','傳來一陣啼聲。夏花開了。']
];
const memory='港口的海面平靜。';
const upper='霧笛用低鳴',lower='巡航用慢行';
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
   const wire=JSON.stringify(payload);
   const mentions={upper:wire.includes(upper),lower:wire.includes(lower),reference:wire.includes('月島光'),
    example:wire.includes('月島光走到星砂塔前'),memory:wire.includes(memory)};
   const snap=payload.model==='translation'?JSON.parse(raw.slice(raw.indexOf('{'))):readReview(raw);
   const stage=snap.check_stage||(payload.model==='translation'?'translate':'understand');
   let result;
   const record={stage,model:payload.model,mentions,bytes:Buffer.byteLength(text)};
   if(stage==='translate'){
    assert.equal(payload.model,'translation');
    record.targets=snap.targets.map(t=>t.text||t.source);
    result={translations:snap.targets.map((t,i)=>{
     const original=record.targets[i].trim();const pair=pairs.find(([src])=>original.includes(src));
     assert(pair,'Unexpected target '+original);
     return {id:t.id,text:original.replace(pair[0],pair[1])};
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
    const unit=snap.draft_chapters[0].units.find(u=>u.source_text.startsWith('光は港に立った。'));
    if(unit){
     const quote='光は港に立った。海は静かだった。';
     result.outline=memory;result.chapters[0].summary=memory;
     result.evidence=[{id:'e1',unit_id:unit.unit_id,start_cp:0,end_cp:[...quote].length,quote}];
     result.claims=[{id:'c1',kind:'event',subject:'光',object:'港口',statement:memory,
                     certainty:'explicit',evidence_refs:['e1']}];
     result.summary_sentences=[{id:'s1',chapter:0,text:memory,claim_refs:['c1']}];
    }
   }else{
    assert.equal(payload.model,stage==='audit'?'audit':'understanding');
    const units=snap.draft_chapters.flatMap(c=>c.units);
    record.units=snap.check_items.map(i=>i.unit_id);
    result={decisions:snap.check_items.map(i=>{
     const ev=i.value?.evidence;
     const row=units.find(u=>u.unit_id===(i.unit_id||ev?.unit_id))||units.find(u=>u.source_text.includes('光は港に立った。'));
     return {id:i.id,target_version:i.target_version,verdict:'approved',reason:'合成資料核對',
      evidence:{unit_id:row.unit_id,quote:ev?.quote||row.source_text.slice(0,16)}};
    })};
   }
   calls.push(record);
   fs.writeFileSync(path.join(dir,'outgoing-'+calls.length+'.json'),text);
   const send=()=>finish({model:payload.model,choices:[{finish_reason:'stop',message:{content:JSON.stringify(result)}}]});
   if(stage==='understand'&&calls.filter(c=>c.stage==='understand').length===1)release=send;else send();
  }catch(e){errors.push('Fixture: '+e.message.slice(0,128)+' / '+JSON.parse(text).messages.at(-1).content.slice(0,445));res.statusCode=422;finish({error:{message:e.message}});}
 });
});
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

async function listen(){
 if(service.listening)return;
 await new Promise((r,reject)=>{service.once('error',reject);service.listen(state.port||0,'127.0.0.1',r);});
 state.port=service.address().port;
}
const pipeline=async id=>(await read('/books/'+id+'/pipeline'))[0];
async function pause(){
 await listen();await open();await workspace();
 await configure();
 await button(/^開始翻譯 [0-9]+ 段$/).waitFor();
 assert.match(await page.locator('.work-model-summary').innerText(),/translation/);
 await page.locator('.hier-preview summary').filter({hasText:'跨卷接續'}).click();
 await shot('05-preview');
 await click(/^開始翻譯 [0-9]+ 段$/);
 const until=Date.now()+11000;
 while(!release&&!errors.length&&Date.now()<until)await page.waitForTimeout(80);
 assert(release,'No analysis, check fixture');
 await click('本卷完成後暫停');
 await button('取消換卷暫停').waitFor();
 release();release=null;
 await button('依原設定繼續').waitFor({timeout:18000});
 await page.locator('.volume-handoff summary').first().click();
 await shot('06-boundary');
 const run=await pipeline(state.a);
 console.log('Paused',run.error,run.chapters.map(c=>[c.stage,c.state,c.error]));
 assert.deepEqual(run.chapters.map(c=>c.stage),['done','done','translate']);
 state.upperJobs=run.chapters.slice(0,2).map(c=>c.job);
 state.before=calls.length;state.run=run.id;
 assert(!await pipeline(state.b));
 console.log('Dispatches',calls.map(c=>[c.stage,c.mentions]));
 assert(!calls.some(c=>c.mentions.lower));
 assert(calls.some(c=>c.mentions.upper));
 assert(calls.some(c=>c.mentions.reference||c.mentions.example));
 assert.equal(calls.flatMap(c=>c.targets||[]).length,4);
 await quit();mark('paused');
}
async function blocked(){
 await open();await workspace();
 await page.locator('details.workspace-menu summary').click();
 await click('匯出閱讀成品');
 await page.getByLabel('出版檢查').waitFor();
 const preview=await read('/books/'+state.a+'/export-preview');
 console.log('Whole-book missing',preview.missing,'manual volume choices',await label('匯出範圍').count());
 assert.equal(preview.missing,2);
 assert(await button('以已保存版本建立閱讀成品').isDisabled());
 await shot('07-whole-blocked');await quit();mark('whole-blocked');
}

async function revoke(){
 await open();await openSeries();
 await page.locator('.src-tabs').getByRole('button',{name:/人物與術語/}).click();
 await label('審查狀態').selectOption('approved');
 await button('撤回引用').waitFor();await shot('08-reference');
 await click('撤回引用');await button('撤回引用').waitFor({state:'detached'});
 assert.equal((await pipeline(state.a)).state,'paused');
 await quit();mark('withdraw-reference');
}
async function deny(){
 await open();await workspace();
 await button('依原設定繼續').waitFor();
 await guide(1,'下卷指引：巡航用慢行。',false);
 assert.equal((await pipeline(state.a)).state,'paused');
 assert(!await pipeline(state.b));
 await shot('09-revoked');await quit();mark('revoke-and-deny');
}
async function publish(){
 await open();await workspace();
 await page.locator('details.workspace-menu summary').click();await click('匯出閱讀成品');
 await label('匯出範圍').selectOption({index:1});
 await page.getByLabel('出版檢查').getByText(/5／5 段/).waitFor();
 const ack=page.getByLabel(/我確認以目前已保存版本建立成品/);
 if(await ack.count())await ack.check();
 await label('版本名稱（選填）').fill('港灣定稿');await shot('10-volume');
 await click('以已保存版本建立閱讀成品');await button('開始閱讀').waitFor();
 const result=(await read('/editions')).find(e=>e.title==='港灣定稿');
 assert(result);state.edition=result.id;
 const detail=await read('/editions/'+result.id);
 console.log('Frozen',detail.publication,detail.chapters.map(c=>c.title));
 assert.equal(detail.publication.total,5);
 assert.equal(detail.publication.state,'verified');
 assert.equal(detail.chapters.length,2);
 assert.equal((await pipeline(state.a)).state,'paused');
 assert(!await pipeline(state.b));
 await click('開始閱讀');
 await page.locator('.edition-reader').getByText('唯讀成品',{exact:true}).waitFor();
 await page.getByText('第一章 海港清晨',{exact:true}).first().waitFor();
 assert.equal(await label('譯文編輯').count(),0);
 await shot('11-read');await quit();mark('publish-only-upper');
}
async function resume(){
 await listen();await open();await workspace();
 await button('依原設定繼續').waitFor();await click('依原設定繼續');
 await resumed();
}
async function resumed(){
 if(!app){await open();await workspace();}
 await button('查看本次結果').waitFor({timeout:18000});
 const done=await pipeline(state.a);
 const next=calls.slice(state.before);
 console.log('Resumed',done.state,done.chapters.map(c=>[c.stage,c.state]),next.map(c=>[c.stage,c.mentions]));
 assert.equal(done.id,state.run);
 assert.deepEqual(done.chapters.slice(0,2).map(c=>c.job),state.upperJobs);
 assert.deepEqual(done.chapters.map(c=>c.stage),['done','done','done']);
 assert(!await pipeline(state.b));
 assert.equal(next.length,5);
 assert.equal(next.flatMap(c=>c.targets||[]).length,2);
 // Local-only chat still has the lower note. Upper notes, examples and facts
 // derived from the protected upper note cannot be republished as background.
 assert(next.every(c=>c.mentions.lower));
 assert(!next.some(c=>c.mentions.upper||c.mentions.reference||c.mentions.example||c.mentions.memory));
 const visit=done.handoff.visits[1];
 assert.equal(visit.checks.prior,2);
 assert.equal(visit.checks.memory_chapters,0);
 state.after=calls.length;
 await shot('12-resumed');await quit();mark('resume-only-lower');
}
async function separate(){
 await listen();await open();await shelf();await page.locator('.tree-link').last().click();
 await label('翻譯處理方式').waitFor();
 assert(!await pipeline(state.b));await configure();
 await page.locator('.hier-preview').getByText(/已選 1 段/).waitFor();
 await button('開始翻譯 1 段').waitFor();
 assert.match(await page.locator('.work-model-summary').innerText(),/translation/);
 await shot('13-second-work');await click('開始翻譯 1 段');
 await button('查看本次結果').waitFor({timeout:18000});
 const result=await pipeline(state.b);
 assert.equal(result.chapters.length,1);
 assert.equal(result.chapters[0].stage,'done');
 const other=calls.slice(state.after);
 console.log('TXT only',result.state,other.map(c=>[c.stage,c.mentions]));
 assert.deepEqual(other.flatMap(c=>c.targets||[]).map(t=>t.trim()),[pairs.at(-1)[0]]);
 assert(!other.some(c=>Object.values(c.mentions).some(Boolean)));
 assert.equal((await pipeline(state.a)).id,state.run);
 await shot('14-txt');await quit();mark('separate-confirmation');
}
async function restore(){
 await open();await workspace();
 const editor=label('譯文編輯');await editor.waitFor();
 const old='第一章 海港清晨',change='第一章 海港晨光';
 assert.equal((await editor.inputValue()).trim(),old);
 await editor.fill(change);await click('保存人工稿');
 await page.getByText('人工選稿',{exact:true}).waitFor();
 await click('版本紀錄');
 await page.locator('article.revision').filter({hasText:change}).first().waitFor();
 const text=JSON.stringify(await read('/editions/'+state.edition+'/read?chapter=0'));
 assert(text.includes(old)&&!text.includes(change));
 await shot('15-versions');
 await page.locator('article.revision').filter({hasText:old}).getByRole('button',{name:'選用這一版'}).click();
 await page.waitForFunction(()=>document.querySelector('[aria-label="譯文編輯"]')?.value.trim()==='第一章 海港清晨');
 await quit();mark('restore');
}
async function reopen(){
 await open();await click('開啟書庫');
 await page.getByRole('tab',{name:'閱讀成品',exact:true}).click();
 await page.locator('.book-card').filter({hasText:'港灣定稿'}).click();
 await page.locator('.edition-reader').getByText('第一章 海港清晨',{exact:true}).first().waitFor();
 assert.equal(await label('譯文編輯').count(),0);
 await shot('16-reopen');await quit();mark('reopen');
}
async function verify(){
 console.log('Receipt and EPUB evidence',JSON.parse(setup('verify')));
}
async function run(){
 console.log('Isolated E03b',dir);
 const tasks={importWorks,split,reference,choose,pause,blocked,revoke,deny,publish,resume,separate,restore,reopen,verify};
 for (const s of (stage==='all'?Object.keys(tasks):stage.split(',')))await (s==='resumed'?resumed:tasks[s])();
 assert.deepEqual(errors,[]);
}
run().catch(async e=>{
 console.error(e.stack,errors.slice(0,3));
 if(page&&!page.isClosed()){
  console.error((await page.locator('body').innerText()).slice(-1350));
  await shot('last-error');
 }
 process.exitCode=1;
}).finally(async()=>{
 if(release)release();
 if(app)await app.close();
 service.closeAllConnections();service.close();
 fs.writeFileSync(progress,JSON.stringify(state,null,2));
});
