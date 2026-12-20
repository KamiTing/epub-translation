// Exercise the actual legacy entry and close guard without Electron, Python or a library.
const test=require('node:test');
const assert=require('node:assert/strict');
const {EventEmitter}=require('node:events');
const {PassThrough}=require('node:stream');
const {readFileSync}=require('node:fs');
const {compileFunction}=require('node:vm');
const {createRequire}=require('node:module');
const path=require('node:path');
const host=require('../desktop/coreHost.cjs');
const {version}=require('../package.json');
const main=require.resolve('../desktop/main.cjs');
const run=compileFunction(readFileSync(main,'utf8'),['require','__dirname','process'],{filename:main});
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const info={api_version:1,library_version:9,desktop_host:'electron',desktop_version:version,
 core_version:version,core_build_id:'a'.repeat(64),build_id:'b'.repeat(64),stream_id:'fixture'};
const ready={...info,status:'ready',port:45320,token:'private-fixture'};

async function launch({primary=true,description=info,startMs,stopMs}={}){
 const app=new EventEmitter(),ipcMain=new EventEmitter(),child=new EventEmitter();
 const state={app,ipcMain,child,errors:[],requests:[],messages:[],kills:0,exits:0,loginStops:0};
 child.pid=123;
 for(const name of ['stdin','stdout','stderr'])child[name]=new PassThrough();
 child.kill=()=>{state.kills++;child.emit('exit',null);};
 const spawnProcess=(file,args,options)=>{state.spawn={file,args,options};return child;};
 const http=async (url,options)=>{
  state.requests.push({url,options});
  return {ok:true,json:async()=>description};
 };
 const event=()=>({preventDefault(){this.prevented=true;}});
 app.requestSingleInstanceLock=()=>primary;
 app.whenReady=async()=>{state.started=true;};
 state.closed=new Promise(resolve=>{
  app.quit=()=>{const e=event();app.emit('before-quit',e);if(!e.prevented){state.exits++;resolve();}};
 });
 ipcMain.handle=(name,fn)=>ipcMain.on(name,fn);
 class BrowserWindow extends EventEmitter{
  constructor(){
   super();
   state.window=this;
   this.webContents=Object.assign(new EventEmitter(),{
    setWindowOpenHandler(){},isDestroyed:()=>this.isDestroyed(),
    send:(...args)=>state.messages.push(args),
   });
  }
  removeMenu(){}
  async loadFile(){}
  isDestroyed(){return !!this.destroyed;}
  close(){
   const e=event();
   this.emit('close',e);
   if(!e.prevented){this.destroyed=true;this.emit('closed');app.emit('window-all-closed');}
  }
 }
 const dialog={showErrorBox:(_,message)=>state.errors.push(message),showMessageBox:async()=>({response:0})};
 const modules={
  electron:{app,ipcMain,dialog,BrowserWindow,nativeTheme:{}},
  './antigravityLogin.cjs':{createLogin:()=>({stop(){state.loginStops++;}})},
  './coreHost.cjs':{...host,startCore:(root,onExit)=>host.startCore(root,onExit,{spawnProcess,http,startMs,stopMs})},
 };
 run(name=>modules[name]??createRequire(main)(name),path.dirname(main),{env:{}});
 await tick();
 return state;
}

test('a second instance returns before whenReady or spawn',async()=>{
 const s=await launch({primary:false});
 assert.equal(s.exits,1);
 assert.equal(s.started,undefined);
 assert.equal(s.spawn,undefined);
});

test('wait for handshake and live identity, save before shutdown, wait for process exit',async()=>{
 let confirm;
 const s=await launch({description:new Promise(resolve=>{confirm=resolve;})});
 const {env,stdio}=s.spawn.options;
 assert.deepEqual(stdio,['pipe','pipe','pipe']);
 assert.deepEqual(['HOST','VERSION','API','LIBRARY','WATCH'].map(key=>env['EPUB_DESKTOP_'+key]),
  ['electron',version,'1','9','stdin']);
 const line=JSON.stringify(ready);
 s.child.stdout.write(line.slice(0,32));
 assert.equal(s.requests.length,0);
 s.child.stdout.write(line.slice(32)+'\r\nextra output\n');
 await tick();
 assert.equal(s.window,undefined);
 assert.equal(s.requests[0].url,'http://127.0.0.1:45320/desktop/v1');
 confirm(info);
 await tick();
 assert.ok(s.window);
 const saved=ok=>{
  const [event,id]=s.messages.at(-1);
  assert.equal(event,'save-before-close');
  s.ipcMain.emit('close-state-saved',{sender:s.window.webContents},{id,ok});
 };
 s.app.quit();
 saved(false);
 await tick();
 assert.equal(s.window.isDestroyed(),false);
 assert.equal(s.loginStops,0);
 assert.equal(s.requests.length,1);
 s.app.quit();
 saved(true);
 await tick();
 s.app.quit(); // A repeated quit must not skip the pending shutdown.
 assert.equal(s.loginStops,1);
 assert.equal(s.requests.length,2);
 assert.equal(s.requests[1].url,'http://127.0.0.1:45320/shutdown');
 assert.equal(s.requests[1].options.method,'POST');
 for(const {options} of s.requests){
  assert.equal(options.headers.Authorization,'Bearer '+ready.token);
  assert.equal(options.redirect,'error');
 }
 assert.equal(s.child.stdin.writableEnded,false);
 assert.equal(s.exits,0);
 s.child.emit('exit',0);
 await tick();
 assert.equal(s.exits,1);
 assert.equal(s.kills,0);
});

