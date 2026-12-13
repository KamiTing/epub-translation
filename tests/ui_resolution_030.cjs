// D02/D03. Synthetic queue and a loopback fixture. No model service or private books.
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const {execFileSync}=require('node:child_process');
const {_electron:electron}=require('playwright-core');
const root=path.resolve(__dirname,'..');
const dir=fs.mkdtempSync(path.join(os.tmpdir(),'workshop-repair-030-'));
console.log('Synthetic library',dir);
execFileSync(path.join(root,'.runtime/python/Scripts/python.exe'),['-B','-c',String.raw`
import sys
sys.path[:0]=['tests','core']
from test_resolution_windows import LocalWorkflow
c=LocalWorkflow()
c.initialize(sys.argv[1])
try:
    c.configure()
    run=c.run_queue()
    assert run['state']=='completed_with_warnings',run.get('error')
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
const requests=[];
const http=require('node:http');
const fixture=http.createServer((req,res)=>{
 if(req.url!=='/v1/chat/completions'||req.method!=='POST'){res.writeHead(404).end();return;}
 let body='';req.setEncoding('utf8');req.on('data',part=>{body+=part});
 req.on('end',()=>{
  requests.push(JSON.parse(body));
  res.writeHead(200,{'Content-Type':'application/json'});
  res.end(JSON.stringify({choices:[{finish_reason:'stop',message:{content:JSON.stringify({text:'三原涼'})}}]}));
 });
});
async function run(){
 await new Promise((resolve,reject)=>fixture.once('error',reject).listen(0,'127.0.0.1',resolve));
 app=await electron.launch({executablePath:path.join(root,'.runtime/electron/electron.exe'),cwd:root,
  args:[root,'--disable-backgrounding-occluded-windows','--disable-renderer-backgrounding'],
  env:{...process.env,EPUB_DATA_DIR:dir},timeout:30000});
 page=await app.firstWindow();
 page.setDefaultTimeout(9000);
 page.on('pageerror',e=>errors.push(e.message));
 await resize(1350);
 await button('開啟書庫').click();
 await page.locator('.book-card').first().click();
 await page.evaluate(port=>localStorage.setItem('model-profile:understanding',JSON.stringify({
   backend:'chat',model:'local-fixture',base_url:'http://127.0.0.1:'+port+'/v1',protocol:'openai_chat',local_only:true,
   output_mode:'structured'
 })),fixture.address().port);
 await button('開啟工作區').click();
 await button('查看本次結果').waitFor();
 await button('進度').click();
 await button('查看審核紀錄').click();
 const dialog=page.getByRole('dialog',{name:'四階段審核紀錄'});
 await dialog.waitFor();
 const record=dialog.locator('.machine-resolution-record').filter({hasText:'機器驗證通過'}).first();
 assert.deepEqual(await record.locator('mark').allTextContents(),['涼先生','小涼']);
 assert.equal(await record.locator('pre').last().innerText(),'𠮷說：「涼先生，小涼有帶鑰匙嗎？」涼先生點頭。');
 await record.scrollIntoViewIfNeeded();
 await snap('localized');
 const graph=dialog.locator('.machine-resolution-record').filter({hasText:'人物與關係'}).last();
 assert.match(await graph.innerText(),/已保存 2 批/);
 await graph.getByText('分批紀錄',{exact:true}).click();
 const dispute=graph.locator('.graph-dispute').filter({hasText:'是否是守門人'}).first();
 await dispute.locator('summary').click();
 assert.match(await dispute.innerText(),/反證/);
 assert.match(await dispute.innerText(),/別人だった/);
 await resize(1040);
 await dispute.scrollIntoViewIfNeeded();
 await snap('citations');
 assert(await dialog.evaluate(n=>n.scrollWidth<=n.clientWidth+1));
 await button('關閉審核紀錄').click();
 await button('收起工作工具').click();
 await page.getByRole('button',{name:/機器保留疑點 \d+ 項/}).first().click();
 const issues=page.getByRole('dialog',{name:'人工驗證清單',exact:true});
 await issues.waitFor();
 await issues.getByRole('button',{name:'只修選定文字',exact:true}).first().click();
 const modal=page.getByRole('dialog',{name:'局部修正',exact:true});
 await modal.waitFor();
 assert.match(await modal.innerText(),/local-fixture/);
 assert.match(await modal.innerText(),/稱呼有歧義，需要核對說話人/);
 assert.doesNotMatch(await modal.innerText(),/顛倒了原意/);
 const quote=modal.getByLabel('要修正的原句');
 const submit=modal.getByRole('button',{name:'產生局部修正候選'});
 await quote.fill('涼先生');
 const choices=modal.getByRole('group',{name:'選擇修正位置'});
 await choices.waitFor();
 assert.equal(await choices.locator('button').count(),3);
 assert.equal(await submit.isDisabled(),true);
 await choices.getByRole('button',{name:/第 2 處/}).click();
 assert.match(await choices.innerText(),/只修改第 2 處/);
 assert(await submit.isEnabled());
 await choices.scrollIntoViewIfNeeded();
 await snap('second');
 await quote.fill('涼先生搖頭');
 assert.equal(await choices.count(),0);
 const selected=modal.locator('textarea[readonly]');
 await selected.evaluate(node=>{
  node.focus();
  const n=node.value.indexOf('涼先生搖頭');
  node.setSelectionRange(n,n+3);
  node.dispatchEvent(new Event('select',{bubbles:true}));
 });
 await modal.getByRole('button',{name:'使用框選範圍'}).click();
 await choices.waitFor();
 assert.match(await choices.innerText(),/只修改第 2 處/);
 assert(await modal.evaluate(n=>n.scrollWidth<=n.clientWidth+1));
 await submit.click();
 const adopt=modal.getByRole('button',{name:'採用這次局部修正'});
 await adopt.waitFor({timeout:18000});
 assert.equal(requests.length,1);
 const prompt=requests[0].messages[0].content;
 const spec=JSON.parse(prompt.slice(prompt.lastIndexOf('\n')+1));
 assert.equal(spec.selection.start,Array.from('𠮷聽見：「涼先生？」').length);
 assert.equal(spec.selection.text,'涼先生');
 assert.match(spec.selection.instruction,/稱呼有歧義，需要核對說話人/);
 assert.doesNotMatch(spec.selection.instruction,/顛倒了原意/);
 await adopt.scrollIntoViewIfNeeded();
 await snap('candidate');
 await adopt.click();
 await modal.waitFor({state:'hidden'});
 await button('關閉人工驗證').click();
 assert.deepEqual(errors,[]);
 console.log('D02/D03 reviewed exact edits, graph counterevidence, duplicate disambiguation, loopback candidate and adoption PASS');
}
run().catch(async e=>{
 if(page&&!page.isClosed()){
  await snap('failure').catch(()=>{});
  console.error((await page.locator('body').innerText()).slice(-1200));
 }
 console.error(e);process.exitCode=1;
}).finally(async()=>{fixture.close();if(app)await app.close();});
