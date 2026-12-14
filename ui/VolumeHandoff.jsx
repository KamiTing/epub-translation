import React from 'react';

export function VolumePreview({visits}) {
 if (!visits || visits.length<2) return null;
 return <details>
  <summary>跨卷接續 · 共 {new Set(visits.map(v=>v.id)).size} 卷，依原章序處理</summary>
  <ol>{visits.map(v=><li key={v.chapters[0]}>{v.title} · 選取 {v.chapters.length} 章</li>)}</ol>
  <small>只處理選定範圍。開始後可在換卷前暫停，下一卷會重新核對可用前情與授權。</small>
 </details>;
}

export default function VolumeHandoff({run,busy,action,expanded=false}) {
 const flow=run?.handoff;
 if (!flow) return null;
 if (flow.error) return <p className="callout">{flow.error}</p>;
 const {visits,pause_before:stop,next_boundary:boundary,confirmation}=flow;
 const here=visits.find(v=>v.current);
 const next=visits.find(v=>v.chapters.includes(boundary));
 return <div className="volume-handoff">
  {confirmation&&<p className="callout">暫停期間分卷已變更。請核對下方順序，繼續時仍只處理原選取範圍的剩餘工作。</p>}
  <div className="flex">
   {here&&<strong>{run.state==='paused'?'接續':'目前'}卷次 · {here.title}　已處理 {here.done}／{here.chapters.length} 章</strong>}
   {stop!=null&&next&&<span>將在進入《{next.title}》前暫停</span>}
   {action&&run.state==='running'&&next&&<button disabled={busy}
    onClick={()=>action(stop==null?'pause_volume':'clear_volume_pause')}>
    {stop==null?'本卷完成後暫停':'取消換卷暫停'}</button>}
  </div>
  <details open={expanded||!!confirmation||undefined}>
   <summary>分卷進度 · 依原章序</summary>
   <ol>{visits.map(v=><li key={v.chapters[0]}>
    <b>{v.title}</b> · 從第 {v.chapters[0]+1} 章起，已處理 {v.done}／{v.chapters.length} 章
    {!!v.attention&&<span className="tree-attention"> · {v.attention} 章有待確認事項或警示</span>}
    {v.checks&&<div><small>{v.checks.local?'本機整理，未傳送模型':`進入第 ${v.checked_at+1} 章時，可見前情 ${v.checks.prior} 章，含已發布人物與關係記憶 ${v.checks.memory_chapters} 章。`}</small></div>}
   </li>)}</ol>
  </details>
 </div>;
}
