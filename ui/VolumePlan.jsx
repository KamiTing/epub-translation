import React,{useState,useEffect,useRef} from 'react';
import {createPortal} from 'react-dom';
import './volume.css';

export function useVolumes(book,api,version){
 const [plan,set]=useState(null),[error,fail]=useState(''),seq=useRef(0);
 const id=book?.id;
 const load=()=>{
  if(!id)return;
  const n=++seq.current;
  api('/books/'+id+'/volumes').then(v=>{if(n===seq.current){set(v);fail('');}}).catch(e=>{if(n===seq.current)fail(e.message);});
 };
 useEffect(()=>{load();return ()=>{seq.current++;};},[id,book?.chapters,version]);
 return {plan:plan?.book===id?plan:null,error,reload:load,save:async body=>{
  const v=await api('/books/'+id+'/volumes',body);
  seq.current++;set(v);fail('');
 }};
}

export default function Volumes({state,chapters,current,go}){
 const [edit,open]=useState(null);
 const {plan,error}=state;
 if(error&&!plan)return <button onClick={state.reload}>重新讀取分卷</button>;
 if(!plan?.anchors.length||plan.anchors.length!==chapters.length)return null;
 const selected=plan.volumes.find(v=>v.chapters.includes(current));
 return <div className="volume-nav">
  {plan.volumes.length>1&&<select aria-label="跳到卷首" value={selected?.at||''} onChange={e=>go(plan.volumes.find(v=>v.at===e.target.value).chapters[0])}>
   <option disabled value="">選擇卷次</option>
   {plan.volumes.map(v=><option key={v.at} value={v.at}>{v.title} · {v.chapters.length} 章</option>)}
  </select>}
  <button onClick={()=>open(plan)}>{plan.suggestions.length?'分卷建議 · '+plan.suggestions.length:plan.stale?'分卷需確認':'管理分卷'}</button>
  {edit&&<Editor initial={edit} chapters={chapters} state={state} close={()=>open(null)}/>}
 </div>;
}

function Editor({initial,chapters,state,close}){
 const dialog=useRef(null);
 const {anchors,web,volumes,suggestions}=initial;
 const [rows,set]=useState(()=>volumes.map(({at,title})=>({at,title,automatic:!initial.custom&&['全卷','未分卷'].includes(title)})));
 const [busy,wait]=useState(false),[error,fail]=useState('');
 const [cut,choose]=useState('');
 const index=at=>anchors.indexOf(at);
 const name=i=>(i+1)+' · '+chapters[i]?.title;
 const available=anchors.filter(at=>!rows.some(r=>r.at===at));
 const pending=suggestions.filter(s=>available.includes(s.at));
 useEffect(()=>{const el=dialog.current;el.showModal();return ()=>el.close();},[]);
 function split(at){
  if(!available.includes(at))return;
  const next=[...rows,{at,title:'',automatic:true}].sort((a,b)=>index(a.at)-index(b.at));
  set(next.map((r,i)=>r.automatic?{...r,title:next.some(v=>!v.automatic&&v.title==='第'+(i+1)+'卷')?'新卷（第 '+(index(r.at)+1)+' 章起）':'第'+(i+1)+'卷'}:r));
  choose('');
 }
 async function apply(starts){
  wait(true);fail('');
  try{await state.save({revision:initial.revision,starts});close();}
  catch(e){fail(e.message);state.reload();wait(false);}
 }
 return createPortal(<dialog className="volume-modal" ref={dialog} aria-label="分卷預覽" onCancel={e=>{e.preventDefault();if(!busy)close();}}>
  <header><h2>分卷預覽</h2><button onClick={close} disabled={busy}>取消</button></header>
  <div className="volume-body">
   <p>只整理目錄與可選的翻譯範圍。原檔、段落、譯稿、審核紀錄及進行中的工作都會保留。</p>
   {initial.stale&&<p role="alert">原卷首已不在目前章節中，暫時依來源顯示。請重新確認分卷。</p>}
   {web&&<section><h3>長篇理解 · {initial.signals}／{chapters.length} 章有可用判斷</h3>
    <p>翻譯時順便判斷，前章收尾且下章另起主線才建議分卷。缺少證據的章節不會重跑。</p>
    {pending.length===0&&<p>{suggestions.length?'建議已加入預覽，儲存後生效。':'目前沒有符合條件的分界，可先繼續翻譯。'}</p>}
    {pending.map(s=><article key={s.at}><strong>從 {name(index(s.at))} 開始新卷{s.nav_change?' · 同時跨目錄篇章':''}</strong>
      <details><summary>查看前後章摘要（含劇情）</summary><p>前章收尾　{s.closing}</p><p>下章開場　{s.opening}</p></details>
      <button onClick={()=>split(s.at)}>加入預覽</button></article>)}
   </section>}
   <h3>卷次與範圍 · 共 {rows.length} 卷</h3>
   {rows.map((r,i)=>{
    const from=index(r.at),to=i+1<rows.length?index(rows[i+1].at)-1:anchors.length-1;
    return <article key={r.at}>
     <div className="volume-line"><input aria-label={'卷名 '+(i+1)} maxLength={160} value={r.title} onChange={e=>set(rows.map(v=>v===r?{...r,title:e.target.value,automatic:false}:v))}/>
      <span>{to-from+1} 章</span>
      {i>0&&<button onClick={()=>{set(rows.filter(v=>v!==r));choose('');}}>併入前卷</button>}</div>
     <p>{name(from)}　至　{name(to)}</p>
    </article>;
   })}
   {!!available.length&&<div className="volume-line"><select aria-label="新卷起始章節" value={cut} onChange={e=>choose(e.target.value)}>
    <option value="">選擇新卷起始章節</option>
    {available.map(at=><option key={at} value={at}>{name(index(at))}</option>)}
   </select><button disabled={!cut} onClick={()=>split(cut)}>從這章分卷</button></div>}
  </div>
  {error&&<p role="alert">{error}</p>}
  <footer>{(initial.custom||initial.stale)&&<button disabled={busy} onClick={()=>apply(null)}>恢復來源分卷</button>}
   <button className="primary" disabled={busy||rows.some(r=>!r.title.trim())} onClick={()=>apply(rows.map(({at,title})=>({at,title:title.trim()})))}>儲存分卷</button></footer>
 </dialog>,document.body);
}
