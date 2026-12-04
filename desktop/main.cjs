const {app,BrowserWindow,ipcMain,dialog,shell,nativeTheme}=require('electron');
nativeTheme.themeSource='dark';
const {spawn}=require('node:child_process');const path=require('node:path');const fs=require('node:fs');const readline=require('node:readline');const crypto=require('node:crypto');
const root=path.resolve(__dirname,'..');let backend,connection,window,closeGuard,quitting=false;
if(process.env.EPUB_DATA_DIR){const profile=path.resolve(process.env.EPUB_DATA_DIR,'desktop-session');fs.mkdirSync(profile,{recursive:true});app.setPath('userData',profile);}
if(!app.requestSingleInstanceLock())app.quit();
app.on('second-instance',()=>{if(window){window.show();window.focus();}});
async function request(method,route,body){
 if(!connection)throw Error('核心尚未就緒');
 if(!/^(\/imports|\/editions|\/library|\/books|\/units|\/jobs|\/changes|\/models|\/codex\/(?:login|status)|\/events|\/health)(\/|\?|$)/.test(route))throw Error('不允許的操作');
 const r=await fetch(`http://127.0.0.1:${connection.port}${route}`,{method,headers:{Authorization:`Bearer ${connection.token}`,'Content-Type':'application/json'},body:body===undefined?undefined:JSON.stringify(body)});
 const text=await r.text();let data;try{data=JSON.parse(text);}catch{throw Error(`核心回應無法解析（HTTP ${r.status}），請確認模型服務網址或查看工作紀錄。`);}if(!r.ok)throw Error(data.error||`操作失敗 ${r.status}`);return data;
}
async function importFile(file,language,grouping){
 const r=await fetch(`http://127.0.0.1:${connection.port}/imports`,{method:'POST',headers:{Authorization:`Bearer ${connection.token}`,'Content-Type':'application/json'},body:JSON.stringify({path:file,language,grouping})});const data=await r.json();if(!r.ok)throw Error(data.error);return data;
}
function startCore(){return new Promise((resolve,reject)=>{
 const python=path.join(root,'.runtime','python','Scripts','python.exe');
 backend=spawn(python,[path.join(root,'core','server.py')],{cwd:root,windowsHide:true,env:{...process.env,PYTHONIOENCODING:'utf-8'},stdio:['ignore','pipe','pipe']});
 let stderr='';backend.stderr.on('data',d=>{stderr=(stderr+d.toString()).slice(-4000);});
 const rl=readline.createInterface({input:backend.stdout});
 rl.on('line',line=>{try{const data=JSON.parse(line);if(data.port&&data.token){connection=data;resolve();}}catch{}});
 backend.on('exit',code=>{connection=null;if(!quitting&&window&&!window.isDestroyed()&&!window.webContents.isDestroyed())window.webContents.send('core-exit',code);reject(Error(`核心無法啟動：${stderr}`));});
 setTimeout(()=>{if(!connection)reject(Error('啟動核心逾時'));},15000).unref();
});}
app.whenReady().then(async()=>{
 try{await startCore();}catch(e){dialog.showErrorBox('無法啟動譯本工房',e.message);app.quit();return;}
 ipcMain.handle('api',async(e,method,route,body)=>{if(e.sender!==window.webContents||!['GET','POST'].includes(method))throw Error('未授權');return request(method,route,body);});
 ipcMain.handle('import-epub',async(e,language,sample,grouping='context')=>{
  let file;if(sample)file=path.join(root,'fixtures',(sample==='fantasy'?'fantasy-':'sample-')+(language==='ja'?'ja.epub':'zh.epub'));
  else if(process.env.EPUB_TEST_IMPORT)file=process.env.EPUB_TEST_IMPORT;
  else {const r=await dialog.showOpenDialog(window,{title:'匯入 EPUB',filters:[{name:'EPUB 電子書',extensions:['epub']}],properties:['openFile']});if(r.canceled)return null;file=r.filePaths[0];}
  return importFile(file,language,grouping);
 });
 ipcMain.handle('export-epub',async(e,bid,options)=>{
  let file=process.env.EPUB_TEST_EXPORT;
  if(!file){const r=await dialog.showSaveDialog(window,{title:'另存翻譯 EPUB',defaultPath:'翻譯稿.epub',filters:[{name:'EPUB',extensions:['epub']}]});if(r.canceled)return null;file=r.filePath;}
  const result=await request('POST',`/books/${bid}/export`,options);
  const canonical=p=>path.resolve(fs.existsSync(p)?fs.realpathSync(p):p).toLocaleLowerCase();if(result.source_path&&canonical(file)===canonical(result.source_path)||fs.existsSync(file)&&crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex')===result.source_sha256)throw Error('請另存新檔，不能覆寫原始 EPUB');
  const temp=file+'.tmp-'+crypto.randomUUID();try{fs.writeFileSync(temp,Buffer.from(result.data,'base64'),{flag:'wx'});fs.renameSync(temp,file);}finally{if(fs.existsSync(temp))fs.unlinkSync(temp);}
  return {path:file,missing:result.missing,sha256:result.sha256};
 });
 const editionCopies=new Map();
 ipcMain.handle('save-edition',async(e,id)=>{
  if(e.sender!==window.webContents||!/^[a-f0-9]{32}$/.test(id))throw Error('未授權');
  const edition=await request('GET',`/editions/${id}`);let file=process.env.EPUB_TEST_EXPORT;
  if(!file){const r=await dialog.showSaveDialog(window,{title:'另存閱讀成品副本',defaultPath:edition.title.replace(/[<>:"/\\|?*\x00-\x1f]/g,'_')+'.epub',filters:[{name:'EPUB',extensions:['epub']}]});if(r.canceled)return null;file=r.filePath;}
  const result=await request('GET',`/editions/${id}/file`);const saved=require('./editionFiles.cjs').saveCopy(file,result);editionCopies.set(id,saved.path);return saved;
 });
 ipcMain.handle('reveal-edition-copy',async(e,id)=>{if(e.sender!==window.webContents)throw Error('未授權');const file=editionCopies.get(id);if(!file||!fs.existsSync(file))throw Error('請先另存副本');shell.showItemInFolder(file);});
 ipcMain.handle('login',async()=>{const r=await request('POST','/codex/login',{});if(r.url){const u=new URL(r.url);if(u.protocol!=='https:'||!['auth.openai.com','chatgpt.com'].includes(u.hostname))throw Error('不支援的登入網址');await shell.openExternal(r.url);}return {started:!!r.url,logged_in:!!r.logged_in};});
 window=new BrowserWindow({width:1440,height:940,minWidth:1100,minHeight:720,title:'譯本工房 · 翻譯與閱讀',backgroundColor:'#101419',webPreferences:{preload:path.join(__dirname,'preload.cjs'),contextIsolation:true,nodeIntegration:false,sandbox:true,webSecurity:true}});
 window.webContents.setWindowOpenHandler(()=>({action:'deny'}));window.webContents.on('will-navigate',e=>e.preventDefault());
 closeGuard=require('./closeGuard.cjs')(window,ipcMain,dialog);
 window.removeMenu();await window.loadFile(path.join(root,'ui','index.html'));
});
app.on('window-all-closed',()=>app.quit());app.on('before-quit',async e=>{
 if(quitting||!backend)return;e.preventDefault();if(window&&!window.isDestroyed()&&!closeGuard?.isAllowed()){window.close();return;}quitting=true;
 try{if(connection)await fetch(`http://127.0.0.1:${connection.port}/shutdown`,{method:'POST',headers:{Authorization:`Bearer ${connection.token}`},signal:AbortSignal.timeout(6000)});}catch{}
 if(backend){backend.kill();backend=null;}app.quit();
});
