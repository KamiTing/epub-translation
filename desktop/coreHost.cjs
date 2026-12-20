const {spawn}=require('node:child_process');
const path=require('node:path');
const {version}=require('../package.json');

const api=1,library=9;
const messages=new Map([
 ['library_busy','書庫正在使用中。請先關閉使用同一書庫的程式，再重新啟動。'],
 ['library_unavailable','無法開啟書庫。請確認書庫位置與存取權限。'],
 ['incompatible_api','桌面與核心版本不相容。請確認已安裝相符的版本。'],
 ['timeout','啟動核心逾時。請重新啟動譯本工房。'],
]);
class StartupError extends Error{
 constructor(code){super(messages.get(code)||'核心無法啟動。請確認安裝完整後再試。');}
}

function checkIdentity(data){
 if(data?.api_version!==api||data.library_version!==library||data.desktop_host!=='electron'||
    data.desktop_version!==version||data.core_version!==version||
    typeof data.core_build_id!=='string'||!data.core_build_id||
    typeof data.stream_id!=='string'||!data.stream_id)
  throw new StartupError('incompatible_api');
}

async function verify(data,http,signal){
 checkIdentity(data);
 const {port,token}=data;
 if(data.status!=='ready'||!Number.isInteger(port)||port<1||port>65535||
    typeof token!=='string'||!/^\S+$/.test(token))throw new StartupError();
 const reply=await http(`http://127.0.0.1:${port}/desktop/v1`,{
  headers:{Authorization:`Bearer ${token}`},redirect:'error',signal,
 });
 if(!reply.ok)throw new StartupError();
 const info=await reply.json();
 checkIdentity(info);
 if(info.core_build_id!==data.core_build_id||info.stream_id!==data.stream_id)
  throw new StartupError('incompatible_api');
 return {port,token};
}

function startCore(root,onExit,{spawnProcess=spawn,http=fetch,startMs=15000,stopMs=6000}={}){
 const python=path.join(root,'.runtime','python','Scripts','python.exe');
 const child=spawnProcess(python,[path.join(root,'core','server.py')],{
  cwd:root,windowsHide:true,stdio:['pipe','pipe','pipe'],
  env:{...process.env,PYTHONIOENCODING:'utf-8',EPUB_DESKTOP_HOST:'electron',
   EPUB_DESKTOP_VERSION:version,EPUB_DESKTOP_API:String(api),EPUB_DESKTOP_LIBRARY:String(library),
   EPUB_DESKTOP_WATCH:'stdin'},
 });
 // Keep stdin open for the parent's lifetime. Never include either output stream in diagnostics.
 let ended=false,connection=null,stopping=null;
 const startup=new AbortController();
 const exited=new Promise(resolve=>{
  function finish(code){
   if(ended)return;
   ended=true;
   resolve();
   if(connection&&!stopping)onExit(code);
  }
  child.once('exit',finish);
  child.once('close',finish); // A failed spawn can close without an exit event.
 });
 let timer;
 const ready=new Promise((resolve,reject)=>{
  const fail=()=>reject(new StartupError());
  child.on('error',fail);
  child.once('close',fail);
  for(const stream of [child.stdin,child.stdout,child.stderr])stream.on('error',fail);
  child.stderr.resume();
  startup.signal.addEventListener('abort',fail,{once:true});
  child.stdout.once('end',fail);
  let buffer='';
  child.stdout.setEncoding('utf8');
  child.stdout.on('data',async function firstLine(chunk){
   const end=chunk.indexOf('\n');
   buffer+=end<0?chunk:chunk.slice(0,end);
   if(end<0&&buffer.length<=8192)return;
   child.stdout.off('data',firstLine);
   child.stdout.resume();
   if(buffer.length>8192||startup.signal.aborted)return fail();
   try{
    const data=JSON.parse(buffer);
    if(data?.status==='error')throw new StartupError(data.error_code);
    if(ended)return fail();
    const verified=await verify(data,http,startup.signal);
    if(ended||startup.signal.aborted)return fail();
    connection=verified;
    resolve(connection);
   }catch(error){reject(error instanceof StartupError?error:new StartupError());}
  });
  timer=setTimeout(()=>reject(new StartupError('timeout')),startMs);
 }).finally(()=>{
  clearTimeout(timer);
  if(!connection)startup.abort();
 });

 async function waitForExit(ms){
  let timer;
  await Promise.race([exited,new Promise(resolve=>{timer=setTimeout(resolve,ms);})]);
  clearTimeout(timer);
 }
 async function shutdown(){
  startup.abort();
  if(ended)return;
  if(connection){
   // An HTTP acknowledgement alone does not mean the library lock has been released.
   const {port,token}=connection;
   const controller=new AbortController();
   http(`http://127.0.0.1:${port}/shutdown`,{method:'POST',redirect:'error',
    headers:{Authorization:`Bearer ${token}`},signal:controller.signal}).catch(()=>{});
   await waitForExit(stopMs);
   controller.abort();
  }
  if(!ended&&child.pid){
   // If the OS already closed the handle, parent exit also releases the stdin watch.
   try{child.kill();}catch{}
   await waitForExit(1000);
  }
 }
 return {ready,stop:()=>stopping??=shutdown()};
}

module.exports={startCore,StartupError};
