import React,{useEffect,useState,useRef} from 'react';
import {projectText} from './textProjection.mjs';

// Keep neighbouring source paragraphs visible without loading a whole long chapter.
export default function WorkspaceContext({active,api,onSelect,view,children}){
 const [window,setWindow]=useState(null),[error,setError]=useState(''),[retry,setRetry]=useState(0);
 const container=useRef(null),lastPositioned=useRef(null);
 useEffect(()=>{if(window?.anchor&&window.anchor!==lastPositioned.current){const editor=container.current?.querySelector('.editor');if(editor){container.current.scrollTop=editor.offsetTop-container.current.offsetTop;lastPositioned.current=window.anchor;}}},[window]);
 useEffect(()=>{let live=true;setWindow(null);setError('');if(!active)return;
  const path=`/books/${active.book}/units?chapter=${active.chapter}`;
  (async()=>{const located=await api(`${path}&anchor=${active.id}&limit=1`);const rows=await api(`${path}&offset=${Math.max(0,located.offset-1)}&limit=3`);if(live)setWindow({anchor:active.id,...rows});})().catch(e=>{if(live)setError(e.message);});
  return()=>{live=false;};
 },[active?.id,active?.version,retry]);
 const neighbours=window&&active&&window.anchor===active.id?window.items:[];
 function context(unit){return <article key={unit.id} className="workspace-context-block"><button onClick={()=>onSelect(unit)}>編輯區塊 {unit.ordinal+1}</button><div className={'review-text-panels view-'+view}><section className="review-source-panel"><small>原文</small><p>{projectText(unit.source_text,unit).text}</p></section><section className="review-translation-panel"><small>{unit.translation?'已保存譯文':'尚未翻譯'}</small><p>{unit.translation?projectText(unit.translation,unit).text:'—'}</p></section></div></article>;}
 const index=neighbours.findIndex(u=>u.id===active?.id);
 return <div ref={container} className="workspace-context" aria-label="同章正文與上下文">{error&&<p role="alert">相鄰正文載入失敗：{error} <button onClick={()=>setRetry(n=>n+1)}>重試載入上下文</button></p>}{index>0&&neighbours.slice(0,index).map(context)}{children}{index>=0&&neighbours.slice(index+1).map(context)}</div>;
}
