// E01. Inspect actual preview and protected unit navigation. No provider is started.
const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const {execFileSync}=require('node:child_process'),assert=require('node:assert/strict');
const {_electron:electron}=require('playwright-core');
const root=process.env.EPUB_APP_ROOT||path.resolve(__dirname,'..');
const dir=fs.mkdtempSync(path.join(os.tmpdir(),'waiting-'));
console.log('Isolated library:',dir);
execFileSync(path.join(root,'.runtime/python/Scripts/python.exe'),['-B','-c',`
import sys
sys.path[:0]=['tests','core']
from test_model_roles import sample,JA,profiles
import project_state
from store import Store
import review_state
s=Store(sys.argv[1])
b=s.import_book(sample('白い鳥が飛んだ。</p><p>夜明けの鐘が鳴った。</p><p>風は止んだ。',JA),'ja','source')
for u,text in zip(s.units(b,0)['items'],('白鳥飛起來了。','破曉的鐘聲響了。','風停了。')):
    s.edit(u['id'],text,0)
    review_state.verify_unit(s,u['id'],{'basis':review_state.projection(s,b)['_unit_basis'][u['id']]})
s.save_term(b,dict(kind='術語',source='夜明け',target='黎明'))
project_state.save(s,b,'setup',{'version':0,'data':{'profiles':profiles(),'language_overrides':{'0':'ja'}}})
s.db.close()
`,dir],{cwd:root,windowsHide:true,env:{...process.env,EPUB_DATA_DIR:dir,PYTHONUTF8:'1'}});
let app,p;
const errors=[];
const btn=name=>p.getByRole('button',{name,exact:true}).first();
async function test(){
 app=await electron.launch({executablePath:process.env.EPUB_TEST_ELECTRON||path.join(root,'.runtime/electron/electron.exe'),
  args:[root,'--disable-backgrounding-occluded-windows','--disable-renderer-backgrounding'],
  cwd:root,env:{...process.env,EPUB_DATA_DIR:dir}});
 p=await app.firstWindow();p.setDefaultTimeout(8000);
 p.on('pageerror',e=>errors.push(e.message));
 const resize=width=>app.evaluate(({BrowserWindow,screen},w)=>{
  const win=BrowserWindow.getAllWindows()[0];win.webContents.setBackgroundThrottling(false);win.unmaximize();
  win.setBounds({x:Math.min(...screen.getAllDisplays().map(d=>d.bounds.x))-2900,y:0,width:w,height:933});
 },width);
 await resize(1310);await btn('開啟書庫').click();await p.locator('.book-card').first().click();await btn('開啟工作區').click();
 const preview=p.locator('.hier-preview');
 await preview.getByText('暫不處理 1 個區塊 · 查看原因').click();
 assert.equal(await btn('等待人工確認').isDisabled(),true);
 assert.match(await preview.innerText(),/本次處理 0 個區塊[\s\S]+沿用或保留 2 個/);
 assert.match(await preview.innerText(),/人工定案的依據已變更/);
 await preview.screenshot({path:path.join(dir,'waiting.png')});
 await resize(810);
 // Below 850 px the chapter tree and editor occupy separate pages.
 await btn('收起章節').click();
 await preview.waitFor({state:'visible'});
 assert(await preview.evaluate(e=>e.clientWidth>0&&e.scrollWidth<=e.clientWidth+2));
 await preview.screenshot({path:path.join(dir,'narrow.png')});
 await preview.getByRole('button',{name:'查看段落'}).click();
 await resize(1310);
 await p.waitForFunction(()=>document.querySelector('[aria-label="譯文編輯"]')?.value==='破曉的鐘聲響了。');
 await btn('確認目前譯稿並定案').click();
 await preview.getByText('沿用或保留 3 個').waitFor();
 assert.equal(await btn('無需重跑').isDisabled(),true);
 assert.equal(await preview.locator('.work-waiting').count(),0);
 assert.deepEqual(errors,[]);
 console.log('Protected 1, retained 2, navigated to the right unit, confirmed and retained all 3');
}
test().catch(async e=>{console.error(e.message,errors);if(p&&!p.isClosed()){
 console.log((await p.locator('body').innerText()).slice(700,1700));}
 process.exitCode=1;
}).finally(async()=>{if(app)await app.close();});
