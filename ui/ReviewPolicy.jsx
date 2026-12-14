import React from 'react';
import {reviewPolicy,requestExtra,confirmationScope,chooseReviewMode,chooseConfirmationScope} from './reviewPolicy.mjs';
export default function ReviewPolicy({value,onChange,unitId,disabled=false,checksLocked=false}){
 const p=reviewPolicy(value);
 return <fieldset className="review-policy" disabled={disabled}><legend>審查方式</legend>
  <div className="review-mode-options" role="group" aria-label="審查方式">
   <button type="button" aria-pressed={p.review_mode==='human'} onClick={()=>onChange(chooseReviewMode(p,'human'))}><b>由我確認</b><small>選擇要親自確認哪些內容</small></button>
   <button type="button" aria-pressed={p.review_mode==='machine'} onClick={()=>onChange(chooseReviewMode(p,'machine'))}><b>交由機器處理</b><small>自動判斷、局部修正與採用</small></button>
  </div>
  {p.review_mode==='human'?<label>人工確認範圍<select aria-label="人工確認範圍" value={confirmationScope(p)} onChange={e=>onChange(chooseConfirmationScope(p,e.target.value))}><option value="issues">只確認有疑點的部分</option><option value="changes">確認所有修改建議</option><option value="all">每一段都確認</option></select></label>:<p>只使用已啟用的審核／複查階段判斷疑點，理解模型負責局部修正。改稿須通過已啟用階段的驗證；無法解決就保留現稿與疑點，繼續下一章。兩項都關閉時，不另呼叫模型判斷或修正疑點。</p>}
  {p.review_mode==='human'&&<details className="manual-stops">
   <summary>自動暫停時機 · {p.pause_at?.length?p.pause_at.length+' 項':'不中斷'}</summary>
   {[['draft','每章初稿完成後'],['names','發現稱呼衝突時'],['volume','進入下一卷前']].map(([k,label])=><label key={k} className="checkbox">
    <input type="checkbox" checked={!!p.pause_at?.includes(k)} onChange={e=>onChange({...p,pause_at:e.target.checked?[...(p.pause_at||[]),k]:(p.pause_at||[]).filter(v=>v!==k)})}/>{label}
   </label>)}
   <small>停下來後可檢查現稿，按繼續才會執行下一步。</small>
  </details>}
  <small>已人工定案的內容保留；切換審查方式不會重新翻譯。</small>
  <details><summary>進階檢查設定</summary>
   <label className="checkbox"><input type="checkbox" checked={p.audit} disabled={checksLocked} onChange={e=>onChange({...p,audit:e.target.checked})}/>模型審核</label>
   <label className="checkbox"><input type="checkbox" checked={p.recheck} disabled={checksLocked} onChange={e=>onChange({...p,recheck:e.target.checked})}/>模型複查</label>
   {p.audit&&p.recheck&&<div className="sampling-options">
    <label>複查範圍<select aria-label="複查範圍" disabled={checksLocked} value={p.sampling?'selective':'full'} onChange={e=>onChange({...p,sampling:e.target.value==='full'?null:{percent:20,extra:{}}})}>
     <option value="full">完整複查（預設）</option><option value="selective">重點複查＋抽查（試用）</option>
    </select></label>
    {p.sampling&&<>
     <small>先審核全部段落。改稿、疑點、人物與高風險內容一律複查，其餘按場景和對話／敘述抽查。發現錯誤會擴查，未抽中仍有漏錯風險。</small>
     <label>低風險抽查比例<select aria-label="低風險抽查比例" value={p.sampling.percent} disabled={checksLocked} onChange={e=>onChange({...p,sampling:{...p.sampling,percent:Number(e.target.value)}})}>
      {[...new Set([5,10,20,30,50,p.sampling.percent])].sort((a,b)=>a-b).map(n=><option key={n} value={n}>{n}%</option>)}
     </select></label><small>每組向上取整，最少查一段。提高比例時只補未查部分。</small>
     {!checksLocked&&unitId&&<label className="checkbox"><input type="checkbox" checked={!!p.sampling.extra?.[unitId]} onChange={e=>onChange(requestExtra(p,unitId,e.target.checked))}/>追加複查目前段落</label>}
     {Object.keys(p.sampling.extra||{}).length>0&&<small>已指定 {Object.keys(p.sampling.extra).length} 段，只處理選定範圍內尚未複查的段落。{!checksLocked&&<button type="button" onClick={()=>onChange({...p,sampling:{...p.sampling,extra:{}}})}>清除指定</button>}</small>}
    </>}
   </div>}
   {!p.audit&&p.recheck&&<small>僅開啟複查時會完整核對全部原文。</small>}
   <small>{checksLocked?'已啟動的工作會保留原有的審核和複查階段。':'關閉檢查不等於通過檢查；停用的階段不會在背景被呼叫。'}</small>
   {p.review_mode==='machine'&&<><label>每段自動修正上限<select aria-label="自動修正上限" value={p.max_repair_rounds} onChange={e=>onChange({...p,max_repair_rounds:Number(e.target.value)})}><option value={1}>最多 1 輪</option><option value={2}>最多 2 輪</option></select></label><label className="checkbox"><input type="checkbox" checked={p.retry_unresolved} onChange={e=>onChange({...p,retry_unresolved:e.target.checked})}/>重試先前未解決的疑點</label><small>{checksLocked?'已啟動的輪次計入上限。新勾選「重試」才會為未解的譯文疑點重算輪數。重複儲存不會再重算。':'保留已確認的譯稿。勾選後，模型會重新嘗試處理未解的譯文疑點。'}</small></>}
  </details>
 </fieldset>;
}
