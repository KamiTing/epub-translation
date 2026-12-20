import React,{useEffect,useRef,useState} from 'react';

const display=s=>s.replace(/\[\[[0-9a-f]{8}:\d+\]\]/g,'');
function excerpt(text,range){
 if(!range)return display(text);
 const [a,b]=range,chars=Array.from(text);
 return <>{display(chars.slice(0,a).join(''))}<mark>{a===b?'〔缺句位置〕':display(chars.slice(a,b).join(''))}</mark>{display(chars.slice(b).join(''))}</>;
}

function CandidateDiff({saved,candidate}){
 const a=Array.from(display(saved)),b=Array.from(display(candidate));
 let left=0,right=0;
 while(left<a.length&&left<b.length&&a[left]===b[left])left++;
 while(right<a.length-left&&right<b.length-left&&a[a.length-1-right]===b[b.length-1-right])right++;
 return <section>{[a,b].map((chars,i)=><article key={i}><b>{i?'候選':'選稿'}</b>
  <p>{excerpt(chars.join(''),[left,chars.length-right])}</p></article>)}</section>;
}

export default function TranslationCoverage({api,unit,onChanged,onClose,onEdit,onTerms,onDraft}){
 const modal=useRef(null),[key,setKey]=useState(unit),[row,setRow]=useState(null);
 const [spot,choose]=useState(''),[reason,note]=useState(''),[error,fail]=useState(''),[busy,wait]=useState(false);
 useEffect(()=>{modal.current.showModal();},[]);
 useEffect(()=>{
  let live=true;
  setRow(null);choose('');note('');fail('');
  api('/units/'+key+'/coverage').then(r=>{if(live)setRow(r);}).catch(e=>{if(live)fail(e.message);});
  return()=>{live=false;};
 },[key]);
 const found=row?.findings.find(f=>f.key===spot)??row?.findings[0];
 async function decide(action,target='meaning'){
  wait(true);fail('');
  try{
   const updated=await api('/units/'+key+'/coverage',{spot:target,action,reason,basis:row.basis,authority:row.authority});
   setRow(updated);note('');await onChanged();
  }catch(e){fail(e.message);}finally{wait(false);}
 }
 const blocked=busy||!reason.trim()||!row?.selected;
 const [gapIndex,point]=useState(0);
 const omission=row?.omissions?.[gapIndex]??row?.omissions?.[0];
 const gap=omission&&!spot?[omission.at,omission.at]:found?.target_cp;
 const canSuggest=found?.kind==='name'&&found.literal&&found.suggestion&&
   Array.from(row.target).slice(...found.target_cp).join('')===found.source;
 return <dialog ref={modal} onCancel={onClose} className="tc-dialog" aria-label="翻譯完整性">
  <header><strong>翻譯完整性</strong><button autoFocus onClick={onClose} aria-label="關閉完整性檢查">×</button></header>
  {error&&<p role="alert">{error}</p>}
  {!row&&!error&&<p>正在核對已保存選稿…</p>}
  {row&&<>
   <p>第 {row.chapter+1} 章 · 區塊 {row.number}　{row.missing?'缺譯 '+row.missing+' 段':'正文已覆蓋'} · {row.semantic_verified==null?'語意未核對':row.semantic_verified?'語意已核對':'語意未通過'} · {row.terminology_resolved===false?'稱呼待定':row.terminology_resolved?'稱呼已定':'無適用稱呼'} · {row.human_finalized?'人工定案':row.protected?'已保護':'未人工定案'} {row.application}</p>
   {row.findings.length>0&&<select aria-label="定位疑點" value={found.key} onChange={e=>{choose(e.target.value);note('');}}>
    {row.findings.map((f,i)=><option key={f.key} value={f.key}>{i+1}　{f.reason} {f.source||f.excerpt} {f.action&&f.action!=='revoke'?'（已處置）':''}</option>)}</select>}
   {row.omissions?.map((m,i)=><p key={i}>模型指出疑似漏譯「{m.quote}」 <button onClick={()=>{point(i);choose('');}}>查看插入位置 {m.at}</button></p>)}
   <section><article><b>原文</b><p>{excerpt(row.source,found?.source_cp)}</p></article>
   <article><b>目前選稿</b><p>{row.target?excerpt(row.target,gap):'尚未選稿'}</p></article></section>
   {row.candidate&&<details><summary>對照最新未採用候選</summary><CandidateDiff saved={row.target} candidate={row.candidate}/></details>}
   <small>{row.timeline.map(r=>r.stage+' · 假名 '+r.kana+' 處').join(' → ')}{row.timeline.length===1?'（無同版初譯紀錄）':''}</small>
   {found?.suggestion&&<p>中文暫譯　{found.source} → <mark>{found.suggestion}</mark>　{canSuggest&&onDraft&&!row.protected&&<button onClick={()=>onDraft(row,found)}>帶入目前編輯器</button>}</p>}
   {row.selected&&<>
    <input placeholder="判定理由（只記在這一版，不寫入系列詞表）" aria-label="完整性判定理由" value={reason} onChange={e=>note(e.target.value)} maxLength={500}/>
    <div className="flex">
    {found?.action&&found.action!=='revoke'?<button disabled={blocked} onClick={()=>decide('revoke',found.key)}>撤回此處判定</button>:
     found?.kind==='kana'?<button disabled={blocked} onClick={()=>decide('allow',found.key)}>只在此處保留原文</button>:
     found?.kind==='name'?<button disabled={blocked||!!row.missing} onClick={()=>decide('approve',found.key)}>核准此處現有稱呼</button>:
     ['short','copy','condition','dialogue','number','repeat'].includes(found?.kind)&&<button disabled={blocked} onClick={()=>decide('clear',found.key)}>此警示不適用</button>}
    <button disabled={blocked} onClick={()=>decide('omission')}>標記確定缺譯</button>
    <button disabled={blocked} onClick={()=>decide('verified')}>已逐句核對整段原意</button>
    {row.decision&&row.decision.action!=='revoke'&&<button disabled={blocked} onClick={()=>decide('revoke')}>撤回語意判定</button>}
    </div></>}
   {!!row.history.length&&<details><summary>判定紀錄</summary>{row.history.map((h,i)=><p key={i}>{h.basis===row.basis?'本版':'舊版'} · {({revoke:'撤回',approve:'核准稱呼',clear:'排除警示',omission:'缺譯',allow:'原文保留',verified:'確認語意'})[h.action]}　{h.reason}</p>)}</details>}
   <footer><button onClick={()=>onEdit(key)}>前往區塊補譯或修改</button><button onClick={onTerms}>名詞對應表</button>
   {row.next&&<button className="primary" disabled={busy} onClick={()=>setKey(row.next)}>下一個待處理區塊</button>}</footer>
  </>}
 </dialog>;
}
