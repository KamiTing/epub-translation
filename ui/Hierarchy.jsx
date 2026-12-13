import React,{useEffect,useRef,useState} from 'react';
import {createPortal} from 'react-dom';
import {readLocal,writeLocal} from './Reader.jsx';
import './hierarchy.css';

let jump=null;
export function takeTreeJump(book){
 if(jump?.book!==book)return null;
 const value=jump;jump=null;return value;
}
export function enterWork(go,book,number){
 jump={book,chapter:number,unit:null,navOpen:true,query:'',tool:'',position:null};
 go('/projects/'+book+'/workspace');
}
export function readPlan(book){
 const list=readLocal('hierarchy-queue:'+book,[]);
 return Array.isArray(list)?list:[];
}
export function storePlan(works){
 // Only IDs, counts and the previously visible title. Never save book text or settings.
 for(const item of works)writeLocal('hierarchy-queue:'+item.book,works);
}
export function clearPlan(book){writeLocal('hierarchy-queue:'+book,[]);}
export function summary(p){
 return '初稿 '+p.translated_paragraphs+'／'+p.paragraphs+' 段 · '+(p.pending?'待確認 '+p.pending+' 項':p.complete+'／'+p.chapters+' 章完成');
}
function useTree(api,bid){
 const [tree,set]=useState(null),[error,fail]=useState(''),[retry,again]=useState(0);
 useEffect(()=>{
  let live=true;set(null);fail('');
  if(!bid)return;
  api('/books/'+bid+'/hierarchy?series=true').then(value=>{if(live)set(value);}).catch(e=>{if(live)fail(e.message);});
  return ()=>{live=false;};
 },[bid,retry]);
 return {tree,error,reload:()=>again(n=>n+1)};
}
export function TreeShelf({item,api,go}){
 const name='shelf-expanded:'+item.id;
 const [open,toggle]=useState(()=>readLocal(name,false));
 const [bid,book]=useState(''),[error,fail]=useState(''),[picker,pick]=useState(false);
 useEffect(()=>{
  if(!open||!item.volumes)return;
  let live=true;
  api('/library/series/'+item.id).then(data=>{if(live)book(data.books[0]?.id||'');}).catch(e=>{if(live)fail(e.message);});
  return ()=>{live=false;};
 },[open,item.id]);
 const state=useTree(api,open&&bid);
 return <article className="tree-shelf-card">
  <button className="book-card" onClick={()=>go('/series/'+item.id)}>
   <span className="book-cover" aria-hidden="true">冊</span><div><h2>{item.title}</h2><p>{item.volumes} 本工作專案{item.sources?' · '+item.sources+' 份來源':''}</p></div>
  </button>
  {item.volumes>0&&<button className="tree-toggle" aria-expanded={open} onClick={()=>{toggle(!open);writeLocal(name,!open);}}>
   {open?'▾ 收合系列':'▸ 展開系列與卷'}{state.tree?' · '+state.tree.volumes.length+' 卷':''}
  </button>}
  {open&&(error||state.error?<p role="alert">{error||state.error}</p>:state.tree?<div className="shelf-branches">
   <small>{summary(state.tree.progress)}</small>
   {state.tree.volumes.map(v=><button className="tree-link" key={v.id} disabled={!v.chapters.length}
      onClick={()=>enterWork(go,v.book,v.chapters[0].number)}>
     <strong>{v.sequence}　{volumeName(v)}</strong><small>{summary(v.progress)}</small></button>)}
   <button onClick={()=>pick(true)}>選取翻譯範圍</button>
  </div>:<small>讀取目錄中…</small>)}
  {picker&&<RangeDialog book={bid} api={api} close={()=>pick(false)} apply={(works,first)=>{
   storePlan(works);pick(false);enterWork(go,first.book,first.chapters[0]);
  }}/>}
 </article>;
}

