import ReaderContents from './ReaderContents.jsx';
import {termIndex} from './readerTerms.mjs';
import {capturePosition,restorePosition} from './readingPosition.mjs';
import React,{useEffect,useMemo,useRef,useState} from 'react';

export function BackButton({onClick,disabled=false}){
 return <button className="back-icon" aria-label="返回" title="返回" onClick={onClick} disabled={disabled}><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M3 10h11a7 7 0 0 1 0 14" transform="translate(0 -4)"/><path d="m7 2-4 4 4 4"/></svg></button>;
}
export const readerDefaults={view:'translation',people:false,terms:false,size:20,vertical:false,bookmarks:[]};
export function readLocal(key,fallback){try{return JSON.parse(localStorage.getItem(key))??fallback;}catch{return fallback;}}
export function writeLocal(key,value){localStorage.setItem(key,JSON.stringify(value));}

function lineSpacing(count){return count?{marginBlockStart:Math.min(count,40)*1.65+'em'}:undefined;}

function BookImage({resource,alt,api,bookId}){const [src,setSrc]=useState(null),[error,setError]=useState('');useEffect(()=>{let live=true;api(`/books/${bookId}/image?resource=${encodeURIComponent(resource)}`).then(r=>{if(live)setSrc(r.data_url);}).catch(e=>{if(live)setError(e.message);});return()=>{live=false;};},[bookId,resource]);return src?<img className="reader-illustration" src={src} alt={alt} loading="lazy"/>:<span className="reader-image-status">{error?'插圖無法顯示：'+error:'載入插圖…'}</span>;}

