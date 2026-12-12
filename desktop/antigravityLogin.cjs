const {spawn}=require('node:child_process');
const {randomUUID}=require('node:crypto');
function createLogin({executable,openExternal,spawnProcess=spawn,timeoutMs=600000}){
 let session=null;
 function stop(){if(session){clearTimeout(session.timer);session.child?.kill();session=null;}}
 function snapshot(id){if(!session||session.id!==id)throw Error('登入已結束，請重新開始');return {id:session.id,state:session.state,message:session.message};}
 async function start(){
  if(session&&['starting','code','verifying'].includes(session.state))throw Error('已有登入正在進行，請先完成或取消');
  stop();const s={id:randomUUID(),state:'starting',message:'正在開啟登入網頁',buffer:''};session=s;
  const fail=message=>{if(session!==s)return;s.state='failed';s.message=message;clearTimeout(s.timer);s.child?.kill();s.buffer='';};
  try{
   s.child=spawnProcess(executable,['acp','--login'],{windowsHide:true,stdio:['pipe','pipe','pipe']});
   s.child.stdin.on('error',()=>fail('無法送出授權碼，請重新登入。'));
   for(const stream of [s.child.stdout,s.child.stderr])stream.on('data',data=>{
    if(session!==s||s.state!=='starting')return;
    s.buffer=(s.buffer+data.toString()).slice(-32768);
    const match=s.buffer.match(/https:\/\/accounts\.google\.com\/[^\s\x1b]+(?=[\s\x1b])/);
    if(!match)return;
    let u;try{u=new URL(match[0]);}catch{return;}
    if(u.protocol!=='https:'||u.hostname!=='accounts.google.com'||!['/o/oauth2/auth','/o/oauth2/v2/auth'].includes(u.pathname))return;
    s.buffer='';s.state='code';s.message='請在瀏覽器完成登入，再貼上授權碼。';
    Promise.resolve(openExternal(u.href)).catch(()=>fail('無法開啟登入網頁，請重試。'));
   });
   s.child.on('error',()=>fail('無法啟動 Antigravity 登入，請確認 CLI 已安裝。'));
   s.child.on('exit',code=>{if(session!==s||s.state==='failed')return;clearTimeout(s.timer);s.buffer='';s.state=code===0?'complete':'failed';s.message=code===0?'登入完成，正在取得模型。':'登入未完成或授權碼失效，請重新登入。';});
   s.timer=setTimeout(()=>fail('登入逾時，請重新登入。'),timeoutMs);s.timer.unref?.();
  }catch{fail('無法啟動登入。');}
  return snapshot(s.id);
 }
 function submit(id,code){snapshot(id);if(session.state!=='code')throw Error('目前無法輸入授權碼');if(typeof code!=='string'||!code.trim()||code.length>8192||/[\r\n\x00]/.test(code))throw Error('請貼上單行授權碼或完整回傳網址');session.state='verifying';session.message='正在驗證授權碼';session.child.stdin.write(code.trim()+'\n');return snapshot(id);}
 function cancel(id){snapshot(id);stop();return {state:'cancelled'};}
 return {start,snapshot,submit,cancel,stop};
}
module.exports={createLogin};
