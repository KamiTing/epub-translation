import React,{useEffect,useRef,useState} from 'react';
const api=(action,body={})=>window.epub.api('POST','/antigravity/login/'+action,body);
export default function AntigravityLogin({onComplete}){
 const [session,setSession]=useState(null),[code,setCode]=useState(''),[error,setError]=useState(''),[busy,setBusy]=useState(false);const active=useRef(null),complete=useRef(onComplete);complete.current=onComplete;
 useEffect(()=>()=>{if(active.current)api('cancel',{id:active.current}).catch(()=>{});active.current=null;},[]);
 useEffect(()=>{if(!session||!['starting','code','verifying'].includes(session.state))return;let disposed=false;const timer=setInterval(async()=>{try{const next=await api('status',{id:session.id});if(disposed)return;setSession(next);if(next.state==='complete'){active.current=null;setCode('');complete.current();}if(next.state==='failed')active.current=null;}catch(e){if(!disposed){setError(e.message);setSession(null);active.current=null;}}},1000);return()=>{disposed=true;clearInterval(timer);};},[session?.id,session?.state]);
 async function start(){setBusy(true);setError('');setCode('');try{const next=await api('start');active.current=next.id;setSession(next);}catch(e){setError(e.message);}finally{setBusy(false);}}
 async function submit(){setBusy(true);setError('');try{const next=await api('submit',{id:session.id,code});setCode('');setSession(next);}catch(e){setError(e.message);}finally{setBusy(false);}}
 async function cancel(){try{await api('cancel',{id:session.id});}catch{}active.current=null;setSession(null);setCode('');setError('');}
 const pending=session&&['starting','code','verifying'].includes(session.state);
 return <section aria-label="Antigravity 登入"><button disabled={busy||pending} onClick={start}>登入 Antigravity</button>{session&&<p role="status">{session.message}</p>}{session?.state==='code'&&<><label>授權碼<input type="password" autoComplete="off" spellCheck={false} value={code} placeholder="貼上 auth code 或登入後的完整網址" onChange={e=>setCode(e.target.value)} onKeyDown={e=>{if(e.key==='Enter'&&code.trim()&&!busy)submit();}}/></label><small>授權碼只交給本機官方 CLI，不會存入工作檔或紀錄。</small><button disabled={busy||!code.trim()} onClick={submit}>確認登入</button></>}{pending&&<button onClick={cancel}>取消登入</button>}{error&&<p role="alert">{error}</p>}</section>;
}
