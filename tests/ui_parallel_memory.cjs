// Windows desktop acceptance. Fixed synthetic files, isolated library, no model access.
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict');
const {execFileSync}=require('node:child_process');
const {_electron:electron}=require('playwright-core');
const root=path.resolve(__dirname,'..');
const dir=fs.mkdtempSync(path.join(os.tmpdir(),'workshop-c23-'));
const input=path.join(dir,'input');
fs.mkdirSync(input);
const txt=path.join(input,'星砂_正確.txt');
execFileSync(path.join(root,'.runtime/python/Scripts/python.exe'),['-B','-c',String.raw`
import sys
from pathlib import Path
sys.path[:0]=['tests','core']
from test_series_sources import SourceFixture,ref,fixture
from store import Store
from series_workshop import Workshop
f=SourceFixture()
f.root=Path(sys.argv[1])
f.s=Store(sys.argv[2]);f.w=Workshop(f.s);f.sid='new'
def source(text,lang,role):
 d=f.scan(text);d['edition']=lang;d['title']='星砂實驗'
 for a in d['areas']:
  a.update(role=role,language=lang,read=role=='reference',trusted=role=='reference',cite=role=='reference')
 return f.add(d)
def rng(r):
 a=r['areas'][0]
 return dict(ref(r),first=a['first'],last=a['last'])
left=source('第一卷 序章\n星砂塔前，艾妮絲看著遠處的海。\n「我回來了。」\n守門人向她點頭。\n','zh-Hant','reference')
right=source('第一卷 序章\n星砂塔前，艾妮丝看着远处的海。\n「我回来了。」\n守门人向她点头。\n','zh-Hans','reference')
f.save('pair',dict(origin=rng(left),target=rng(right)))
work=source('第二卷 序章\n门一开，艾妮丝又回到了星砂塔。\n她看着门旁的花朵。\n','zh-Hans','body')
f.save('publish',ref(work))
import struct,zlib
def chunk(tag,data):
 return struct.pack('>I',len(data))+tag+data+struct.pack('>I',zlib.crc32(tag+data))
row=b'\0'+bytes.fromhex('308878')*48+bytes.fromhex('f3d18a')*48
png=b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',96,64,8,2,0,0,0))
png+=chunk(b'IDAT',zlib.compress(row*64))+chunk(b'IEND',b'')
art=source(fixture({'art.png':png}),'ja','images')
f.s.db.close()
`,input,dir],{cwd:root,env:{...process.env,EPUB_DATA_DIR:path.join(dir,'fixture-env'),PYTHONUTF8:'1'},windowsHide:true});
const errors=[];
let app,page;
const button=name=>page.getByRole('button',{name,exact:true}).first();
const field=name=>page.getByLabel(name,{exact:true}).first();
const text=name=>page.getByText(name,{exact:true}).first();
const shot=name=>page.screenshot({path:path.join(dir,name+'.png')});
const call=route=>page.evaluate(p=>window.epub.api('GET',p),route);
const fit=async()=>{
 const overflow=await page.evaluate(()=>document.documentElement.scrollWidth-document.documentElement.clientWidth);
 assert(overflow<=2,'horizontal overflow '+overflow);
};
async function opener(){
 app=await electron.launch({executablePath:path.join(root,'.runtime/electron/electron.exe'),cwd:root,
   args:[root,'--disable-backgrounding-occluded-windows','--disable-renderer-backgrounding'],
   env:{...process.env,EPUB_DATA_DIR:dir,EPUB_TEST_IMPORT:txt},timeout:30000});
 page=await app.firstWindow();
 page.on('pageerror',e=>errors.push(e.message));
 page.on('dialog',dialog=>dialog.accept());
 page.setDefaultTimeout(10000);
 await app.evaluate(({BrowserWindow,screen})=>{
  const w=BrowserWindow.getAllWindows()[0];
  w.webContents.setBackgroundThrottling(false);w.unmaximize();
  w.setBounds({x:Math.min(...screen.getAllDisplays().map(d=>d.bounds.x))-2700,y:0,width:1330,height:960});
 });
 await page.getByRole('heading',{name:'今天想處理哪一本書？'}).waitFor();
}
async function close(){
 const closed=page.waitForEvent('close');
 await app.evaluate(({BrowserWindow})=>BrowserWindow.getAllWindows()[0].close());
 await closed;await app.close();app=null;
}
async function choose(file){
 await app.evaluate(({app},file)=>{process.env.EPUB_TEST_IMPORT=file;},file);
 await button('加入檔案').click();
 await button('儲存來源').waitFor();
}
async function selectBlock(name,n=1){
 const select=field(name+'段落');
 await select.locator('option').nth(n).waitFor({state:'attached'});
 await select.selectOption({index:n});
}
async function tab(name){
 await page.locator('.src-tabs').getByRole('button',{name:new RegExp(name)}).click();
}
async function openSeries(){
 await button('開啟書庫').click();
 await page.locator('.workshop-series-shelf button').filter({hasText:'星砂實驗'}).click();
 await button('來源與對照').click();
 await button('編輯來源').waitFor();
}
const http=require('node:http');
const calls=[];
const service=http.createServer(async(req,res)=>{
 res.setHeader('Content-Type','application/json');
 const model='qwen4-mtp:128k';
 if(req.url==='/health')return res.end(JSON.stringify({service:'basalt',model,loaded:true}));
 if(req.url==='/v1/models')return res.end(JSON.stringify({data:[{id:model}]}));
 if(req.url!=='/v1/chat/completions'){res.statusCode=404;return res.end('{}');}
 let text='';for await(const chunk of req)text+=chunk;
 calls.push(JSON.parse(text));
 const item={row:'1',kind:'name',form:'short',original:'艾妮丝',surface:'艾妮絲',reading:'',speaker:'',listener:'',
  subject:'',predicate:'',object:'',note:'稱呼出現在塔前。',quote:'星砂塔前，艾妮絲看著遠處的海。',original_quote:'星砂塔前，艾妮丝看着远处的海。'};
 res.end(JSON.stringify({model,choices:[{finish_reason:'stop',message:{content:JSON.stringify({items:[item]})}}],
  usage:{prompt_tokens:299,completion_tokens:81}}));
});
async function run(){
 console.log('Isolated C02/C03 library',dir);
 await new Promise(resolve=>service.listen(0,'127.0.0.1',resolve));
 await opener();await openSeries();
 await tab('配對範圍');await button('核對段落').click();
 await field('右欄章節').selectOption({index:1});
 await button('確認配對').waitFor();
 await button('與下一組合併').click();await button('拆成單段').click();
 await button('復原上一步').click();await button('復原上一步').click();
 const group=page.getByRole('region',{name:'第 2 組',exact:true});
 await group.getByRole('button',{name:'確認配對'}).click();
 await fit();await shot('01-align');
 await button('儲存對齊').click();await button('提取已確認段落').click();
 await text('本機 Qwen4 · 提取設定與推理測試').click();
 await page.locator('article[data-role=reference]').getByText('進階設定與本機測試',{exact:true}).click();
 const endpoint='http://127.0.0.1:'+service.address().port+'/v1';
 await field('reference API網址').fill(endpoint);
 await text('本機 Qwen4 · 提取設定與推理測試').click();
 await field('選取第 2 段').check();await button('預覽提取內容').click();
 await page.getByText(/本機 Qwen4 · http:/).waitFor();
 assert((await page.locator('.src-note').filter({hasText:/本機 Qwen4 · http:/}).innerText()).includes(endpoint));
 assert.equal(calls.length,0);
 await fit();await shot('02-preview');
 await button('交給本機 Qwen4 提取').click();await button('核對本次候選').click();
 assert.equal(calls.length,1);
 const packet=JSON.parse(calls[0].messages[1].content);
 assert.equal(packet.length,1);assert.equal(packet[0].target.length,1);
 assert(!JSON.stringify(packet).includes('守門人'));
 await button('核對原句與身分').click();await page.locator('dialog .ref-proof mark').first().waitFor();
 await field('歸屬身分').selectOption('new');
 await field('我已核對原句及上述疑點，未知資訊保留空白').check();
 await fit();await shot('03-approve');
 await button('核准此項').click();await button('指定引用位置').click();
 await field('引用工作').selectOption({index:1});
 await selectBlock('可見起點',1);
 assert.equal(await field('允許引用已核對的原句').isChecked(),false);
 await field('允許引用已核對的原句').check();
 await field('核准在指定位置使用，外送仍須另有授權').check();
 await button('儲存引用範圍').click();
 await button('撤回引用').waitFor();await button('預覽實際引用').click();
 await field('引用工作').selectOption({index:1});await field('預覽原文語言').selectOption('zh-Hans');
 await selectBlock('核對位置',2);
 await text('本區塊可引用 1 筆精簡對應').waitFor();
 await text('長篇理解可參考的前卷引句').waitFor();await fit();await shot('04-use');
 await field('模擬遠端派送，只檢查授權').check();
 await text('本區塊可引用 0 筆精簡對應').waitFor();await button('關閉視窗').click();
 console.log('Alignment, exact local payload, evidence, approval, reference preview and remote denial PASS');
 await tab('跨版補圖');
 await field('補圖到').selectOption({index:1});
 const verifyPicture=async()=>{
  const picture=page.locator('.art-preview img').first();
  await picture.scrollIntoViewIfNeeded();
  assert.deepEqual(await picture.evaluate(async img=>{await img.decode();return [img.naturalWidth,img.naturalHeight];}),[96,64]);
 };
 await verifyPicture();
 await field('放置方式').selectOption('before');
 await selectBlock('補圖目標',2);await button('儲存圖位').click();
 await page.getByText(/已有 1 處補圖/).waitFor();await verifyPicture();await fit();await shot('05-art');
 await button('建立唯讀成品').click();await button('閱讀新成品').waitFor();
 await button('暫藏這一處').click();await button('還原原位置').click();
 await page.getByText(/已有 1 處補圖/).waitFor();await button('撤回補圖').click();
 await page.getByText(/已有 0 處補圖/).waitFor();
 assert.equal((await call('/editions')).length,1);
 await close();await opener();await openSeries();await tab('人物與術語');
 await field('審查狀態').selectOption('approved');await button('撤回引用').waitFor();
 await app.evaluate(({BrowserWindow})=>{BrowserWindow.getAllWindows()[0].setSize(1030,790);});
 await fit();await shot('06-reopen');
 await button('撤回引用').click();await page.getByText('已指定 0 處引用範圍').waitFor();
 await button('核對原句與身分').click();await button('修正內容').click();
 await field('說明').fill('僅限簡稱');await button('儲存修正，重新核對').click();
 await page.locator('dialog').waitFor({state:'detached'});
 await field('審查狀態').selectOption('candidate');
 await button('核對原句與身分').click();await button('駁回候選').click();
 await page.locator('dialog').waitFor({state:'detached'});
 assert.equal(calls.length,1);assert.deepEqual(errors,[]);await close();
 console.log('Immutable edition, hide/restore, withdrawal, reopening, correction, rejection and narrow layout PASS');
}
run().catch(async e=>{
 console.error(e);
 if(page&&!page.isClosed()){
  console.error('Page errors',errors);
  console.error((await page.locator('body').innerText().catch(()=>'' )).slice(0,1200));
  await shot('error').catch(()=>{});
 }
 if(app)await app.evaluate(({BrowserWindow})=>{
  // Only dispose the isolated test window. A native save prompt must not hold CI open.
  for(const win of BrowserWindow.getAllWindows())win.destroy();
 }).catch(()=>{});
 if(app)await app.close().catch(()=>{});
 process.exitCode=1;
}).finally(()=>service.close());
