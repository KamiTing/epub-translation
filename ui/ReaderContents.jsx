import React,{useEffect,useRef,useState} from 'react';
import {readerContentsRows} from './readerTerms.mjs';

// Uses the inert /read window for projects and immutable editions alike.
export default function ReaderContents({bookId,chapters,current,anchor,part,api,onChoose,onClose}){
 const [query,setQuery]=useState(''),[jump,setJump]=useState(''),[batch,setBatch]=useState(0),[expanded,setExpanded]=useState([current]),[windows,setWindows]=useState({}),[error,setError]=useState('');
 const contentsRef=useRef(),locatePending=useRef(true);
 const generations=useRef({}),pending=useRef(new Set()),alive=useRef(true);
 useEffect(()=>()=>{alive.current=false;},[]);
 const normal=s=>s.normalize('NFKC').toLocaleLowerCase();
 const filtered=chapters.filter(c=>normal(c.title).includes(normal(query)));
 useEffect(()=>{locatePending.current=true;setExpanded(a=>a.includes(current)?a:[...a,current]);setBatch(Math.max(0,Math.floor(filtered.findIndex(c=>c.id===current)/50)));},[current]);
 async function load(id,offset=0,at=null){
  const key=id+':'+offset+':'+at;if(pending.current.has(key))return;pending.current.add(key);
  const seq=(generations.current[id]||0)+1;generations.current[id]=seq;
  try{const params=new URLSearchParams({chapter:id,offset});if(at)params.set('anchor',at);
   const data=await api(`/books/${bookId}/read?${params}`);
   if(alive.current&&generations.current[id]===seq){setWindows(w=>({...w,[id]:data}));setError('');}
  }catch(e){if(alive.current&&generations.current[id]===seq)setError(e.message);}
  finally{pending.current.delete(key);}
 }
 useEffect(()=>{for(const id of expanded)if(id!=null&&!windows[id])load(id,0,id===current?anchor:null);},[expanded]);
 useEffect(()=>{if(current!=null)load(current,0,anchor);},[current,anchor]);
 useEffect(()=>{if(!locatePending.current||!windows[current])return;const chapter=contentsRef.current?.querySelector(`[data-chapter-id="${current}"]`);if(!chapter)return;const frame=requestAnimationFrame(()=>{(chapter.querySelector('.reader-toc-units [aria-current=location]')||chapter).scrollIntoView({block:'nearest'});locatePending.current=false;});return()=>cancelAnimationFrame(frame);},[current,batch,query,windows,expanded]);
 function go(id,row){onChoose({chapter:id,offset:0,...(row?{anchor:row.anchor,part:row.part,textOffsetUtf16:0}:{})});}
 function locate(){const n=Number(jump);if(!Number.isInteger(n)||n<1||n>chapters.length){setError('請輸入有效目錄序號');return;}setQuery('');setBatch(Math.floor((n-1)/50));go(chapters[n-1].id);}
 return <nav ref={contentsRef} className="reader-contents" aria-label="閱讀目錄"><div className="reader-contents-heading"><h2>目錄</h2><button onClick={onClose} aria-label="收起閱讀目錄">×</button></div>
  <label>搜尋章名<input aria-label="閱讀目錄搜尋章名" value={query} onChange={e=>{setQuery(e.target.value);setBatch(0);}}/></label>
  <form className="flex" onSubmit={e=>{e.preventDefault();locate();}}><input aria-label="閱讀目錄序號" type="number" min="1" max={chapters.length} value={jump} placeholder="目錄序號" onChange={e=>setJump(e.target.value)}/><button>前往</button></form>
  <button onClick={()=>{locatePending.current=true;setQuery('');setBatch(Math.max(0,Math.floor(chapters.findIndex(c=>c.id===current)/50)));setExpanded(a=>a.includes(current)?a:[...a,current]);}}>定位目前章節</button>
  {error&&<p role="alert">{error}<button onClick={()=>load(current,0,anchor)}>重新載入目錄</button></p>}
  {filtered.slice(batch*50,batch*50+50).map(c=><section className="reader-toc-chapter" key={c.id} data-chapter-id={c.id}><div className="tree-heading"><button aria-label={(expanded.includes(c.id)?'收起':'展開')+'閱讀章節 '+c.title} aria-expanded={expanded.includes(c.id)} onClick={()=>setExpanded(a=>a.includes(c.id)?a.filter(i=>i!==c.id):[...a,c.id])}>{expanded.includes(c.id)?'▾':'▸'}</button><button aria-current={current===c.id?'location':undefined} onClick={()=>go(c.id)}>{c.title}</button></div>
   {expanded.includes(c.id)&&<div className="reader-toc-units">{!windows[c.id]?<p>載入段落…</p>:<>{windows[c.id].items.flatMap((u,i)=>readerContentsRows(u).map((row,j)=><button key={row.anchor+':'+(row.part||'')} aria-current={anchor===row.anchor&&(!row.part||part===row.part)?'location':undefined} onClick={()=>go(c.id,row)}>{windows[c.id].offset+i+1}{row.part?'.'+(j+1):''}　{row.text.slice(0,52)||'書內段落'}</button>))}{windows[c.id].offset>0&&<button onClick={()=>load(c.id,Math.max(0,windows[c.id].offset-40))}>較前段落</button>}{windows[c.id].offset+40<windows[c.id].total&&<button onClick={()=>load(c.id,windows[c.id].offset+40)}>後續段落</button>}</>}</div>}
  </section>)}
  {!filtered.length&&<p>沒有符合的章節。</p>}{filtered.length>50&&<div className="flex"><button disabled={!batch} onClick={()=>setBatch(n=>n-1)}>上一批章節</button><button disabled={(batch+1)*50>=filtered.length} onClick={()=>setBatch(n=>n+1)}>下一批章節</button></div>}
 </nav>;
}