function volumeName(v){
 return v.title==='全卷'?v.work_title:v.title+' · '+v.work_title;
}
function Check({value,some,label,change,children}){
 return <label className="hier-check"><input type="checkbox" aria-label={label} checked={value}
   ref={el=>{if(el)el.indeterminate=!value&&!!some;}} onChange={e=>change(e.target.checked)}/>{children}</label>;
}
function Branch({chapter,book,api,checked,all,change}){
 const [offset,setOffset]=useState(0),[data,set]=useState(null),[error,fail]=useState('');
 useEffect(()=>{
  let live=true;set(null);
  api('/books/'+book+'/hierarchy/paragraphs?chapter='+chapter.number+'&ids=true&offset='+offset)
   .then(v=>{if(live)set(v);}).catch(e=>{if(live)fail(e.message);});
  return ()=>{live=false;};
 },[book,chapter.id,offset]);
 if(error)return <p role="alert">{error}</p>;
 if(!data)return <p>載入段落…</p>;
 return <div className="hier-parts">
  {data.items.map(p=><Check key={p.id} label={'第 '+(chapter.number+1)+' 章第 '+p.order+' 段'}
   value={all||checked.includes(p.id)} change={on=>change(p.id,on,data.ids)}>
    <span>{p.order}　{p.snippet}<small>{p.protection==='finalized'?'人工定案':p.selected?'已有初稿':p.partial_text?'局部已保存':'未初譯'}
     {p.pending?' · 待確認 '+p.pending+' 項':''}{p.grouped>1?' · 同區塊 '+p.grouped+' 段':''}</small></span>
  </Check>)}
  {data.total>50&&<div className="flex"><button disabled={!offset} onClick={()=>setOffset(offset-50)}>前 50 段</button>
   <span>{offset+1}–{offset+data.items.length}／{data.total}</span>
   <button disabled={offset+data.items.length>=data.total} onClick={()=>setOffset(offset+50)}>後 50 段</button></div>}
 </div>;
}

