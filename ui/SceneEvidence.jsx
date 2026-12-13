import React,{useState} from 'react';

const labels={proposed:'待依審核結果確認',unresolved:'未釐清',deferred:'保留疑點',unsupported:'證據不足',carried:'已交整合'};
const choices={all:'全部',questions:'未解或有反證',unsupported:'未承接',carried:'交由整合'};

export function ScenePlan({plan}){
 if(!plan?.windows?.length)return null;
 return <details className="scene-plan">
  <summary>查看 {plan.scene_count} 個場景的取用範圍</summary>
  {plan.local_retry&&<p>這次只檢查缺項，保留原本的整章大綱與分卷。</p>}
  {plan.windows.map((w,i)=><div key={i} className="scene-window">
   <strong>第 {i+1} 窗</strong>
   <span>{w.scenes.map(s=>'第 '+(s.chapter+1)+' 章 · 場景 '+s.scene+'（'+s.boundary+'）').join('、')}</span>
   <small>處理 {w.units.length} 區塊 · 唯讀 {w.readonly} 區塊 · 前卷引句 {w.examples} 筆 · 原文 {w.source_chars} 字
    {w.ranges&&' · 只讀此段第 '+(w.ranges.source_cp[0]+1)+'～'+w.ranges.source_cp[1]+' 字'}</small>
  </div>)}
 </details>;
}

export default function SceneEvidence({row,onOpen}){
 const [filter,choose]=useState('all'),[count,more]=useState(12);
 const evidence=row.data.scene_evidence||[],scope=row.data.analysis_scope;
 if(!scope)return null;
 const question=e=>e.counter.length||['unresolved','deferred'].includes(e.disposition);
 const items=evidence.filter(e=>filter==='all'||(filter==='questions'?question(e):filter===e.disposition));
 const problems=evidence.filter(question).length;
 return <section className="scene-history">
  <p>{scope.local?'局部理解，未更新整章大綱或分卷':'章節理解'} · {scope.windows} 個來源窗 · 處理 {scope.processed} 區塊 · 沿用 {scope.reused} 區塊</p>
  {evidence.length>0&&<details>
   <summary>原文證據與整合紀錄 · {evidence.length} 筆{problems?' · '+problems+' 筆含反證或疑問':''}</summary>
   <p className="muted">依各窗和整合步驟列出，同一事件可能有多筆。整合承接後仍須依設定審核。</p>
   <label>篩選證據　<select aria-label="篩選證據" value={filter} onChange={e=>{choose(e.target.value);more(12);}}>
    {Object.entries(choices).map(([id,label])=><option value={id} key={id}>{label}</option>)}
   </select></label>
   {items.slice(0,count).map((e,i)=><article key={i} className="scene-window">
    <small>{e.node==='final'?'本次結果':e.kind+' · 任務 '+(Number(e.node)+1)}　{labels[e.disposition]}</small>
    <b>{e.text}</b>
    {['support','counter'].map(k=>e[k].map((v,j)=><div key={k+j} className={'scene-proof '+k}>
     <strong>{k==='counter'?'反證':'支持'}</strong>　{v.quote}　
     <button onClick={event=>onOpen(v,event.currentTarget)}>開啟原文 · 第 {v.start_cp+1}～{v.end_cp} 字</button>
    </div>))}
    {e.reason&&<p>{e.reason}</p>}{e.decision&&<p>{e.decision}</p>}
   </article>)}
   {!items.length&&<p>沒有符合的紀錄。</p>}
   {items.length>count&&<button onClick={()=>more(count+12)}>再顯示 12 筆</button>}
  </details>}
 </section>;
}
