import React,{useEffect,useRef,useState} from 'react';
import {sessionClient} from './sessionStore.mjs';
import {readLocal} from './Reader.jsx';

// Drafts stay separate from selected revisions until the user explicitly saves them.
export default function ExportDrafts({bookId,revision,api,onSaved,onBusy}){
 const [rows,setRows]=useState([]),[chosen,setChosen]=useState([]),[busy,setBusy]=useState(false),[error,setError]=useState(''),[retry,setRetry]=useState(0);
 const sending=useRef(false);
 useEffect(()=>{let live=true;api(`/books/${bookId}/drafts`).then(data=>{if(live){setRows(data);setChosen(ids=>ids.filter(id=>data.some(r=>r.id===id)));}}).catch(e=>{if(live)setError(e.message);});return()=>{live=false;};},[bookId,revision,retry]);
 async function save(){if(sending.current)return;sending.current=true;setBusy(true);onBusy(true);setError('');const saved=[];
  try{for(const row of rows.filter(r=>chosen.includes(r.id)&&!r.stale&&!r.matches)){
   await api(`/units/${row.id}/edit`,{text:row.data.text,version:row.data.version,draft_version:row.version});
   sessionClient(api,`/units/${row.id}/draft`).invalidate();
   const local=readLocal('draft:'+row.id,null);if(local?.text===row.data.text)localStorage.removeItem('draft:'+row.id);
   saved.push(row.id);
  }}catch(e){setError(`草稿尚未全部保存：${e.message}。已保存的 ${saved.length} 個區塊會保留；其餘內容未移除。`);}
  finally{setRows(old=>old.filter(r=>!saved.includes(r.id)));setChosen(old=>old.filter(id=>!saved.includes(id)));try{await onSaved();}finally{sending.current=false;setBusy(false);onBusy(false);}}
 }
 return <section aria-label="匯出前保存草稿"><p>勾選要保存為人工選稿的草稿，再建立閱讀成品；未勾選的草稿繼續保留。</p>
 {rows.map(row=><label className="checkbox" key={row.id}><input type="checkbox" disabled={busy||row.matches||row.stale} checked={chosen.includes(row.id)} onChange={e=>setChosen(ids=>e.target.checked?[...ids,row.id]:ids.filter(id=>id!==row.id))}/>第 {row.chapter+1} 章 · 區塊 {row.ordinal+1}{row.matches?'（同文已保存，可在工作區清除）':row.stale?'（基準已變更，請回工作區比較）':''}<span>{row.data.text.replace(/\[\[[^\]]+\]\]/g,'').slice(0,90)}</span></label>)}
 <button disabled={busy||!chosen.length} onClick={save}>{busy?'正在保存草稿…':'保存勾選草稿為人工稿'}</button>
 {error&&<p role="alert">{error}<button disabled={busy} onClick={()=>setRetry(n=>n+1)}>重新讀取草稿</button></p>}
 </section>;
}
