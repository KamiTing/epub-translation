import React from 'react';
import RevisionDiff from './RevisionDiff.jsx';

const labels={canonical_source:'原文名稱',source:'原文表記',target:'建議譯名',description:'說明',statement:'主張',relation:'關係',predicate:'關係',reason:'理由'};
const targets={candidate:'修改候選',current:'原有現稿',retained:'保留的現稿',locked:'鎖定的現稿'};
const verdicts={approved:'檢查通過',rejected:'未通過',uncertain:'證據不足'};
const titles={entities:'人物／專名',aliases:'稱呼或別名',relations:'人物關係',claims:'事實主張'};

function Proofs({groups,onOpen}){
 if(!groups?.length)return null;
 const list=kind=>[...new Map(groups.flatMap(p=>p[kind]).map(e=>[JSON.stringify(e),e])).values()];
 const counter=list('counter'),support=list('support');
 return <details className="decision-proofs"><summary>原文依據 · 支持 {support.length} 處{counter.length>0?'、反證 '+counter.length+' 處':''}</summary>
 {[['反證',counter],['支持引句',support]].map(([name,rows])=>rows.length>0&&<section key={name}>
 <h4>{name}</h4>{rows.map((e,i)=><div key={i}><blockquote>{e.quote}</blockquote>
 <button className="small" onClick={()=>onOpen(e.unit_id)}>前往引句所在區塊</button></div>)}</section>)}
 </details>;
}

export default function AuditDecision({decision:d,stage,onOpen}){
 const c=d.comparison||{},unit=c.kind==='unit',audit=stage==='audit';
 const title=unit?c.title:titles[c.kind]||'審核項目';
 const target=targets[c.target_kind]||(unit?(c.changed?'修改候選':'原有現稿'):'');
 return <article className="review-finding audit-decision" data-verdict={d.verdict}>
 <h3>{title}{target&&' · '+target} <span>{verdicts[d.verdict]}</span>{c.adoption&&<small className={c.adoption==='已套用'?'':'adoption-note'}>{c.adoption}</small>}{c.carried&&<small>沿用先前判定</small>}</h3>
 {!c.available?<p className="callout">缺少當次審核紀錄，無法還原當時的稿件。</p>:unit?<>

 {c.prior_objection&&<aside className="decision-objection">
 <strong>{c.target_kind==='retained'?(c.prior_objection.verdict==='rejected'?'候選已駁回，這次只複查現稿':'候選證據不足，這次只複查現稿'):'前次審核的疑點'}</strong>
 <p>{c.prior_objection.reason}</p>
 {c.target_kind==='retained'&&d.verdict==='approved'&&<p>通過的是現稿。先前的修改候選仍未獲核准。</p>}
 </aside>}

 <details><summary>查看當時的完整原文</summary><pre>{c.source}</pre></details>
 {c.changed?<><p>{c.change_count?'修改 '+c.change_count+' 處。':''}{d.verdict!=='approved'?'此候選未獲通過。':c.adoption?'':'是否已套用請看章節結果。'}</p>
 <div className="audit-text-pair"><section><h4>修改前 · 當時現稿</h4><RevisionDiff before={c.before} after={c.after} side="before"/></section>
 <section><h4>{audit?'提交審核的候選':'提交複查的候選'}</h4><RevisionDiff before={c.before} after={c.after} side="after"/></section></div></>:
 <><h4>{audit?'提交審核的現稿':'提交複查的現稿'}</h4><pre>{c.after}</pre></>}
 </>:<dl>{Object.entries(c.value||{}).filter(([k,v])=>labels[k]&&typeof v==='string').map(([k,v])=><React.Fragment key={k}><dt>{labels[k]}</dt><dd>{v}</dd></React.Fragment>)}</dl>}
 {d.fragment_decisions?.length>0&&<details><summary>查看分片判定（{d.fragment_decisions.filter(p=>p.verdict==='approved').length}／{d.fragment_decisions.length} 片通過）</summary>
 <ol>{d.fragment_decisions.map(p=><li key={p.id}><b>{verdicts[p.verdict]}</b><p>{p.reason}</p><blockquote>{p.evidence.quote}</blockquote></li>)}</ol></details>}
 <h4>判斷理由</h4><p>{d.reason}</p><blockquote>{d.evidence.quote}</blockquote>
 <Proofs groups={c.evidence_groups} onOpen={onOpen}/>
 <div className="decision-links"><button onClick={()=>onOpen(d.evidence.unit_id)}>開啟目前區塊</button>
 {d.needed_source_ids?.map((uid,i)=><button key={uid} onClick={()=>onOpen(uid)}>補看原文 {i+1}</button>)}</div>
 </article>;
}