export default function Reader({book,terms,api,onTerm,location,onPosition,prefs,onPrefs,notify,refresh,readOnly=false}){
 const[tocOpen,setTocOpen]=useState(false),tocButton=useRef();
 const[page,setPage]=useState(null),[loading,setLoading]=useState(false),[request,setRequest]=useState(location||{chapter:0,offset:0});
 const scroll=useRef(),lastPosition=useRef(location),loadedRequest=useRef(),ready=useRef(false),positionCallback=useRef(onPosition);positionCallback.current=onPosition;
 const chapters=JSON.parse(book.chapters);
 const names=useMemo(()=>termIndex(terms),[terms]);
 function marked(text,key){if(!names.pattern)return text;return text.split(names.pattern).map((part,i)=>{const t=names.lookup.get(part);const lit=t&&(t.kind==='人物'?prefs.people:prefs.terms);return t?<button type="button" key={key+'-'+i} className={'term-mark '+(lit?(t.kind==='人物'?'person':'term'):'unmarked')} aria-label={'查看對應：'+t.source} title={t.source+' → '+t.target} onClick={e=>{const unit=e.currentTarget.closest('[data-reader-unit]'),part=e.currentTarget.closest('[data-reader-part]');if(unit){const pos={chapter:page.chapter,offset:page.offset,anchor:unit.dataset.readerUnit,part:part?.dataset.readerPart||null,textOffsetUtf16:0,view:prefs.view};lastPosition.current=pos;positionCallback.current(pos);}onTerm(t.id);}}>{part}</button>:part;});}
 function nodes(tree,path='r',ruby=false){return tree.map((node,i)=>typeof node==='string'?(ruby?node:marked(node,path+i)):node.tag==='img'?<BookImage key={path+i} bookId={book.id} resource={node.resource} alt={node.alt} api={api}/>:React.createElement(node.tag,{key:path+i,'data-reader-part':node.part_id,className:node.tcy?'reader-tcy':undefined,style:lineSpacing(node.blank_lines_before)},nodes(node.children,path+i,node.tag==='rt'||node.tag==='rp')));}
 function remember(){if(!ready.current||!scroll.current||!page?.items.length)return;
  const pos=capturePosition(scroll.current,prefs.vertical,{chapter:page.chapter,offset:page.offset,view:prefs.view});if(pos){lastPosition.current=pos;positionCallback.current(pos);}
 }
 useEffect(()=>{let live=true;const target=loadedRequest.current===request?lastPosition.current||request:request;loadedRequest.current=request;ready.current=false;setLoading(true);const q=new URLSearchParams();for(const k of ['chapter','offset','anchor'])if(target?.[k]!=null)q.set(k,target[k]);
  api(`/books/${book.id}/read?${q}`).then(p=>{if(!live)return;setPage(old=>target.append&&old?.chapter===p.chapter?{...p,offset:old.offset,items:[...old.items,...p.items],illustrations:[...(old.illustrations||[]),...(p.illustrations||[])]}:p);if(!target.append)lastPosition.current={...target,anchor:p.anchor||target?.anchor,chapter:p.chapter,offset:p.offset};}).catch(e=>{if(!live)return;notify(e);if(/章節不存在|段落不存在|閱讀位置不屬於|閱讀位置無效/.test(e.message)&&chapters.length&&(target?.anchor||target?.chapter!==chapters[0].id||target?.offset)){lastPosition.current=null;setRequest({chapter:chapters[0].id,offset:0});notify('上次閱讀位置已無法對應，已返回第一個可用章節。');}}).finally(()=>{if(live)setLoading(false);});return()=>{live=false;};
 },[book.id,request,refresh]);
 useEffect(()=>{if(!page||loading)return;let settled;const frame=requestAnimationFrame(()=>{const el=scroll.current,position=lastPosition.current;
  if(!restorePosition(el,position||{},prefs.vertical)){el.scrollTop=0;el.scrollLeft=0;}
  settled=requestAnimationFrame(()=>{ready.current=true;if(lastPosition.current)positionCallback.current(lastPosition.current);});});return()=>{cancelAnimationFrame(frame);cancelAnimationFrame(settled);};
 },[page,loading,prefs.vertical,prefs.size,prefs.view,prefs.people,prefs.terms]);
 function changePrefs(next){remember();ready.current=false;if(next.view!==prefs.view&&lastPosition.current)lastPosition.current={...lastPosition.current,textOffsetUtf16:0};onPrefs(next);}

 function move(delta){const index=chapters.findIndex(c=>c.id===page.chapter);if(chapters[index+delta])setRequest({chapter:chapters[index+delta].id,offset:0});}
 function bookmark(){if(!page||loading)return;remember();const position=lastPosition.current||{chapter:page.chapter,offset:page.offset};const marks=prefs.bookmarks||[];if(marks.some(b=>b.position.anchor===position.anchor&&b.position.chapter===position.chapter&&b.position.textOffsetUtf16===position.textOffsetUtf16)){notify('這個位置已有書籤。');return;}if(marks.length>=200){notify('每份閱讀內容最多200個書籤，請先移除不需要的書籤。');return;}onPrefs({...prefs,bookmarks:[...marks,{id:crypto.randomUUID(),title:chapters.find(c=>c.id===page.chapter)?.title||'閱讀位置',position,created:Date.now()}]});}
 function illustrations(anchor,placement){return (page?.illustrations||[]).filter(i=>i.anchor===anchor&&i.placement===placement).map((i,n)=><BookImage key={'illustration-'+anchor+placement+n} bookId={book.id} resource={i.resource} alt={i.alt} api={api}/>);}
 const chapterIndex=chapters.findIndex(c=>c.id===page?.chapter);
 const textLayout=chapters[chapterIndex]?.source_format==='txt';
 return <section className="reader" aria-label="沉浸閱讀區" onKeyDown={e=>{if(e.key==='Escape'&&!e.isComposing){const open=e.currentTarget.querySelector('details[open]');if(open){open.open=false;open.querySelector('summary')?.focus();e.preventDefault();e.stopPropagation();}else if(tocOpen){setTocOpen(false);tocButton.current?.focus();e.preventDefault();e.stopPropagation();}}}}>
  <div className="reader-toolbar"><button ref={tocButton} aria-expanded={tocOpen} aria-controls="reader-contents-panel" onClick={()=>{remember();setTocOpen(v=>!v);}}>{tocOpen?'收起目錄':'目錄'}</button>
   {!readOnly&&<select aria-label="閱讀內容" value={prefs.view} onChange={e=>changePrefs({...prefs,view:e.target.value})}><option value="translation">譯文（缺稿顯示原文）</option><option value="source">原文</option><option value="parallel">原文與譯文對照</option></select>}
   <label><input type="checkbox" checked={prefs.people} onChange={e=>changePrefs({...prefs,people:e.target.checked})}/>高亮人名</label><label><input type="checkbox" checked={prefs.terms} onChange={e=>changePrefs({...prefs,terms:e.target.checked})}/>高亮術語</label>
   <label><input type="checkbox" checked={prefs.vertical} onChange={e=>{changePrefs({...prefs,vertical:e.target.checked});}}/>直排</label>
   <label>字級 <select aria-label="閱讀字級" value={prefs.size} onChange={e=>{changePrefs({...prefs,size:Number(e.target.value)});}}>{[16,18,20,24,28].map(n=><option key={n}>{n}</option>)}</select></label>
   <button disabled={loading||!page} onClick={bookmark}>新增書籤</button><details className="reader-bookmarks"><summary>書籤（{(prefs.bookmarks||[]).length}）</summary><div>{!(prefs.bookmarks||[]).length&&<p>目前沒有書籤。</p>}{(prefs.bookmarks||[]).map(b=><div key={b.id}><button onClick={e=>{lastPosition.current=b.position;setRequest({...b.position});e.currentTarget.closest('details').open=false;}}>{b.title}</button><button aria-label={'移除書籤 '+b.title} onClick={()=>onPrefs({...prefs,bookmarks:prefs.bookmarks.filter(x=>x.id!==b.id)})}>移除</button></div>)}</div></details>
  </div>
  <div className={'reader-layout '+(tocOpen?'toc-open':'')}>
   {tocOpen&&<div id="reader-contents-panel"><ReaderContents key={book.id} bookId={book.id} chapters={chapters} current={page?.chapter??request.chapter} anchor={lastPosition.current?.anchor} part={lastPosition.current?.part} api={api} onChoose={position=>{remember();setRequest(position);if(window.matchMedia('(max-width: 850px)').matches)setTocOpen(false);}} onClose={()=>{setTocOpen(false);tocButton.current?.focus();}}/></div>}
  <div className={'reader-scroll '+(prefs.vertical?'vertical':'')} ref={scroll} onScroll={remember} style={{fontSize:prefs.size}} aria-busy={loading}>
   {loading?<p className="reader-loading">載入章節…</p>:(page?.items.length||page?.illustrations?.length)?<div className={["reader-body",book.layout_summary?.standard_indent&&"reader-layout-indent",textLayout&&"reader-txt-layout"].filter(Boolean).join(" ")}>{illustrations(null,'before')}{illustrations(null,'after')}{page.items.map(u=>{
    const Tag=/^h[1-6]$/.test(u.tag)?u.tag:'div';return <React.Fragment key={u.id}>{illustrations(u.id,'before')}<article data-reader-unit={u.id} data-source-hash={u.source_hash} data-selected-revision={u.selected||''} className={u.tag==="p"?"reader-unit reader-layout-paragraph":"reader-unit"} style={lineSpacing(u.blank_lines_before)}>
     {prefs.view==='parallel'?<><div className="reader-source"><small>原文</small><Tag>{nodes(u.source,u.id+'s')}</Tag></div><div className="reader-translated"><small>{u.translation?'譯文':'尚未翻譯'}</small><Tag>{u.translation?nodes(u.translation,u.id+'t'):'—'}</Tag></div></>:<>{!readOnly&&prefs.view==='translation'&&!u.translation&&<small className="reader-untranslated">原文</small>}<Tag>{nodes(prefs.view==='source'?u.source:u.translation||u.source,u.id)}</Tag></>}
    </article>{illustrations(u.id,'after')}</React.Fragment>;})}</div>:<p className="reader-loading">本章沒有可閱讀文字，請切換章節。</p>}
  </div>
  </div>
  <div className="reader-window-controls">{page?.offset>0&&<button disabled={loading} onClick={()=>setRequest({chapter:page.chapter,offset:Math.max(0,page.offset-40)})}>載入較前內容</button>}{page&&page.offset+page.items.length<page.total&&<button disabled={loading} onClick={()=>{remember();setRequest({chapter:page.chapter,offset:page.offset+page.items.length,append:true});}}>載入後續內容</button>}</div>
  <footer className="reader-footer"><button disabled={loading||!page||chapterIndex<=0} onClick={()=>move(-1)}>← 上一章</button><span>{chapters[chapterIndex]?.title||''}</span><button disabled={loading||!page||chapterIndex===chapters.length-1} onClick={()=>move(1)}>下一章 →</button></footer>
 </section>;
}
