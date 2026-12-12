import React,{useEffect,useState} from 'react';
import {projectText} from './textProjection.mjs';
import {readLocal} from './Reader.jsx';
import {sessionClient} from './sessionStore.mjs';

export default function DraftRecovery({api,book,revision,onResolved,notify}){
 const [items,setItems]=useState([]),[view,setView]=useState(null),[busy,setBusy]=useState(false),[reload,setReload]=useState(0);
 useEffect(()=>{
  if(!book)return;
  let live=true;
  const refresh=()=>api('/books/'+book+'/draft-copies').then(v=>{if(live)setItems(v);}).catch(e=>{if(live)notify(e);});
  refresh();window.addEventListener('focus',refresh);
  return ()=>{live=false;window.removeEventListener('focus',refresh);};
 },[book,revision,reload]);
 async function open(row){
  setBusy(true);
  try{
   const record=await api('/units/'+row.unit+'/draft/compare/'+row.id);
   const source=record.copy||record.data;
   setView({...record,row,source});
  }catch(e){notify(e);setReload(n=>n+1);}finally{setBusy(false);}
 }
 async function resolve(save){
  const {row,unit,version,source,recovery}=view;
  if(!save&&!confirm(recovery?'只移除這份副本，保留選稿與其他草稿？':'只移除這份暫存草稿，保留選稿與其他副本？'))return;
  setBusy(true);
  try{
   const path='/units/'+row.unit;
   const client=sessionClient(api,path+'/draft');
   await client.flush();
   if(save)await api(path+'/edit',{version:unit.version,draft_version:version,text:source.text,recovery});
   else await api(path+'/draft/discard',{version,recovery});
   client.invalidate();
   const cached=readLocal('draft:'+row.unit,null);
   if(cached?.text===source.text&&cached.version===source.version)localStorage.removeItem('draft:'+row.unit);
   setView(null);
   await onResolved(row.unit,source.text);
   notify(save?'已建立新的人工選稿，先前版本仍保留。':'已移除指定暫存，選稿保持不變。');
  }catch(e){notify(e);}finally{setBusy(false);setReload(n=>n+1);}
 }
 if(!items.length&&!view)return null;
 const same=view&&view.unit.translation===view.source.text;
 return <div className="workshop-actions">
  <button disabled={busy} onClick={()=>open(items[0])}>比較暫存與選稿 · {items.length} 份</button>
  {view&&<div className="overlay"><section className="modal wide" role="dialog" aria-modal="true" aria-label="比較暫存與選稿">
   <button className="close" aria-label="關閉目前對話框" onClick={()=>setView(null)}>×</button>
   <h2>{same?'內容與選稿相同':'比較暫存與選稿'}</h2>
   <p>{same?'選稿已保存，移除同文暫存不會更改選稿。':'版本不同，程式已保留這份文字。選擇採用前，請先比較兩份內容。'}</p>
   <label style={{display:'grid',gap:6,width:'100%'}}>待比較項目<select style={{minWidth:0,maxWidth:'100%'}} disabled={busy} value={view.row.unit+':'+view.row.id} onChange={e=>open(items.find(r=>r.unit+':'+r.id===e.target.value))}>
    {items.map(row=><option key={row.unit+':'+row.id} value={row.unit+':'+row.id}>第 {row.chapter+1} 章 · 區塊 {row.ordinal+1} · {row.id==='active'?'原暫存草稿':'另存副本'} · {new Date(row.updated*1000).toLocaleString('zh-TW')}</option>)}
   </select></label>
   <div className="review-text-panels">
    <section><h3>目前選稿</h3><pre className="source">{view.unit.translation?projectText(view.unit.translation,view.unit).text:'尚未選稿'}</pre></section>
    <section><h3>{view.recovery?'另存副本':'暫存草稿'}</h3><pre className="source">{projectText(view.source.text,view.unit).text}</pre></section>
   </div>
   {view.recovery&&view.data&&<details><summary>還有另一份暫存草稿，內容不同時會保留</summary><pre className="source">{projectText(view.data.text,view.unit).text}</pre></details>}
   <div className="flex">
    {!same&&<button disabled={busy} className="primary" onClick={()=>resolve(true)}>採用這份文字為新人工稿</button>}
    <button disabled={busy} onClick={()=>resolve(false)}>{same?'清除同文暫存':'捨棄這份暫存'}</button>
    <button disabled={busy} onClick={()=>setView(null)}>保留，稍後比較</button>
   </div>
  </section></div>}
 </div>;
}
