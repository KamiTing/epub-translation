import React,{useEffect,useRef,useState} from 'react';
export function useResource(api,path,body,version=0){
 const [state,set]=useState({});
 const request=body&&JSON.stringify([path,body,version]);
 useEffect(()=>{
  if(!request)return;
  let live=true;
  api(path,body).then(value=>{if(live)set({request,value});})
   .catch(e=>{if(live)set({request,error:e.message.replace(/^Error invoking remote method.*?Error: /,'')});});
  return ()=>{live=false;};
 },[request]);
 return request===state.request?state:{};
}
export function Loading({state}){
 return state.error?<p role="alert" className="src-warning">{state.error}</p>:<p role="status">讀取中…</p>;
}
export function Choice({items,value,change,label,empty,disabled}){
 return <label className="src-choice">{label}<select aria-label={label} value={value||''} disabled={disabled} onChange={e=>change(e.target.value)}>
  {empty&&<option value="">{empty}</option>}
  {items.map(i=><option key={i.key} value={i.key} disabled={i.disabled}>{i.title}</option>)}
 </select></label>;
}
export function Pages({count,offset,size,change}){
 if(count<=size)return null;
 return <div className="src-presets">
  <button disabled={!offset} onClick={()=>change(Math.max(0,offset-size))}>上一頁</button>
  <label>第 <select aria-label="選擇頁次" value={offset} onChange={e=>change(Number(e.target.value))}>
   {Array.from({length:Math.ceil(count/size)},(_,i)=><option key={i} value={i*size}>{i+1}</option>)}
  </select> 頁</label><small>{offset+1}～{Math.min(offset+size,count)} ／ {count}</small>
  <button disabled={offset+size>=count} onClick={()=>change(offset+size)}>下一頁</button>
 </div>;
}
export function Dialog({title,close,children}){
 const ref=useRef(null);
 useEffect(()=>{
  const el=ref.current;
  el.showModal();return ()=>el.close();
 },[]);
 return <dialog className="src-dialog" ref={ref} aria-label={title} onCancel={e=>{e.preventDefault();close();}}>
  <header className="src-bar"><h2>{title}</h2><button aria-label="關閉視窗" onClick={close}>×</button></header>
  {children}
 </dialog>;
}
