import React from 'react';

export function ChapterProducts({chapter, open, onUnit}) {
 const p=chapter.products;
 if(!p)return null;
 const memory=({
  resolving:'判定中', stale:'依據已變更', empty:'無可發布項目',
  pending:'尚未發布', partial:'已發布 '+p.published+' 項', published:'已發布 '+p.published+' 項'
 })[p.memory];
 return <div className="chapter-products" aria-label="正文與記憶">
  <small>正文 {p.ready}／{p.total} 段可用{p.dependent>0?' · '+p.dependent+' 段待判':''}</small>
  <small>記憶 {memory}{p.pending>0&&p.memory!=='resolving'?' · '+p.pending+' 項待判':''}</small>
  {open&&p.summary_total>0&&<small>摘要 {p.summaries}／{p.summary_total} 句可用</small>}
  {open&&chapter.dependent_units?.length>0&&<button className="tree-issue" onClick={()=>onUnit(chapter.dependent_units[0])}>查看等待判定的譯文</button>}
  {open&&chapter.dependency_notices?.map(n=><button key={n.unit_id} className="tree-issue" title={n.reason} onClick={()=>onUnit(n.unit_id)}>人工定案已保留 · 查看「{n.evidence.slice(0,18)}」</button>)}
 </div>;
}

export function PublicationStatus({report, draft}) {
 const p=report?.publication;
 if(!p)return null;
 const finished=['draft','verified'].includes(p.state);
 const labels={
  ready_for_check:'可建立成品，建立時檢查目錄、錨點與插圖',
  confirm:'請確認本次要使用的已保存選稿',
  blocked:draft?'試閱草稿會保留缺口':'有待處理的缺口，暫不能建立正式成品',
  verified:'已通過，選稿與資產已固定', draft:'已建立試閱草稿，缺項保留在工作檔'
 };
 return <section className="publication-status" aria-label="出版檢查">
  <div><strong>正文選稿</strong><span>{p.selected}／{p.total} 段{p.dependent>0?' · '+p.dependent+' 段譯法待判':''}</span></div>
  {p.completeness&&<div><strong>翻譯完整性</strong><span>缺譯 {p.completeness.gaps} 段 · 稱呼待定 {p.completeness.pending_names} 區塊 · 語意未核對 {p.completeness.unchecked} 區塊 · 阻擋 {p.completeness.blocked} 區塊</span></div>}
  <div><strong>共享記憶</strong><span>{p.memory_pending?p.memory_pending+' 項待判，未提供給後文':'沒有待判項目'}</span></div>
  <div><strong>出版檢查</strong><span>{labels[p.state]}</span></div>
  {finished&&<small>{p.documents} 份正文文件 · {p.navigation==='spine'?'依原書閱讀順序':'目錄 '+p.toc+' 項'} · {p.anchors} 個錨點 · {p.assets} 個圖檔</small>}
  {!finished&&p.dependent>0&&<p>請回工作區確認受影響的譯文，或勾選「試閱草稿」保留目前選稿。</p>}
  {!finished&&p.memory_pending>0&&!p.dependent&&<small>這些疑點不影響本次選稿，可獨立匯出。</small>}
 </section>;
}

export function ClaimDetail({item,follow}) {
 const value=item.payload;
 if(!value)return null;
 const text=item.kind==='claims'?value.statement:
  item.kind==='entities'?value.canonical_source+' → '+value.target:
  item.kind==='aliases'?value.source+' → '+value.target:
  item.kind==='relations'?value.predicate:'';
 if(!text&&!value.dependencies)return null;
 return <div className="claim-detail">
  {text&&<strong>{text}</strong>}
  {item.claim_links?.length>0&&<div className="flex">{item.claim_links.map(link=>
   <button key={link.id} type="button" onClick={()=>follow(link)}>前往判定「{link.label}」</button>)}</div>}
  {value.certainty==='hypothesis'?<p>這是推測。確認已讀後仍不會發布為已知事實。</p>:
   value.dependencies?<p>可先確認相關人物與主張，再沿用既有檢查。若要自行決定譯法，請核對後定案。</p>:
   item.memory_eligible===false&&<p>這項記憶尚未發布。相關身分與依據都確認後，才可供後文參考。</p>}
 </div>;
}