export function RangeDialog({book,api,close,apply,initial,current}){
 const {tree,error,reload}=useTree(api,book);
 const dialog=useRef(null);
 const [selection,set]=useState(null),[open,toggle]=useState({}),[plan,show]=useState(null),[failure,fail]=useState('');
 const [search,filter]=useState(''),[pending,wait]=useState(false);
 const [hidden,hide]=useState({});
 useEffect(()=>{const el=dialog.current;el.showModal();return ()=>el.close();},[]);
 useEffect(()=>{
  if(!tree)return;
  const group=tree.volumes.find(v=>v.book===book&&v.chapters.some(c=>c.number===current))||tree.volumes.find(v=>v.book===book);
  toggle(group?{[group.id]:true}:{});
  const valid=initial?.filter(w=>tree.works.some(i=>i.book===w.book&&i.revision===w.selection?.revision))||[];
  const chapters=valid.flatMap(w=>w.selection.chapters),paragraphs=Object.assign({},...valid.map(w=>w.selection.paragraphs));
  set({revision:tree.revision,chapters,paragraphs});
  if(valid.length!==initial?.length&&initial?.length)fail('分卷已改變，請重新勾選受影響的範圍。');
 },[tree]);
 useEffect(()=>{
  show(null);
  if(!selection||(!selection.chapters.length&&!Object.keys(selection.paragraphs).length)){wait(false);return;}
  let live=true;wait(true);
  const timer=setTimeout(()=>api('/books/'+book+'/hierarchy/selection',selection)
    .then(value=>{if(live){show(value);fail('');}})
    .catch(e=>{if(live)fail(e.message);}).finally(()=>{if(live)wait(false);}),180);
  return ()=>{live=false;clearTimeout(timer);};
 },[selection]);
 const chosen=new Set(selection?.chapters),partial=selection?.paragraphs||{};
 const rows=tree?.volumes.flatMap(v=>v.chapters).filter(c=>c.units)||[];
 const picked=c=>chosen.has(c.id)||!!partial[c.id]?.length;
 function pickAll(list,on){
  const paragraphs={...partial};
  for(const c of list){delete paragraphs[c.id];if(on&&c.units)chosen.add(c.id);else chosen.delete(c.id);}
  set({...selection,paragraphs,chapters:[...chosen]});fail('');
 }
 function piece(c,id,on,ids){
  const paragraphs={...partial};
  const next=new Set(chosen.has(c.id)?ids:paragraphs[c.id]);
  chosen.delete(c.id);
  if(on)next.add(id);else next.delete(id);
  if(next.size===ids.length){chosen.add(c.id);delete paragraphs[c.id];}
  else if(next.size)paragraphs[c.id]=[...next];else delete paragraphs[c.id];
  set({...selection,paragraphs,chapters:[...chosen]});fail('');
 }
 function expand(k){toggle(old=>({...old,[k]:!old[k]}));}
 function foldVolume(k){if(search)hide(old=>({...old,[k]:!old[k]}));else expand(k);}
 const match=s=>s.normalize('NFKC').toLowerCase().includes(search.trim().normalize('NFKC').toLowerCase());
 const first=plan?.works.find(w=>w.book===book)||plan?.works[0];
 return createPortal(<dialog ref={dialog} className="hier-dialog" aria-label="分層選取翻譯範圍" onCancel={e=>{e.preventDefault();close();}}>
  <header><h2>選取翻譯範圍</h2><button onClick={close}>取消</button></header>
  {error?<p role="alert">{error} <button onClick={reload}>重新讀取</button></p>:!selection||!tree?<p>讀取中…</p>:<>
   <div className="hier-filter">
    <Check label={tree.standalone?'選取整本書':'選取整個系列'} value={!!rows.length&&rows.every(c=>chosen.has(c.id))}
     some={rows.some(picked)} change={on=>pickAll(rows,on)}>
      <strong>{tree.standalone?'整本書':'整個系列'} · {tree.title}</strong>
    </Check>
    <input aria-label="篩選卷名或章名" placeholder="搜尋卷名或章節…" value={search} onChange={e=>{filter(e.target.value);hide({});}}/>
    <button onClick={()=>pickAll(rows,false)}>清除勾選</button>
   </div>
   <div className="hier-scroll">
    {tree.volumes.map(v=>{
     const all=v.chapters.filter(c=>c.units),visible=match(volumeName(v))?all:all.filter(c=>match(c.title));
     if(!visible.length)return null;
     const expanded=search?!hidden[v.id]:open[v.id];
     return <section className="hier-volume" key={v.id}>
      <div className="hier-heading"><button aria-label={'展開或收合卷 '+v.title} aria-expanded={!!expanded} onClick={()=>foldVolume(v.id)}>{expanded?'▾':'▸'}</button>
       <Check label={'整卷 '+volumeName(v)} value={all.every(c=>chosen.has(c.id))} some={all.some(picked)}
        change={on=>pickAll(all,on)}><span><strong>{volumeName(v)}</strong><small>{summary(v.progress)}</small></span></Check></div>
      {expanded&&visible.map(c=><div className="hier-chapter" key={c.id}>
        <div className="hier-heading">
         <button aria-label={'顯示段落 '+c.title} aria-expanded={!!open[c.id]} onClick={()=>expand(c.id)}>{open[c.id]?'▾':'▸'}</button>
         <Check value={chosen.has(c.id)} label={'整章 '+c.title} some={picked(c)} change={on=>pickAll([c],on)}>
          <span>{c.number+1}　{c.title}<small>{partial[c.id]?.length?'選取 '+partial[c.id].length+'／':''}{c.paragraphs} 段 · 初稿 {c.translated_paragraphs}／{c.paragraphs} 段{c.human_verified?' · 定案 '+c.human_verified:''}{c.pending?' · 待確認 '+c.pending:''}</small></span>
         </Check>
        </div>
        {open[c.id]&&<Branch book={v.book} chapter={c} api={api} checked={partial[c.id]||[]} all={chosen.has(c.id)} change={(id,on,ids)=>piece(c,id,on,ids)}/>}
      </div>)}
     </section>;
    })}
   </div>
   <footer>
    {failure&&<p role="alert">{failure}</p>}
    {plan?<div><strong>{plan.works.length} 個工作檔 · {plan.totals.paragraphs} 段 · {plan.totals.units} 區塊</strong>
     <small>缺初稿 {plan.totals.missing} 區塊 · 人工定案 {plan.totals.human_verified} 區塊 · 待確認 {plan.totals.pending} 項</small>
     <small>{plan.works.length>1?'各工作檔分別確認模型與開始，先開啟「'+first.title+'」。':'套用後再確認實際處理與沿用數量。'}</small>
    </div>:<p>{pending?'計算中…':'展開卷和章節，可單獨勾選段落。'}</p>}
    <button className="primary" disabled={!plan||pending} onClick={()=>apply(plan.works,first)}>套用範圍</button>
   </footer>
  </>}
 </dialog>,document.body);
}
