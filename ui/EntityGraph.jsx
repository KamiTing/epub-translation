import React from 'react';
const kinds={person:'人物',place:'地名',item:'道具',organization:'組織',concept:'設定'};
const forms={full_name:'全名',short_name:'簡稱',nickname:'小名',public_name:'公開活動名',title:'稱號'};
const predicates={parent_of:'是其父母',child_of:'是其子女',sibling_of:'是其手足',spouse_of:'是其配偶',teacher_of:'是其老師',student_of:'是其學生',ally_of:'是其盟友',enemy_of:'是其敵人'};
export default function EntityGraph({graph,onOpen}){
 if(!graph)return null;
 const name=id=>graph.entities.find(e=>e.id===id)?.canonical_source||id;
 const evidence=e=><details><summary>查看原文證據</summary><blockquote>{e.quote}</blockquote><button onClick={()=>onOpen(e.unit_id)}>開啟原文區塊</button></details>;
 return <section aria-label="人物別名與關係候選"><h3>人物、別名與關係（待人工核對）</h3><p className="muted">以下是模型候選，尚未寫入名詞對應表，也不會自動用於後續翻譯。原文引句存在不代表推論必然正確；請特別檢查身分、家族與關係。全名與小名保留各自譯名。</p>
 {graph.entities.map(e=><article className="review-finding" key={e.id}><b>{e.canonical_source} → {e.target}</b> <span className="badge">{kinds[e.kind]}</span><p>{e.description}</p>{evidence(e.evidence)}{graph.aliases.filter(a=>a.entity_id===e.id).map(a=><div key={a.source}><p>{forms[a.form_type]}：{a.source} → {a.target}（僅本次章節）</p>{evidence(a.evidence)}</div>)}</article>)}
 {graph.relations.map((r,i)=><article className="review-finding" key={i}><b>{name(r.subject_id)} → {predicates[r.predicate]} → {name(r.object_id)}</b><p className="badge">{r.certainty==='explicit'?'模型標為原文明示，仍待核對':'上下文推測，尚未證實'}</p>{evidence(r.evidence)}</article>)}
 {!graph.entities.length&&!graph.relations.length&&<p>本次未提出有足夠證據的專名與關係。</p>}</section>;
}
