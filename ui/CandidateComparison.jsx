import React,{useMemo,useRef,useState,useEffect} from 'react';
import {projectText} from './textProjection.mjs';
import {partRanges} from './editorParts.mjs';
import {diffNavigation} from './diffNavigation.mjs';
export default function CandidateComparison({unit,candidate}){
 const root=useRef(),[index,setIndex]=useState(0);
 const data=useMemo(()=>{const source=projectText(unit.source_text,unit),before=projectText(unit.translation||'',unit),after=projectText(candidate.text,unit);return {source,before,after,sourceRanges:partRanges(unit,source),beforeRanges:partRanges(unit,before),diff:diffNavigation(before.text,after.text)};},[unit,candidate]);
 const count=data.diff.hunks.length;
 function locate(n){const box=root.current;if(!box)return;for(const side of ['before','after']){const pre=box.querySelector('[data-compare-side="'+side+'"]'),mark=pre?.querySelector('[data-difference="'+n+'"]');if(mark)pre.scrollTop+=mark.getBoundingClientRect().top-pre.getBoundingClientRect().top-30;}
  const h=data.diff.hunks[n],r=h&&data.beforeRanges.find(r=>h.beforeStart>=r.start&&h.beforeStart<=r.end),pre=box.querySelector('[data-compare-side="source"]'),mark=r&&[...pre.querySelectorAll('[data-compare-part]')].find(e=>e.dataset.comparePart===r.id);if(mark)pre.scrollTop+=mark.getBoundingClientRect().top-pre.getBoundingClientRect().top-30;
 }
 useEffect(()=>{setIndex(0);const id=requestAnimationFrame(()=>locate(0));return()=>cancelAnimationFrame(id);},[data]);
 function go(n){setIndex(n);locate(n);}
 function side(name){return data.diff.groups.map((g,i)=>g.same!==undefined?g.same:<span key={i} data-difference={g.id} className={g.id===index?'current-difference':''}>{g[name]?(name==='before'?<del>{g[name]}</del>:<ins>{g[name]}</ins>):'\u200b'}</span>);}
 return <div ref={root} className="candidate-comparison"><div className="difference-nav" aria-label="差異導覽"><button disabled={!count} onClick={()=>go(0)}>第一個差異</button><button disabled={!count||index===0} onClick={()=>go(index-1)}>上一個差異</button><span role="status">{count?'差異 '+(index+1)+' / '+count:'候選與目前選稿相同'}</span><button disabled={!count||index>=count-1} onClick={()=>go(index+1)}>下一個差異</button><small>原文定位至對應段落；不表示逐字對齊。</small></div><div className="review-compare-grid"><section><h3>原文</h3><pre data-compare-side="source">{data.sourceRanges.map((r,i)=><React.Fragment key={r.id}><span data-compare-part={r.id}>{data.source.text.slice(r.start,r.end)}</span>{data.source.text.slice(r.end,data.sourceRanges[i+1]?.start??data.source.text.length)}</React.Fragment>)}</pre></section><section><h3>目前選稿 · 刪除處加刪除線</h3><pre data-compare-side="before">{side('before')}</pre></section><section><h3>修正候選 · 新增處加底線</h3><pre data-compare-side="after">{side('after')}</pre></section></div></div>;
}
