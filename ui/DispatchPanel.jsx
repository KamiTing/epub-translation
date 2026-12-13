import React,{useEffect,useState} from 'react';
import {createPortal} from 'react-dom';

const stages={translate:'初譯',understand:'長篇理解',review_chapters:'長篇理解',understand_chapters:'長篇理解',
 audit:'審核',recheck:'複查',repair_terms:'修正譯名',repair_review:'局部修正',rewrite_selection:'重寫選段',extract_catalog:'提取詞語'};
const states={started:'結果未知',stored:'已收到，待驗證',checkpoint:'片段已保存，待驗證',partial:'尚有部分未完成',
 expired:'回覆已過期',invalid:'驗證未通過',abandoned:'已放棄，未重送',truncated:'輸出截斷',rejected:'服務或格式錯誤',
 receipted:'已保存',returned:'已回傳'};
const problems={invalid_json:'回傳格式無法解析',invalid_envelope:'回覆格式無效或含敏感資料',too_large:'回覆超過限制',
 input_truncated:'輸入被截斷',output_truncated:'輸出被截斷',changed:'來源、權限或選稿有變動，不能套用舊回覆。',
 invalid:'回覆未通過原本的格式或內容檢查。',integrity:'內容不完整，保留現稿。'};
const reasons=['已檢查紀錄，決定放棄未確認的結果','已改用人工稿，不再需要舊結果','工作已結束或來源已更動'];
const stamp=time=>new Date(time*1000).toLocaleString('zh-TW',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false});
const place=r=>(r.chapter!=null?'第 '+(r.chapter+1)+' 章 · ':'')+(stages[r.stage]||(r.stage?.startsWith('resolve')?'處理疑點':'模型工作'))+
 (['translate','repair_terms','repair_review','rewrite_selection'].includes(r.stage)&&r.ordinal!=null?' · 區塊 '+(r.ordinal+1):'');
const outcome=value=>problems[value]||(value?.startsWith('http_')?'HTTP '+value.slice(5):'');
const status=r=>r.cancelled?'原工作已取消':problems[r.reason]?'驗證未通過':states[r.state];

