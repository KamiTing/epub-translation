import React from 'react';
import {reviewPolicy,confirmationScope,chooseReviewMode,chooseConfirmationScope} from './reviewPolicy.mjs';
export default function ReviewPolicy({value,onChange,disabled=false,checksLocked=false}){
 const p=reviewPolicy(value);
 return <fieldset className="review-policy" disabled={disabled}><legend>審查方式</legend>
  <div className="review-mode-options" role="group" aria-label="審查方式">
   <button type="button" aria-pressed={p.review_mode==='human'} onClick={()=>onChange(chooseReviewMode(p,'human'))}><b>由我確認</b><small>選擇要親自確認哪些內容</small></button>
   <button type="button" aria-pressed={p.review_mode==='machine'} onClick={()=>onChange(chooseReviewMode(p,'machine'))}><b>交由機器處理</b><small>自動判斷、局部修正與採用</small></button>
  </div>
  {p.review_mode==='human'?<label>人工確認範圍<select aria-label="人工確認範圍" value={confirmationScope(p)} onChange={e=>onChange(chooseConfirmationScope(p,e.target.value))}><option value="issues">只確認有疑點的部分</option><option value="changes">確認所有修改建議</option><option value="all">每一段都確認</option></select></label>:<p>只使用已啟用的審核／複查階段判斷疑點，理解模型負責局部修正。改稿須通過已啟用階段的驗證；無法解決就保留現稿與疑點，繼續下一章。兩項都關閉時，不另呼叫模型判斷或修正疑點。</p>}
  <small>已人工定案的內容保留；切換審查方式不會重新翻譯。</small>
  <details><summary>進階檢查設定</summary>
   <label className="checkbox"><input type="checkbox" checked={p.audit} disabled={checksLocked} onChange={e=>onChange({...p,audit:e.target.checked})}/>模型審核</label>
   <label className="checkbox"><input type="checkbox" checked={p.recheck} disabled={checksLocked} onChange={e=>onChange({...p,recheck:e.target.checked})}/>模型複查</label>
   <small>{checksLocked?'既有工作的檢查階段保留；這裡只變更審查方式。':'關閉檢查不等於通過檢查；停用的階段不會在背景被呼叫。'}</small>
   {p.review_mode==='machine'&&<><label>每段自動修正上限<select aria-label="自動修正上限" value={p.max_repair_rounds} onChange={e=>onChange({...p,max_repair_rounds:Number(e.target.value)})}><option value={1}>最多 1 輪</option><option value={2}>最多 2 輪</option></select></label><label className="checkbox"><input type="checkbox" checked={p.retry_unresolved} onChange={e=>onChange({...p,retry_unresolved:e.target.checked})}/>重試先前未解決的疑點</label><small>預設沿用先前的處理結果；勾選後才會重新呼叫模型嘗試疑點。</small></>}
  </details>
 </fieldset>;
}
