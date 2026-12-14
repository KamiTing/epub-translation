import React,{useRef,useState} from 'react';
import {createPortal} from 'react-dom';
import AuditDecision from './AuditDecision.jsx';

const reasons={claim_dependency:'身分或關係待判',identity_dependency:'稱呼待判',stale_finalization:'定案依據有變',working_copy:'有未儲存的修改',manual_hold:'已保留待判',manual_reject:'已駁回建議',locked_missing:'未選稿'};

export default function PersonalReview({queue,active,dirty,busy,run,api,job,onOpen,onRefresh,onIssues,onConfirm}){
 const dialog=useRef(null);
 const [record,setRecord]=useState(null);
 const [reject,setReject]=useState(false),[note,setNote]=useState('');
 if(active?.attention&&!queue?.pending.some(p=>p.unit===active.id)){
  const release=async()=>{
   await api('/units/'+active.id+'/attention',{basis:active.verification_basis,previous:active.attention.id,action:'release'});
   await onRefresh();
  };
  return <section className="personal-review">
   <span>{reasons['manual_'+active.attention.action]}，自動流程會保留這段。</span>
   <button disabled={busy||dirty} onClick={()=>run(release)}>解除保留</button>
  </section>;
 }
 if(!queue?.scope||(!queue.all_units&&!queue.remaining))return null;
 const current=queue.pending.find(p=>p.unit===active?.id);
 const next=list=>list.find(p=>p.ready&&!p.reason)||list.find(p=>p.ready);
 async function advance(action){
  if(action!=='confirm')await api('/units/'+active.id+'/attention',{basis:active.verification_basis,action,note,previous:current.decision});
  const updated=action==='confirm'?await onConfirm():await onRefresh();
  setNote('');setReject(false);
  const pending=updated?.pending?.filter(p=>p.unit!==active.id)||[];
  const to=next(pending);
  if(to&&action!=='release')await onOpen(to.unit);
 }
 async function compare(){
  const detail=await api('/books/'+job.book+'/pipeline/'+job.id+'/chapters/'+current.chapter);
  const votes=['audit','recheck'].flatMap(stage=>(detail[stage]?.decisions||[])
   .filter(d=>d.id==='unit:'+active.id).map(d=>({stage,decision:d})));
  setRecord(votes);
  dialog.current?.showModal();
 }
 const ready=next(queue.pending);
 const blocked=busy||dirty||!active?.selected||!current?.ready;
 return <section className="personal-review" aria-label="人工校閱">
  <div role="status"><b>{queue.all_units?'逐段確認':'人工保留'}</b>
   {queue.all_units&&<span>已定案 {queue.confirmed} / {queue.scope}</span>}
   <span>{queue.remaining?'待親閱 '+queue.remaining+' 段':'已全部親閱'}</span>
   {!!queue.held&&<span>其中 {queue.held} 段待處理</span>}
   {current?.reason&&<span className="tree-attention">{reasons[current.reason]}</span>}
  </div>
  {current?.ready?<div>
   <button className="primary" disabled={blocked} onClick={()=>run(()=>advance('confirm'))}>{queue.remaining>1?'確認並前往下一段':'確認目前譯稿並定案'}</button>
   <button disabled={busy} onClick={()=>run(compare)}>對照建議與證據</button>
   {current.reason&&<button disabled={busy} onClick={()=>run(()=>onIssues(current))}>查看待判問題</button>}
   {current.decision?<button disabled={blocked} onClick={()=>run(()=>advance('release'))}>解除保留</button>:<>
    <button disabled={blocked} onClick={()=>run(()=>advance('hold'))}>保留待判</button>
    <button disabled={blocked} onClick={()=>setReject(!reject)}>駁回建議</button>
   </>}
   {ready&&ready!==current&&<button disabled={dirty||busy} onClick={()=>run(()=>onOpen(ready.unit))}>前往首個可確認段落</button>}
  </div>:ready?<button className="primary" disabled={busy||dirty} onClick={()=>run(()=>onOpen(ready.unit))}>前往第 {ready.chapter+1} 章待確認處</button>:queue.remaining?<small>等待初稿保存，暫時沒有可校閱的段落。</small>:null}
  {reject&&current&&!current.decision&&<div>
   <input placeholder="請留下駁回理由" aria-label="駁回理由" maxLength={2000} value={note} onChange={e=>setNote(e.target.value)}/>
   <button disabled={blocked||!note.trim()} onClick={()=>run(()=>advance('reject'))}>駁回並保留現稿</button>
  </div>}
 {createPortal(<dialog className="modal wide personal-comparison" aria-label="本段建議與證據" ref={dialog} onClose={()=>setRecord(null)}>
   <button className="close" aria-label="關閉本段對照" onClick={()=>dialog.current.close()}>×</button>
   <h2>第 {current?.chapter+1} 章 · 區塊 {active?.ordinal+1}</h2>
   <p>以下保留當時的受驗版本，請與工作區的現稿對照。</p>
   {record?.length?record.map(({stage,decision})=><section key={stage}>
     <h3>{stage==='audit'?'審核':'複查'}</h3>
     <AuditDecision decision={decision} stage={stage} onOpen={id=>{dialog.current.close();run(()=>onOpen(id));}}/>
   </section>):<p>這次工作沒有本段的獨立判定。請核對現稿或查看先前工作紀錄。</p>}
  </dialog>,document.body)}
 </section>;
}