function Inference({data}){
 if(!data)return null;
 const time=key=>data[key]==null?'未知':(data[key]/1000).toFixed(2)+' 秒';
 return <small className="inference-metrics">
  {data.effort_difference&&<b>{data.effort_state==='acknowledged'?'推理差異已確認':'推理設定不符，待確認'} · 送出 {data.effort_difference.sent}，回報 {data.effort_difference.reported}。 </b>}
  {data.protocol} · 推理選擇 {data.selected||'自動'} · 送出 {data.sent||'未指定'} · 工作階段 {data.session||'未知'} · 實際回報 {data.reported||'未知'}
  {data.queue_ms!=null&&<> · 排隊 {time('queue_ms')} · 載入與核對 {time('load_ms')} · 釋放 {time('release_ms')} · 首個位元組 {time('first_byte_ms')} · 首字 {time('first_token_ms')}</>}
  {data.total_ms!=null&&<> · 共 {time('total_ms')}</>}
 </small>;
}
export default function DispatchPanel({api,book,data,profiles,refresh,onClose}){
 const [busy,setBusy]=useState(false),[message,setMessage]=useState(''),[choice,setChoice]=useState(''),
       [confirming,setConfirming]=useState(''),[ack,setAck]=useState(false),[reason,setReason]=useState(reasons[0]);
 const rows=data.pending||[],item=rows.find(r=>r.request===choice)||rows[0];
 const history=data.history||[];
 const cancel=()=>{setAck(false);setConfirming('');};
 const activeIdentity=JSON.stringify([item?.request,item?.state,item?.epoch,item?.attempts?.map(a=>a.id)]);
 useEffect(()=>{cancel();},[activeIdentity]);
 const profile=item&&profiles.find(p=>p?.backend===item.backend&&p.model===item.model&&p.base_url===item.base_url);
 const canContinue=item?.state==='partial'&&!item.cancelled;
 const canCheck=item&&!item.cancelled&&item.state!=='expired';
 const known=item?.attempts.filter(a=>a.state==='checkpoint').length||0;
 const codex=item?.backend==='codex';
 async function acknowledge(row){
  if(busy)return;
  setBusy(true);
  try{
   await api('/books/'+book+'/dispatches/'+row.request+'/acknowledge-effort',{updated:row.updated});
   setMessage('已確認推理差異。未更動譯稿，也沒有重新派送。');
   await refresh();
  }catch(e){setMessage(e.message);}finally{setBusy(false);}
 }
 async function act(operation){
  if(busy||!item)return;
  setBusy(true);setMessage('');
  try{
   const body={job:item.job,epoch:item.epoch,attempts:item.attempts.map(a=>a.id),state:item.state};
   if(operation==='abandon')Object.assign(body,{decision:'abandon',accept_duplicate_cost:ack,reason});
   if(operation==='continue'){
    body.send_missing=true;
    if(item.key_required)Object.assign(body,{api_key:profile?.api_key,base_url:profile?.base_url});
   }
   const result=await api('/books/'+book+'/dispatches/'+item.request+'/'+operation,body);
   setMessage(operation==='recover'?result.results.map(r=>r.state==='recovered'?'已驗證並保存，沒有重新呼叫模型。':r.reason).join('。')||'此筆派送已處理。':
      operation==='continue'?'已開始接續原請求，進度可在工作區查看。':'已放棄舊結果，尚未重新派送。要再處理請回到工作區。');
   cancel();
  }catch(e){setMessage(e.message);cancel();}
  finally{try{await refresh();}catch(e){setMessage(e.message);}setBusy(false);}
 }
 return createPortal(<div className="overlay"><section className="modal wide dispatch-panel" role="dialog" aria-modal="true" aria-label="派送紀錄">
  <button disabled={busy} className="close" aria-label="關閉派送紀錄" onClick={onClose}>×</button>
  <h2>派送紀錄</h2>
  {!!data.effort_alerts?.length&&<section className="callout" aria-label="推理設定待確認">
   <h3>推理設定不符 · {data.effort_alerts.length} 筆待確認</h3>
   <p>保留原有回覆、用量及回執。確認只會更新紀錄，不會重送或更動譯稿。</p>
   {data.effort_alerts.map(row=><article key={row.request}>
    <b>{place(row)} · {row.model} · {stamp(row.updated)} · {row.saved?'已保存':'尚無回執'}</b>
    <Inference data={row.inference}/>
    <button disabled={busy} onClick={()=>acknowledge(row)}>確認已知悉差異</button>
   </article>)}
  </section>}
  {message&&<p role="status" className="callout">{message}</p>}
  {item?<section>
   {rows.length>1&&<label>待確認的派送<select aria-label="待確認的派送" disabled={busy} value={item.request} onChange={e=>{cancel();setChoice(e.target.value);setMessage('');}}>
    {rows.map(r=><option key={r.request} value={r.request}>{place(r)} · {status(r)} · {stamp(r.created)}</option>)}
   </select></label>}
   <h3>{place(item)} · {status(item)}</h3>
   <Inference data={item.inference}/>
   <p>{item.model||item.backend} · {stamp(item.created)} · 共 {item.attempts.length} 次派送{known>0&&' · '+known+' 次已有片段紀錄'}</p>
   <p>{item.cancelled?'取消後仍可能收到回覆。舊結果不會寫回，確認前仍會保護相同範圍。':
       item.state==='started'?(codex?'可以查閱原 Codex 回合。只接受相符且通過驗證的提交。':'尚未取得可確認的結果。這個後端無法查回原對話，請先核對服務紀錄。'):
       item.state==='expired'?'本機暫存已過期。程式不會自行重送。':
       canContinue?'已處理可用的本機回覆。還需要呼叫模型才能完成這一筆工作。':
       problems[item.reason]||'先在本機驗證已收到的回覆。驗證不會送出新請求。'}</p>
   <details><summary>逐次查看</summary><ol>{item.attempts.map(a=><li key={a.id}>{stamp(a.created)} · {states[a.state]}
    {outcome(a.outcome)&&' · '+outcome(a.outcome)}{a.remote_status==='terminal'&&' · 原回合已結束'}{a.remote_status==='running'&&' · 原回合進行中'}
    {a.expires&&a.state==='stored'&&' · 暫存至 '+stamp(a.expires)}</li>)}</ol></details>
   {confirming==='abandon'?<div className="callout">
    <strong>只放棄這筆派送的未確認結果</strong>
    <p>保留現有選稿與工作紀錄。舊回覆失去寫入權限，之後若重新派送，可能重複計費或消耗訂閱額度。</p>
    <label>原因<select value={reason} onChange={e=>setReason(e.target.value)}>{reasons.map(text=><option key={text}>{text}</option>)}</select></label>
    <label className="checkbox"><input type="checkbox" checked={ack} onChange={e=>setAck(e.target.checked)}/>我了解再次派送可能重複消耗額度</label>
    <div className="workshop-actions"><button onClick={cancel} disabled={busy}>返回</button>
    <button disabled={busy||!ack} onClick={()=>act('abandon')}>確認放棄，不重新派送</button></div>
   </div>:confirming==='continue'?<div className="callout">
    <p>沿用原本的 {item.model}，將未完成部分送往 {item.base_url}。可能使用額度。</p>
    {!!item.key_required&&!profile?.api_key&&<p>請先在相同服務網址與模型的設定中填入本次金鑰。</p>}
    <div className="workshop-actions"><button onClick={cancel} disabled={busy}>返回</button>
     <button disabled={busy||!!item.key_required&&!profile?.api_key} className="primary" onClick={()=>act('continue')}>確認接續派送</button></div>
   </div>:<div className="workshop-actions">
    {canContinue?<button className="primary" disabled={busy} onClick={()=>setConfirming('continue')}>接續缺少的部分</button>:
     (canCheck||codex)&&<button className="primary" disabled={busy} onClick={()=>act('recover')}>{busy?'檢查中…':codex?'查回原 Codex 回合':item.state==='started'?'重查本機回執':'在本機驗證回覆'}</button>}
    <button disabled={busy} onClick={onClose}>保留等待</button>
    <button disabled={busy} onClick={()=>setConfirming('abandon')}>放棄舊結果…</button>
   </div>}
  </section>:<p>目前沒有待處理的派送。</p>}
  {!!history.length&&<details open={!item}><summary>最近的處理紀錄</summary>
   {history.map((r,i)=><p key={i}>{stamp(r.created)} · {place(r)} · {r.model||r.backend} · {r.saved?'已有回執':states[r.state]}
     <Inference data={r.inference}/>
     {outcome(r.outcome)&&' · '+outcome(r.outcome)}
     {r.decision&&<small> · {stamp(r.decided)} 使用者決定 · {r.decision}</small>}</p>)}
  </details>}
  {!item&&<button disabled={busy} onClick={onClose}>返回工作區</button>}
 </section></div>,document.body);
}
