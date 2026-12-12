import React,{useState} from 'react';

export default function PersonEvidence({entity,graph,facts,approved=[],locations={},lookup,decide,onOpen}){
 const [page,setPage]=useState(null),[loading,setLoading]=useState(false),[error,setError]=useState('');
 async function search(){setLoading(true);setError('');try{const next=await lookup(entity.id,page?.next||{});setPage({next:next.next,items:[...(page?.items||[]),...next.items]});}catch(e){setError(e.message);}finally{setLoading(false);}}
 async function choose(hit,action,override){setLoading(true);setError('');try{const change=await decide(entity.id,hit,action,override);setEditing(null);setPage(p=>({...p,items:p.items.map(r=>r===hit?{...r,...change}:r)}));}catch(e){setError(e.message);}finally{setLoading(false);}}
 const [editing,setEditing]=useState(null),[target,setTarget]=useState('');
 const aliases=(graph.aliases||[]).filter(a=>a.entity_id===entity.id);
 const refs=new Set([...(facts?.entity_dependencies?.[entity.id]||[]),...aliases.map(a=>facts?.alias_bindings?facts.alias_bindings.find(r=>r.entity_id===a.entity_id&&r.source===a.source)?.claim_ref:facts?.alias_claims?.[a.source]).filter(Boolean)]);
 const claims=(facts?.claims||[]).filter(c=>refs.has(c.id)||c.subject===entity.id||c.object===entity.id);
 const evidenceRefs=new Set(claims.flatMap(c=>c.evidence_refs||[]));
 const evidence=(facts?.evidence||[]).filter(e=>evidenceRefs.has(e.id));
 const legacy=[entity.evidence,...aliases.map(a=>a.evidence)].filter(Boolean);
 const rows=evidence.length?evidence:legacy;
 const position=e=>{const loc=locations[e.unit_id];return loc?`第 ${loc.chapter+1} 章 · 當次範圍第 ${loc.ordinal+1} 區塊`:'歷史區塊位置未記錄';};
 return <div>
  <h3>身分</h3><p>{entity.canonical_source} → {entity.target}</p><p>{entity.description}</p>
  <p className="muted">這是當次模型提出的身分描述。主張是否核准請見下方；核准主張不代表全書各處都適用。</p>
  <h3>稱呼</h3><ul><li>主要表記：{entity.canonical_source} → {entity.target}</li>{aliases.map((a,i)=><li key={i}>{a.source} → {a.target} <small>（{({full_name:'全名',short_name:'簡稱',nickname:'小名',public_name:'公開活動名',title:'稱號'})[a.form_type]||a.form_type}；{a.scope==='chapter'?'本章範圍':'依原證據範圍'}）</small></li>)}</ul>
  <h3>出現位置</h3><p className="muted">僅列這次主張引用的位置，不是全書搜尋結果；開啟後顯示目前區塊。</p>
  {rows.map((e,i)=><p key={e.id||i}>{position(e)}{Number.isInteger(e.start_cp)&&Number.isInteger(e.end_cp)&&<> · 原文第 {e.start_cp+1}–{e.end_cp} 字元</>} <button onClick={()=>onOpen(e.unit_id)}>開啟原文區塊</button></p>)}
  {lookup&&<section><h4>全書相同表記</h4>{page&&<><p>找到 {page.items.length} 處{page.next?'以上':''}。同名位置仍須依原句判斷身分。</p>{page.items.map(hit=><p key={hit.unit_id+':'+hit.start_cp}><button onClick={()=>onOpen(hit.unit_id)}>第 {hit.chapter+1} 章 · 開啟原文</button> {hit.before}<mark>{hit.source}</mark>{hit.after} {hit.choice&&<small>已確認此處譯作「{hit.choice.target}」</small>}{decide&&(editing===hit?<><small>{hit.protected?'這段已受人工保護。變更此處稱呼後須重新確認，現稿會保留。':'只影響此段下次翻譯與核對，其他同名位置各自保留原判定。'}</small><label>此處的譯名<input autoFocus maxLength={200} value={target} onChange={e=>setTarget(e.target.value)}/></label><button disabled={loading||!target.trim()} onClick={()=>choose(hit,'confirm',target)}>儲存此處稱呼</button><button disabled={loading} onClick={()=>setEditing(null)}>取消</button></>:<button disabled={loading} onClick={()=>{setTarget((hit.choice?.entity===entity.id&&hit.choice.target)||aliases.find(a=>a.source===hit.source)?.target||entity.target);setEditing(hit);}}>{hit.choice?'編輯此處稱呼':'確認此處身分與稱呼'}</button>)}{decide&&hit.choice&&<button disabled={loading} onClick={()=>choose(hit,'clear')}>撤回此處判定</button>}</p>)}</>}{(!page||page.next)&&<button disabled={loading} onClick={search}>{loading?'查找中…':page?'顯示更多位置':'在全書查找這些稱呼'}</button>}{error&&<p role="alert">{error}</p>}</section>}
  <h3>證據</h3>{claims.map(c=><article className="review-finding" key={c.id}><p><span className="badge">{approved.includes(c.id)?'此主張已核准':'未列入目前核准主張'}</span> {c.statement}</p><small>{c.certainty==='explicit'?'模型標記：原文明示':c.certainty==='hypothesis'?'模型標記：假設':'模型標記：上下文推論'}</small>{(c.evidence_refs||[]).map(ref=>{const e=evidence.find(e=>e.id===ref);return e?<blockquote key={ref}>{e.quote}</blockquote>:<p key={ref}>此筆證據未隨紀錄提供，不能視為已確認。</p>;})}</article>)}
  {!claims.length&&<><p>舊紀錄未保存逐項主張與核准依據，以下僅為當時引用。</p>{legacy.map((e,i)=><blockquote key={i}>{e.quote}</blockquote>)}</>}
 </div>;
}
