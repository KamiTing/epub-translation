import React from 'react';

// A one-use location hint within the current renderer. Never change a saved
// reading position or put samples from the book into the URL.
let target=null;
export function locateExportProblem(book,location){target={book,...location};}
export function consumeLocation(book,kind){
 if(target?.book!==book||target.kind!==kind)return null;
 const value=target;
 target=null;
 return value;
}
export function sectionFor(scan,item){
 return scan.chapters.filter(c=>c.path===item.path&&c.node<=Math.max(0,item.node)).at(-1)
    ||scan.chapters.find(c=>c.path===item.path);
}
export default function SourceCoverage({value,onLocate,draft,exporting=false}){
 if(!value)return null;
 const {total,assigned,excluded,manual,automatic,recovered,retained,unresolved,issues}=value;
 if(!unresolved)return <details>
  <summary>來源文字已核對{recovered>0?' · 補收 '+recovered+' 段混合正文':''}</summary>
  <p>共 {total} 處文字{assigned!=null&&' · 已分配 '+assigned+' 處'} · 保留讀音、導覽等 {retained} 處
   {excluded!=null&&' · 手動排除 '+manual+' 處 · 自動排除 '+automatic+' 處'}。不同位置可以合併成一個翻譯段落。</p>
 </details>;
 return <section className="callout" aria-label="來源文字待確認" style={{overflowWrap:'anywhere'}}>
  <strong>有 {unresolved} 處來源文字待確認</strong>
  <p>{exporting&&draft?'試閱草稿可能保留原文，無法寫回的譯稿會略過。':'完整中文與雙語版會先暫停匯出。'}
   請核對原位置。若舊專案缺少正文，可另建整理專案，原工作與定案稿會保留。</p>
  {issues.map((item,i)=><div key={i}>
   <p>{item.reason} · {item.path} · 節點 {item.source_node} {item.field==='tail'?'之後':'內'}{item.cp?.[1]>0&&' · 第 '+(item.cp[0]+1)+' 至 '+item.cp[1]+' 字'}</p>
   {item.sample&&<blockquote>{item.sample}</blockquote>}
   {onLocate&&<button onClick={()=>onLocate(item)}>查看來源位置</button>}
  </div>)}
  {unresolved>issues.length&&<small>先列出前 {issues.length} 處，處理後請重新檢查。</small>}
 </section>;
}
