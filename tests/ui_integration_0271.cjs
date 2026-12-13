// Two pre-0.27.1 conflicting documents, handled entirely through the desktop UI.
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const {execFileSync}=require('node:child_process');
const {_electron:electron}=require('playwright-core');
const root=path.resolve(__dirname,'..');
const dir=fs.mkdtempSync(path.join(os.tmpdir(),'workshop-0271-'));
console.log('Isolated readiness check',dir);
execFileSync(path.join(root,'.runtime/python/Scripts/python.exe'),['-B','-c',String.raw`
import sys
from pathlib import Path
from unittest.mock import patch
sys.path[:0]=['tests','core']
import test_parallel_memory as f
from series_workshop import Workshop
from store import Store
c=f.Cases()
c.root=Path(sys.argv[1])/'inputs'
c.root.mkdir()
c.s=Store(sys.argv[1]);c.w=Workshop(c.s);c.sid='new'
left=c.make('第一卷 序章\n小雅今天站在塔前。\n\n十年後，小雅成了旅店主人。\n')
right=c.make('第一卷 序章\n小雅今天站在塔前。\n十年后，小雅成了旅店主人。\n第一卷 第一章\n小雅在塔里找到了星砂。\n十年后，小雅回到了旅店。\n','zh-Hans')
a=c.pair(left,right)
c.save_groups(a,[1,2])
c.params['right']=f.bounds(right)['last']
b=f.align.preview(c.s,c.sid,c.params)
b['groups']=[dict(left=[x['id']],right=[y['id']],state='pending') for x,y in zip(b['left'],b['right'])]
with patch.object(f.align,'records',return_value=[]):c.save_groups(b,[1])
c.work()
c.s.db.close()
`,dir],{cwd:root,env:{...process.env,EPUB_DATA_DIR:path.join(dir,'fixture-env'),PYTHONUTF8:'1'},windowsHide:true});
let app,page;
const errors=[];
const button=name=>page.getByRole('button',{name,exact:true}).first();
const label=name=>page.getByLabel(name,{exact:true}).first();
async function run(){
 app=await electron.launch({executablePath:path.join(root,'.runtime/electron/electron.exe'),cwd:root,
   args:[root,'--disable-backgrounding-occluded-windows','--disable-renderer-backgrounding'],
   env:{...process.env,EPUB_DATA_DIR:dir},timeout:30000});
 page=await app.firstWindow();
 page.on('pageerror',e=>errors.push(e.message));
 page.setDefaultTimeout(11000);
 await app.evaluate(({BrowserWindow,screen})=>{
  const w=BrowserWindow.getAllWindows()[0];
  w.webContents.setBackgroundThrottling(false);
  w.unmaximize();
  w.setBounds({x:Math.min(...screen.getAllDisplays().map(d=>d.bounds.x))-2700,y:0,width:1180,height:900});
 });
 await button('開啟書庫').click();
 await page.locator('.workshop-series-shelf button').filter({hasText:'星塔'}).click();
 await button('來源與對照').click();
 await page.locator('.src-tabs').getByRole('button',{name:/配對範圍/}).click();
 await page.getByText(/2 組重複配對/).waitFor();
 await button('核對段落').click();
 await label('右欄章節').selectOption({index:2});
 await button('只看重複配對').click();
 await page.getByText('重複配對，已暫停引用',{exact:true}).waitFor();
 assert.equal(await page.locator('.align-group').count(),1);
 assert.equal(await page.locator('.align-group.conflict').count(),1);
 assert.equal(await button('提取已確認段落').count(),0);
 await page.screenshot({path:path.join(dir,'conflict.png')});
 await button('解除確認').click();
 await page.getByText(/本頁的重複配對已解除/).waitFor();
 await button('儲存對齊').click();
 await page.getByText(/已儲存 · 修訂 2/).waitFor();
 await label('右欄章節').selectOption({index:1});
 await button('提取已確認段落').click();
 await label('選取第 2 段').check();
 await label('選取第 3 段').check();
 await button('預覽提取內容').click();
 await page.getByText(/異常留白及時間或視角變化/).scrollIntoViewIfNeeded();
 assert.equal(await page.locator('.src-note').filter({hasText:'十年後'}).count(),1);
 assert(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth+2));
 await page.screenshot({path:path.join(dir,'boundary.png')});
 assert.deepEqual(errors,[]);
 console.log('Duplicate warning, release one confirmation, remaining pair and scene warning PASS');
}
run().catch(async e=>{
 console.error(e);
 if(page&&!page.isClosed()){
  console.error((await page.locator('body').innerText().catch(()=>'' )).slice(-1100));
  await page.screenshot({path:path.join(dir,'error.png')}).catch(()=>{});
 }
 process.exitCode=1;
}).finally(async()=>{
 if(app){
  await app.evaluate(({BrowserWindow})=>{for(const w of BrowserWindow.getAllWindows())w.destroy();}).catch(()=>{});
  await app.close().catch(()=>{});
 }
});
