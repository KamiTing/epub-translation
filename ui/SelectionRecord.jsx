import React from 'react';

const labels={full:'完整複查',mandatory:'必查',sampled:'抽查',expanded:'擴查',skipped:'未列入複查'};
const reasons={
 located_claim:'疑點的證據或依賴位置',location_guard:'原譯文可能不符或無法逐句對齊',
 changed:'受驗稿有變動或受保護',dispute:'仍有異議',first_objection:'首查有異議',flag:'原稿或初譯有疑點',
 evidence:'涉及主張或反證',name_or_term:'涉及人物或術語',speaker:'說話者或引號有疑義',
 negation:'涉及否定',possible_loss:'可能漏譯或格式不符',unclear_boundary:'段落邊界或上下文待確認',
 draft_signal:'初譯有提示',unlocated_risk:'未定位的風險',no_sealed_first_pass:'無法單獨證明首查覆蓋',
 higher_sample:'提高抽查比例',manual:'人工追加',prior_receipt:'已有同版回執',
 stratified:'分層抽中',not_selected:'原未抽中',same_scene:'同場景出現問題',same_kind:'同類文本出現問題',
 full_expansion:'擴至全章',previous_expansion:'上次擴查待補',graph:'人物、稱呼或關係'
};

export default function SelectionRecord({detail,onOpen}){
 const ledger=detail.recheck?.coverage||detail.comparison;
 const carried=detail.result?.obligations?.not_required?.recheck||{};
 if(!ledger&&!Object.keys(carried).length)return null;
 const entries=ledger?.entries||{};
 const items=(ledger?.population||[]).filter(k=>k.startsWith('unit:'));
 const extra=Object.keys(carried).filter(id=>!entries['unit:'+id]);
 const votes=new Map((detail.recheck?.decisions||[]).map(d=>[d.id,d.verdict]));
 const rows=[...items,...extra.map(id=>'unit:'+id)];
 const p=detail.progress?.selection||detail.result?.selection;
 const stats=p?.location_stats||ledger?.stats;
 const due=Object.keys(ledger?.follow_up||{});
 const protectedIds=ledger?.notices||[];
 const positions=ledger?.chapter_positions||{};
 const order=new Map((detail.result?.obligations?.targets||[]).map((id,i)=>[id,i+1]));
 return <details className="selection-record">
  <summary>複查範圍與原因{ledger?.comparison_only?' · 完整複查，定位僅供對照':ledger?' · 低風險抽查 '+ledger.percent+'%':''}</summary>
  {p&&<p>本次 {p.total} 段，必查 {p.mandatory}、抽查 {p.sampled}、擴查 {p.expanded}、未列入 {p.skipped}。人物與關係另計 {p.graph} 項。</p>}
  {stats&&<p className="muted">原規則必查 {stats.previous_required_chars} 字，定位目標 {stats.located_chars} 字，相鄰背景 {stats.background_chars} 字，實際列入複查 {stats.required_source_chars} 字（含擴查 {stats.expanded_chars} 字）。規劃時有 {stats.unresolved} 項依據待釐清。定位不授權改稿，實際交付量請看工作紀錄。</p>}
  {!!ledger?.risk_map?.outside_pending?.length&&<p>另有 {ledger.risk_map.outside_pending.length} 段在本次檢查範圍外，待另行處理。</p>}
  {extra.length>0&&<p>另沿用 {extra.length} 段僅經首查的譯稿。</p>}
  {ledger?.events?.map((e,i)=><p key={i}>第 {i+1} 次擴查 · {e.full?'全部剩餘範圍':e.scoped?'依主張與原文證據':'同場景與同類文本'} · {e.added.length?`本次追加 ${e.added.length} 段`:'本次未追加派送'}{e.additional_chars>0&&'，新增 '+e.additional_chars+' 字'}{e.follow_up?.length>0&&`，另列 ${e.follow_up.length} 段待補查`}</p>)}
  {due.length>0&&<><p>先前只做首查的 {due.length} 段待補查，現稿已保留。{p?.outside_due>0&&`其中 ${p.outside_due} 段在本次範圍外。`}下次選取這些段落或整章時補查。</p>
   <div className="selection-links">{due.map(id=><button key={id} onClick={()=>onOpen(id)}>第 {positions[id]??order.get(id)} 段</button>)}</div></>}
  {protectedIds.length>0&&<><p>另有 {protectedIds.length} 段受人工定案保護，本次保留原稿，僅供查閱。</p>
   <div className="selection-links">{protectedIds.map(id=><button key={id} onClick={()=>onOpen(id)}>第 {positions[id]??order.get(id)} 段</button>)}</div></>}
  {!ledger?.comparison_only&&<small>未列入複查的段落只通過首查。要補查可在進階檢查設定調高比例，或指定目前段落。</small>}
  {rows.map((key,i)=>{
   const id=key.slice(5),v=entries[key]||carried[id];
   const vote=votes.get(key);
   const status=v.bucket==='skipped'?'僅經首查':vote==='approved'?'通過':vote?'未通過':'未完成';
   return <div className="selection-row" key={key}>
    <button onClick={()=>onOpen(id)}>第 {positions[id]??order.get(id)??i+1} 段</button>
    <span>{entries[key]?labels[v.bucket]:'沿用'} · {status}</span>
    {v.comparison?.locations.length>0&&<details><summary>檢視 {v.comparison.locations.length} 處線索</summary>
      {v.comparison.locations.map(h=><p key={h.sentence}>{v.comparison.alignment==='unit'?'無法安全逐句對齊，保留完整段落':'第 '+h.sentence+' 句'} · 原文第 {h.source[0]+1}–{h.source[1]} 字 · 譯文第 {h.target[0]+1}–{h.target[1]} 字 · {h.mandatory.length?h.mandatory.map(k=>({polarity:'否定可能反轉',quantity:'數值不同',speaker_conflict:'說話者可能矛盾',name_conflict:'核准譯名不符',dependency:'證據依賴',unit_guard:'整段必要檢查',alignment:'核對段落結構'}[k]||k)).join('、'):'一般線索，沿用整段檢查規則'}</p>)}
    </details>}
    <small>{v.reasons.map(k=>reasons[k]||k).join('、')}{v.manual_reason?'（'+v.manual_reason+'）':''}</small>
   </div>;
  })}
 </details>;
}
