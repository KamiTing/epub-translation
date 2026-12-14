import React from 'react';

const clean=text=>text.replace(/\[\[[a-f0-9]{8}:\d+\]\]/gi,'');
const verdicts={approved:'判定通過',uncertain:'待確認',rejected:'未通過'};
const kinds={entities:'人物或專名',aliases:'稱呼',relations:'關係',claims:'主張'};

function GraphDetail({info}){
 const held=info.items.filter(i=>i.verdict&&i.verdict!=='approved').length;
 const pending=info.items.filter(i=>!i.verdict).length;
 const sealed=info.batches.filter(b=>b.sealed).length;
 return <>
  <p>已保存 {sealed} 批 · 共 {info.items.length} 項{pending?' · 尚有 '+pending+' 項未整合':''}{held?' · 待確認 '+held+' 項':''}</p>
  <details><summary>分批紀錄</summary><ol>{info.batches.map((b,i)=><li key={i}>
   {b.stage==='audit'?'審核':'複查'} · {b.sealed?'已保存 '+b.saved+' 項'+(b.remaining?'，本批剩餘 '+b.remaining+' 項':''):'未取得有效判定'}
  </li>)}</ol></details>
  {info.items.map((item,i)=><details className="graph-dispute" key={i}>
   <summary>{kinds[item.kind]} · {item.label} · {verdicts[item.verdict]||'等待整合'}</summary>
   {item.reason&&<p>{item.reason}</p>}
   {['support','counter'].map(side=>item[side].length>0&&<section key={side}>
    <small>{side==='support'?'原文依據':'反證'}</small>
    {item[side].map(k=><blockquote key={k}>{clean(info.citations[k].quote)}</blockquote>)}
   </section>)}
  </details>)}
 </>;
}

function Passage({record,after}){
 const text=after?record.after:record.before;
 const pieces=[], chars=Array.from(record.before);
 let previous=0;
 for(const e of record.result.edits||[]){
  if(e.start_cp<previous||chars.slice(e.start_cp,e.end_cp).join('')!==e.before)return clean(text);
  pieces.push(clean(chars.slice(previous,e.start_cp).join('')));
  pieces.push(<mark key={e.start_cp}>{after?e.after:e.before}</mark>);
  previous=e.end_cp;
 }
 pieces.push(clean(chars.slice(previous).join('')));
 return pieces;
}

export default function ResolutionRecords({records}){
 if(!records?.length)return null;
 return <details open><summary>自動處理紀錄</summary>{records.map((m,i)=>
  <article className="machine-resolution-record" key={i}>
   <b>{m.unit_id==='@graph'?'人物與關係':'局部處理'}</b>
   {m.graph_detail?<GraphDetail info={m.graph_detail}/>:<>
    {m.route&&<small>{{term:'依核准稱呼建立候選',span:'直接修補指定片段',judge:'送交模型裁決',hold:'保留現稿待確認'}[m.route]} · {m.steps?.length||0} 次派送</small>}
    {m.history?.length>0&&<details><summary>先前的修正紀錄</summary>
     {m.history.map((h,n)=><p key={n}>第 {h.generation+1} 次嘗試 · 已用 {h.used}／{h.limit} 輪 · {h.result.reason||'保留疑點'}（{h.action==='retry'?'重新嘗試':'提高上限後接續'}）</p>)}
    </details>}
    <p>{m.result.status==='approved'?'機器驗證通過':m.result.graph?'關係判斷已保存':m.result.status?'保留現稿，尚有疑點':'尚未完成'}{m.result.reason?' · '+m.result.reason:''}</p>
    {m.before&&<><h4>{m.before===m.after?'保留現稿':'處理前'}</h4><pre><Passage record={m}/></pre>
     {m.before!==m.after&&<><h4>處理後</h4><pre><Passage record={m} after/></pre></>}</>}
    {m.result.graph?.map((d,index)=><p key={d.id}>第 {index+1} 項 · {verdicts[d.verdict]} · {d.reason}</p>)}
   </>}
  </article>
 )}</details>;
}