test('startup errors are bounded, localised and never echo child output',async()=>{
 for(const [line,message] of [
  [{status:'error',error_code:'library_busy',detail:ready.token},/書庫正在使用/],
  [{status:'error',error_code:'library_unavailable'},/無法開啟書庫/],
  [{status:'error',error_code:ready.token},/無法啟動/],
  [{...ready,api_version:2},/版本不相容/],
  [{...ready,library_version:8},/版本不相容/],
  [{...ready,desktop_version:'wrong'},/版本不相容/],
  [{...ready,core_version:'wrong'},/版本不相容/],
  [{...ready,desktop_host:'native'},/版本不相容/],
  [{...ready,port:'1@example.com'},/無法啟動/],
  [ready.token,/無法啟動/],
 ]){
  const s=await launch();
  s.child.stderr.write('diagnostic '+ready.token);
  s.child.stdout.write((typeof line==='string'?line:JSON.stringify(line))+'\n');
  await tick();
  assert.match(s.errors[0],message);
  assert.ok(!s.errors[0].includes(ready.token));
  assert.equal(s.window,undefined);
  assert.equal(s.requests.length,0);
  assert.equal(s.kills,1);
  assert.equal(s.exits,1);
 }
});

test('mismatched core identity cannot open the window or authorise shutdown',async()=>{
 for(const field of ['core_build_id','stream_id']){
  const s=await launch({description:{...info,[field]:'unexpected'}});
  s.child.stdout.write(JSON.stringify(ready)+'\n');
  await tick();
  assert.match(s.errors[0],/版本不相容/);
  assert.equal(s.window,undefined);
  assert.equal(s.requests.length,1);
  assert.equal(s.kills,1);
 }
});

test('missing executable and unexpected child exit do not trigger a second kill',async()=>{
 const missing=await launch();
 missing.child.pid=undefined;
 missing.child.emit('error',Error(ready.token));
 missing.child.emit('close',-1);
 await tick();
 assert.equal(missing.kills,0);
 assert.equal(missing.exits,1);
 assert.ok(!missing.errors[0].includes(ready.token));
 const s=await launch();
 s.child.stdout.write(JSON.stringify(ready)+'\n');
 await tick();
 s.child.emit('exit',1);
 s.child.emit('close',1);
 assert.deepEqual(s.messages,[['core-exit',1]]);
 s.app.quit();
 s.ipcMain.emit('close-state-saved',{sender:s.window.webContents},{id:s.messages.at(-1)[1],ok:true});
 await tick();
 assert.equal(s.requests.length,1);
 assert.equal(s.kills,0);
 assert.equal(s.exits,1);
});

test('quitting mid-handshake discards late replies without displaying an error',async()=>{
 let confirm;
 const s=await launch({description:new Promise(resolve=>{confirm=resolve;})});
 s.child.stdout.write(JSON.stringify(ready)+'\n');
 await tick();
 s.app.quit();
 confirm(info);
 await tick();
 assert.equal(s.requests[0].options.signal.aborted,true);
 assert.equal(s.window,undefined);
 assert.equal(s.errors.length,0);
 assert.equal(s.kills,1);
 assert.equal(s.exits,1);
});

test('startup and shutdown timeouts target only the spawned child',{timeout:2000},async()=>{
 const s=await launch({startMs:5});
 await s.closed;
 assert.match(s.errors[0],/逾時/);
 assert.equal(s.kills,1);
 const slow=await launch({stopMs:5});
 slow.child.stdout.write(JSON.stringify(ready)+'\n');
 await tick();
 slow.app.quit();
 slow.ipcMain.emit('close-state-saved',{sender:slow.window.webContents},{id:slow.messages[0][1],ok:true});
 await slow.closed;
 assert.equal(slow.kills,1);
 assert.equal(slow.exits,1);
});
