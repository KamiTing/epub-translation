import {RepairPositions} from './RepairPositions.jsx';
import {repairView,occurrences} from './repairSelection.mjs';
import React,{useState,useEffect,useRef,useMemo} from 'react';
import {projectText} from './textProjection.mjs';
import CandidateComparison from './CandidateComparison.jsx';
export default function LocalRepair({book,item,config,api,onClose,onChanged}){
 const [unit,setUnit]=useState(null),[before,setBefore]=useState(''),[job,setJob]=useState(null),[result,setResult]=useState(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 const [at,setAt]=useState(null);
 const view=useMemo(()=>repairView(unit),[unit]);
 const hits=useMemo(()=>occurrences(view.text,before),[view,before]);
 const chosen=hits.length===1?hits[0]:hits.includes(at)?at:null;
 const range=chosen==null?null:view.range(chosen,chosen+before.length);
 const pick=(start,quote)=>{
  setBefore(quote);setAt(start);setError('');
 };
 const box=useRef(null),dialog=useRef(null),sending=useRef(false);
 useEffect(()=>{let live=true;api('/units/'+item.unit_id).then(u=>{if(live)setUnit(u);}).catch(e=>{if(live)setError(e.message);});return()=>{live=false;};},[item.unit_id]);
 useEffect(()=>{const previous=document.activeElement;dialog.current?.focus();const trap=e=>{if(e.key!=='Tab')return;const nodes=[...dialog.current.querySelectorAll('button:not(:disabled),textarea:not(:disabled)')].filter(n=>n.getClientRects().length);const first=nodes[0],last=nodes.at(-1);if(e.shiftKey&&(document.activeElement===first||document.activeElement===dialog.current)){e.preventDefault();last?.focus();}else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first?.focus();}};dialog.current?.addEventListener('keydown',trap);return()=>{dialog.current?.removeEventListener('keydown',trap);previous?.focus?.();};},[]);
 useEffect(()=>{if(!job)return;let live=true,timer;const poll=async()=>{try{const r=await api('/jobs/'+job+'/repair-result');if(!live)return;setResult(r);if(['queued','running','paused'].includes(r.state))timer=setTimeout(poll,1500);}catch(e){if(live){setError(e.message);timer=setTimeout(poll,3000);}}};poll();return()=>{live=false;clearTimeout(timer);};},[job]);
 async function start(){if(sending.current||!range)return;sending.current=true;setBusy(true);setError('');try{const r=await api(`/books/${book.id}/issues/${item.id}/local-repair`,{basis:item.basis,decision_version:item.decision_version,...range,config});setJob(r.id);}catch(e){setError(e.message);}finally{sending.current=false;setBusy(false);}}
 async function adopt(){setBusy(true);setError('');try{await api('/jobs/'+job+'/apply-repair',{version:result.unit.version});await onChanged();onClose();}catch(e){setError(e.message);}finally{setBusy(false);}}
 return <div className="overlay"><section ref={dialog} tabIndex={-1} className="modal review-compare-modal local-repair-modal" role="dialog" aria-modal="true" aria-label="局部修正"><button className="close" aria-label="關閉局部修正" onClick={onClose}>×</button><h2>只修選定文字</h2><p>{item.reason}</p><p>使用長篇理解模型 {config.backend} · {config.model||'尚未設定'}。只產生一次局部候選，不重跑章節或人工定案內容。範圍外文字由程式原樣保留。</p>{!config.model&&<p>請先在工作區的「模型設定」選擇理解模型，再產生候選。</p>}{!job&&unit&&<><details><summary>查看本段原文</summary><pre>{projectText(unit.source_text,unit).text}</pre></details><label>目前選稿（可框選要修正的文字）
 <textarea ref={box} readOnly value={view.text} rows={view.text.length>140||view.text.includes('\n')?7:3} onSelect={e=>{
  const el=e.currentTarget;
  if(el.selectionEnd>el.selectionStart)pick(el.selectionStart,el.value.slice(el.selectionStart,el.selectionEnd));
 }}/></label>
 <button onClick={()=>{
  const el=box.current;
  if(el.selectionEnd<=el.selectionStart){setError('請先框選目前選稿中的文字。');return;}
  pick(el.selectionStart,el.value.slice(el.selectionStart,el.selectionEnd));
 }}>使用框選範圍</button>
 <label>要修正的原句<textarea value={before} rows={2} onChange={e=>{
  setBefore(e.target.value);setAt(null);setError('');
 }} placeholder="也可以貼上選稿中的文字，再選擇要改的那一處"/></label>
 {hits.length>1&&<RepairPositions view={view} hits={hits} quote={before} chosen={chosen} onPick={pos=>{
  setAt(pos);setError('');box.current.setSelectionRange(pos,pos+before.length);
 }}/>}
 {range?<p role="status">只會替換標示的 {range.end_cp-range.start_cp} 字。其他文字和段落不變。</p>:
  before&&!(hits.length>1&&chosen==null)&&<p role="alert">{!hits.length&&!/[\r\n]/.test(before)&&Array.from(before).length<=4000?'選稿中找不到這段文字，請重新框選。':'請框選同一段中 1 至 4,000 字的文字，避開換行、插圖與格式邊界。'}</p>}
 </>}{job&&<p role="status">{({queued:'排隊中',running:'正在局部修正',paused:'已暫停',completed:'候選已保存，尚未套用',failed:'修正未完成',cancelled:'已取消'})[result?.state]||'等待結果'} · 可在執行紀錄追蹤，關閉不會丟失候選。</p>}{result?.error&&<p role="alert">{result.error}</p>}{result?.candidate&&<CandidateComparison unit={result.unit} candidate={result.candidate}/>} {!!result?.name_conflicts?.length&&<p role="alert">{result.new_name_conflicts?.length?'候選新增名稱分歧，請先確認人物對應。':'原稿仍有名稱待確認；採用此次局部修正不會清除其他問題。'}</p>}{error&&<p role="alert">{error}</p>}<div className="flex settings-actions">{!job&&<button className="primary" disabled={busy||!range||!config.model} onClick={start}>產生局部修正候選</button>}{result?.candidate&&<button disabled={busy||result.state!=='completed'||!!result.new_name_conflicts?.length} onClick={adopt}>採用這次局部修正</button>}<button onClick={onClose}>返回人工驗證</button><small>只採用這次修改，保留其他待確認項目。</small></div></section></div>;
}
