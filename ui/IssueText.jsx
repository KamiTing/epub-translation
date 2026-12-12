import React,{useEffect,useState} from 'react';
import CandidateComparison from './CandidateComparison.jsx';
import {projectText} from './textProjection.mjs';
export default function IssueText({item,api}){
 const [data,setData]=useState(null),[error,setError]=useState('');
 useEffect(()=>{let live=true;setData(null);setError('');
  if(item.kind!=='translation'||!item.unit_id)return;
  Promise.all([api('/units/'+item.unit_id),item.candidate?api(`/units/${item.unit_id}/revisions`):Promise.resolve([])]).then(([unit,revs])=>{if(live)setData({unit,candidate:revs.find(r=>r.id===item.candidate)});}).catch(e=>{if(live)setError(e.message);});
  return()=>{live=false;};
 },[item.id,item.basis,item.candidate,api]);
 if(item.kind!=='translation'||!item.unit_id)return null;
 if(error)return <p role="alert">對照載入失敗：{error}</p>;
 if(!data)return <p role="status">載入原文與譯稿對照…</p>;
 return <section className="issue-text"><h3>目前譯稿與修正內容</h3><p>以下是目前選稿與當次候選，不是當時送審初稿。候選未必通過檢查，顯示在這裡不代表已套用。</p>{item.source_stale&&<p className="callout">候選的基準版本已變更，只供參考，請手動處理或重新核對。</p>}{data.candidate?<CandidateComparison unit={data.unit} candidate={data.candidate}/>:<><p className="callout">{item.candidate?'找不到這份候選，無法還原修改後內容。':'這項只有問題說明，沒有可套用的修正候選。'} 請對照原文修改；確認問題已處理不會自動改寫譯文。</p><div className="audit-text-pair"><section><h4>原文</h4><pre>{projectText(data.unit.source_text,data.unit).text}</pre></section><section><h4>目前選稿</h4><pre>{projectText(data.unit.translation||'',data.unit).text||'尚無譯稿'}</pre></section></div></>}</section>;
}
