import React from 'react';

const labels={mandatory:'必查',sampled:'抽查',expanded:'擴查',skipped:'未列入複查'};
const reasons={
 changed:'受驗稿有變動或受保護',dispute:'仍有異議',first_objection:'首查有異議',flag:'原稿或初譯有疑點',
 evidence:'涉及主張或反證',name_or_term:'涉及人物或術語',speaker:'說話者或引號有疑義',
 negation:'涉及否定',possible_loss:'可能漏譯或格式不符',unclear_boundary:'段落邊界或上下文待確認',
 draft_signal:'初譯有提示',unlocated_risk:'未定位的風險',no_sealed_first_pass:'無法單獨證明首查覆蓋',
 higher_sample:'提高抽查比例',manual:'人工追加',prior_receipt:'已有同版回執',
 stratified:'分層抽中',not_selected:'原未抽中',same_scene:'同場景出現問題',same_kind:'同類文本出現問題',
 full_expansion:'擴至全章',previous_expansion:'上次擴查待補',graph:'人物、稱呼或關係'
};

export default function SelectionRecord({detail,onOpen}){
 const ledger=detail.recheck?.coverage;
 const carried=detail.result?.obligations?.not_required?.recheck||{};
 if(!ledger&&!Object.keys(carried).length)return null;
 const entries=ledger?.entries||{};
 const items=(ledger?.population||[]).filter(k=>k.startsWith('unit:'));
 const extra=Object.keys(carried).filter(id=>!entries['unit:'+id]);
 const votes=new Map((detail.recheck?.decisions||[]).map(d=>[d.id,d.verdict]));
 const rows=[...items,...extra.map(id=>'unit:'+id)];
 const p=detail.progress?.selection||detail.result?.selection;
 const due=Object.keys(ledger?.follow_up||{});
 const protectedIds=ledger?.notices||[];
 const order=new Map((detail.result?.obligations?.targets||[]).map((id,i)=>[id,i+1]));
 return <details className="selection-record">
  <summary>複查範圍與原因{ledger?' · 低風險抽查 '+ledger.percent+'%':''}</summary>
  {p&&<p>本次 {p.total} 段，必查 {p.mandatory}、抽查 {p.sampled}、擴查 {p.expanded}、未列入 {p.skipped}。人物與關係另計 {p.graph} 項。</p>}
  {extra.length>0&&<p>另沿用 {extra.length} 段僅經首查的譯稿。</p>}
  {ledger?.events?.map((e,i)=><p key={i}>第 {i+1} 次擴查 · {e.full?'全部剩餘範圍':'同場景與同類文本'} · 追加 {e.added.length} 段</p>)}
  {due.length>0&&<p>先前只做首查的 {due.length} 段受到影響，已保留現稿。下次翻譯同一範圍時補查。{due.map(id=><button key={id} onClick={()=>onOpen(id)}>第 {order.get(id)} 段</button>)}</p>}
  {protectedIds.length>0&&<p>本章擴查時另有 {protectedIds.length} 段已人工定案，保留原稿，僅供查閱。{protectedIds.map(id=><button key={id} onClick={()=>onOpen(id)}>第 {order.get(id)} 段</button>)}</p>}
  <small>未列入複查的段落只通過首查。要補查可在進階檢查設定調高比例，或指定目前段落。</small>
  {rows.map((key,i)=>{
   const id=key.slice(5),v=entries[key]||carried[id];
   const vote=votes.get(key);
   const status=v.bucket==='skipped'?'僅經首查':vote==='approved'?'通過':vote?'未通過':'未完成';
   return <div className="selection-row" key={key}>
    <button onClick={()=>onOpen(id)}>第 {order.get(id)??i+1} 段</button>
    <span>{entries[key]?labels[v.bucket]:'沿用'} · {status}</span>
    <small>{v.reasons.map(k=>reasons[k]||k).join('、')}{v.manual_reason?'（'+v.manual_reason+'）':''}</small>
   </div>;
  })}
 </details>;
}
