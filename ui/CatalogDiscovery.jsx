import React,{useEffect,useRef,useState} from 'react';
import {BackButton} from './Reader.jsx';
import {statusLabel} from './Workflow.jsx';

const categories=['人物','地名','道具','組織','魔法','其他專名'];
const fields=p=>({category:p.category,target:p.target,reason:p.reason});

export default function CatalogDiscovery({uiState={},onState,docked=false,visible=true,book,config,active,chapter,job,ongoing,busy,api,onStart,onReviewed,onClose,onSettings}){
 const[scope,setScope]=useState(uiState.scope||(active?'selected':'chapter')),[proposals,setProposals]=useState([]),[chosen,setChosen]=useState(uiState.chosen||[]),[error,setError]=useState(''),[saving,setSaving]=useState(false);
 const[editing,setEditing]=useState(uiState.editing||null),[original,setOriginal]=useState(uiState.original||null);
 useEffect(()=>{onState?.({scope,chosen,editing,original});},[scope,chosen,editing,original]);
 const refreshSequence=useRef(0);
 const dirty=!!editing&&JSON.stringify(fields(editing))!==JSON.stringify(fields(original));
 useEffect(()=>{
  if(docked&&!visible)return;let alive=true;
  async function refresh(){const sequence=++refreshSequence.current;try{const rows=await api(`/books/${book.id}/catalog-proposals`);if(alive&&sequence===refreshSequence.current){setProposals(rows);setChosen(ids=>ids.filter(id=>rows.some(p=>p.id===id)));}}catch(e){if(alive)setError(e.message);}}
  refresh();const timer=setInterval(refresh,1500);return()=>{alive=false;clearInterval(timer);};
 },[book.id,docked,visible]);
 function discard(){if(dirty&&!confirm('候選說明尚未儲存，確定放棄這次修改？'))return false;setEditing(null);setOriginal(null);return true;}
 function close(){if(docked){onClose();return;}if(discard())onClose();}
 function beginEdit(p){setEditing({...p});setOriginal({...p});setError('');}
 async function saveEdit(){
  setSaving(true);setError('');++refreshSequence.current;
  try{const saved=await api(`/books/${book.id}/catalog-proposals/${editing.id}/edit`,{...fields(editing),version:editing.version});++refreshSequence.current;setProposals(rows=>rows.map(p=>p.id===saved.id?{...p,...saved}:p));setEditing(null);setOriginal(null);}
  catch(e){setError(e.message);}finally{setSaving(false);}
 }
 async function review(action){setSaving(true);setError('');++refreshSequence.current;try{const result=await api(`/books/${book.id}/catalog-proposals/review`,{ids:chosen,action});const rows=await api(`/books/${book.id}/catalog-proposals`);++refreshSequence.current;setProposals(rows);setChosen([]);await onReviewed(result);}catch(e){setError(e.message);}finally{setSaving(false);}}
 const unavailable=config.backend==='convert'||!config.model;
 const blocked=saving||!!editing;
 return <div className={docked?"docked-tool":"overlay"}><section className="modal catalog-discovery" role={docked?"region":"dialog"} aria-modal={docked?undefined:true} aria-labelledby="discovery-title">
  <div className="discovery-heading"><BackButton onClick={close} disabled={saving||busy}/><div><div className="eyebrow">{book.title}</div><h2 id="discovery-title">模型辨識人物與術語</h2></div></div>
  <p>模型提供的分類、譯名與說明可能有誤。可先編輯再加入對應表；不需要的項目可勾選略過。</p>
  <div className="discovery-controls"><label>辨識範圍<select aria-label="辨識範圍" value={scope} disabled={blocked} onChange={e=>setScope(e.target.value)}><option value="selected" disabled={!active}>目前區塊</option><option value="chapter" disabled={chapter===null}>本章</option><option value="book">全書</option></select></label><span>{config.backend} · {config.model||'尚未選模型'}</span><button disabled={busy||blocked||ongoing||unavailable||scope==='selected'&&!active||scope==='chapter'&&chapter===null} onClick={()=>onStart(scope)}>開始辨識</button>{unavailable&&<button disabled={blocked} onClick={onSettings}>選擇辨識模型</button>}</div>
  <small className="muted">每次上限 20 區塊／24,000 字；使用目前選擇的模型服務。辨識不修改譯稿。已採用的內容可至名詞對應表修改。</small>
  {job&&<p className="discovery-progress" data-state={job.state} role="status">{job.done} / {job.total} 區塊 · {statusLabel(job.state)}<br/>{['queued','running','paused'].includes(job.state)?'模型正在閱讀與整理所選內容。':job.error}</p>}
  {error&&<p role="alert">{error}</p>}
  <div className="discovery-actions"><b>待核對 {proposals.length} 項</b><button disabled={!proposals.length||blocked} onClick={()=>setChosen(proposals.slice(0,200).map(p=>p.id))}>全選本批</button><button disabled={!chosen.length||blocked} onClick={()=>setChosen([])}>取消勾選</button><span className="spacer"/><button disabled={!chosen.length||blocked} onClick={()=>review('reject')}>略過勾選</button><button className="primary" disabled={!chosen.length||blocked} onClick={()=>review('accept')}>加入對應表（{chosen.length}）</button></div>
  <div className="discovery-list">{proposals.map(p=><article className="discovery-proposal" key={p.id}>
   <input type="checkbox" aria-label={'採用 '+p.source} disabled={blocked||!chosen.includes(p.id)&&chosen.length>=200} checked={chosen.includes(p.id)} onChange={e=>setChosen(ids=>e.target.checked?[...ids,p.id]:ids.filter(id=>id!==p.id))}/>
   <div><div className="flex"><span className="badge">{p.category}</span><b>{p.source} → {p.target}</b><small>第 {p.chapter+1} 章 · 區塊 {p.ordinal+1}</small><button aria-label={'編輯辨識結果 '+p.source} disabled={blocked} onClick={()=>beginEdit(p)}>編輯</button></div>
    {p.analysis&&<small className="muted">跨章理解 · {p.importance} · 原文出現 {p.occurrences} 次</small>}<blockquote aria-label="原文依據">{p.evidence}</blockquote>
    {editing?.id===p.id?<form className="proposal-editor" onSubmit={e=>{e.preventDefault();if(!saving&&dirty&&editing.target.trim())saveEdit();}}>
     <div className="proposal-edit-fields"><label>分類<select aria-label="候選分類" disabled={saving} value={editing.category} onChange={e=>setEditing({...editing,category:e.target.value})}>{categories.map(c=><option key={c}>{c}</option>)}</select></label><label>建議譯名<input autoFocus aria-label="候選譯名" disabled={saving} maxLength={100} required value={editing.target} onChange={e=>setEditing({...editing,target:e.target.value})}/></label></div>
     <label>辨識說明／詞條備註<textarea aria-label="候選說明" disabled={saving} maxLength={500} value={editing.reason} placeholder="只記錄已確認的資訊，不確定可留空" onChange={e=>setEditing({...editing,reason:e.target.value})}/></label>
     <small className="muted">原文引句保留供核對。儲存只更新候選，加入對應表後才會用於後續翻譯。</small>
     <div className="proposal-edit-actions"><small role="status">{dirty?'尚未儲存':'尚未修改'}</small><button type="button" disabled={saving} onClick={()=>{discard();}}>取消編輯</button><button className="primary" type="submit" disabled={saving||!dirty||!editing.target.trim()}>儲存修改</button></div>
    </form>:<><small className="muted">{p.edited?'已人工修正':'模型說明 · 待核對'}</small><p className="proposal-reason">{p.reason||'未填寫說明'}</p></>}
    {p.aliases.length>0&&<small>別名：{p.aliases.join('、')}</small>}
   </div>
  </article>)}{!proposals.length&&<p className="muted">尚無待核對結果。選擇模型後開始辨識；模型沒有找到專名時也會保持空白。</p>}</div>
 </section></div>;
}
