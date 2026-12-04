import React,{useEffect,useState} from 'react';
import {BackButton} from './Reader.jsx';
import {statusLabel} from './Workflow.jsx';

export default function Understanding({uiState={},onState,docked=false,visible=true,book,chapter,config,api,job,ongoing,onClose,onSettings,onStarted,onTerms}){
 const[index,setIndex]=useState([]),[selected,setSelected]=useState(uiState.selected||[]),[results,setResults]=useState([]),[error,setError]=useState(''),[busy,setBusy]=useState(false),[editing,setEditing]=useState(uiState.editing||null),[draft,setDraft]=useState(uiState.draft||null);
 useEffect(()=>{onState?.({selected,editing,draft});},[selected,editing,draft]);
 const titles=Object.fromEntries(index.map(c=>[c.id,c.title]));
 const count=index.filter(c=>selected.includes(c.id)).reduce((s,c)=>s+c.chars,0);
 async function refresh(){setResults(await api(`/books/${book.id}/understandings`));}
 useEffect(()=>{let alive=true;api(`/books/${book.id}/understanding-chapters`).then(rows=>{if(alive){setIndex(rows);setSelected(ids=>uiState.selected?ids.filter(id=>rows.some(c=>c.id===id&&c.units)):(rows.some(c=>c.id===chapter&&c.units)?[chapter]:[]));}}).catch(e=>setError(e.message));return()=>{alive=false;};},[book.id]);
 useEffect(()=>{let alive=true;api(`/books/${book.id}/understandings`).then(rows=>{if(alive)setResults(rows);}).catch(e=>{if(alive)setError(e.message);});return()=>{alive=false;};},[book.id,job?.state,job?.done]);
 async function run(fn){setBusy(true);setError('');try{await fn();}catch(e){setError(e.message);}finally{setBusy(false);}}
 function close(){if(docked){onClose();return;}if(editing&&!confirm('大綱修改尚未儲存，確定放棄？'))return;onClose();}
 async function start(){
  if(!confirm(`將所選 ${selected.length} 章的完整原文、相關核准詞條與記憶送至長篇理解模型 ${config.backend} / ${config.model}。確定開始？`))return;
  await api('/jobs',{book:book.id,chapters:selected,config:{...config,task:'understand_chapters'}});await onStarted();
 }
 async function review(row,action){await api(`/books/${book.id}/understandings/${row.id}/review`,{version:row.version,action});await refresh();}
 async function save(){await api(`/books/${book.id}/understandings/${editing.id}/review`,{version:editing.version,action:'edit',content:draft});setEditing(null);setDraft(null);await refresh();}
 return <div className={docked?"docked-tool":"overlay"}><section className="modal understanding-modal" role={docked?"region":"dialog"} aria-modal={docked?undefined:true} aria-labelledby="understanding-title">
  <div className="discovery-heading"><BackButton onClick={close} disabled={busy}/><div><div className="eyebrow">{book.title}</div><h2 id="understanding-title">長篇理解與大綱</h2></div></div>
  <p>一起閱讀一章或多章，找出情節脈絡與重要專名。核准的大綱會提供給涵蓋章節的小段翻譯；多章大綱可能包含後續情節。</p>
  <div className="flex"><b>長篇理解模型</b><span>{config.backend} · {config.model||'尚未設定'}</span><button disabled={busy||!!editing} onClick={onSettings}>設定長篇理解模型</button></div>
  <div className="chapter-picks" aria-label="理解章節">{index.map(c=><label key={c.id}><input type="checkbox" aria-label={'理解第 '+(c.id+1)+' 章'} disabled={busy||!!editing||!c.units} checked={selected.includes(c.id)} onChange={e=>setSelected(ids=>e.target.checked?[...ids,c.id]:ids.filter(i=>i!==c.id))}/><span>{c.id+1}. {c.title}<small>{c.chars.toLocaleString()} 字元 · {c.units} 區塊</small></span></label>)}</div>
  <div className="flex"><span>已選 {selected.length} 章 · 約 {count.toLocaleString()} 字元</span><span>單次上限 {Number(config.max_source_chars||80000).toLocaleString()} 字元</span><button className="primary" disabled={busy||ongoing||!!editing||!selected.length||!config.model||config.backend==='convert'} onClick={()=>run(start)}>理解所選章節</button></div>
  <small className="muted">字元估算包含排版標記，送出時以完整可讀原文檢查。超限會停止，不截斷章節。模型本身的上下文容量仍以服務設定為準。</small>
  {job&&<p role="status" className="understanding-progress" data-state={job.state}>{statusLabel(job.state)} · {job.done}/{job.total} 份理解工作<br/>{['queued','running','paused'].includes(job.state)?'模型正在閱讀與整理所選內容。':job.error}</p>}
  {error&&<p role="alert">{error}</p>}
  <div className="flex understanding-result-heading"><h3>大綱與人物關係</h3><button disabled={busy||!!editing} onClick={onTerms}>核對重要詞語 ↗</button></div>
  <p className="muted">大綱與詞語分別核准。修改已核准大綱後，需重新啟用；既有譯稿不會自動改寫。</p>
  <div className="understanding-results">{results.map(row=>{
   const editingThis=editing?.id===row.id,value=editingThis?draft:row.content;
   return <article className="understanding-result" key={row.id}>
    <div className="flex"><b>第 {row.chapters.map(c=>c+1).join('、')} 章</b><span className="badge">{row.active_chapters.length?'已用於第 '+row.active_chapters.map(c=>c+1).join('、')+' 章':row.state==='rejected'?'已略過':'待核對／未啟用'}</span><small>{row.model.backend} · {row.model.model}</small></div>
    <label className="field-label">整體大綱</label>{editingThis?<textarea disabled={busy} aria-label="編輯整體大綱" maxLength={6000} value={value.overview} onChange={e=>setDraft({...draft,overview:e.target.value})}/>:<p className="outline-text">{value.overview}</p>}
    {value.chapters.map((c,i)=><section key={c.chapter}><b>{c.chapter+1}. {titles[c.chapter]}</b>{editingThis?<textarea disabled={busy} aria-label={'編輯第 '+(c.chapter+1)+' 章摘要'} maxLength={4000} value={c.summary} onChange={e=>setDraft({...draft,chapters:draft.chapters.map((v,n)=>n===i?{...v,summary:e.target.value}:v)})}/>:<p className="outline-text">{c.summary}</p>}</section>)}
    {!!value.relationships.length&&<h4>人物關係</h4>}{value.relationships.map((r,i)=><section className="understanding-relation" key={i}>{editingThis?<input disabled={busy} aria-label={'編輯人物關係 '+(i+1)} maxLength={500} value={r.description} onChange={e=>setDraft({...draft,relationships:draft.relationships.map((v,n)=>n===i?{...v,description:e.target.value}:v)})}/>:<p>{r.description}</p>}<blockquote>{r.evidence}</blockquote>{editingThis&&<button onClick={()=>setDraft({...draft,relationships:draft.relationships.filter((_,n)=>n!==i)})}>移除此關係</button>}</section>)}
    <label className="field-label">待釐清事項</label>{editingThis?<textarea disabled={busy} aria-label="編輯待釐清事項" maxLength={3000} value={value.uncertainties} onChange={e=>setDraft({...draft,uncertainties:e.target.value})}/>:<p className="outline-text">{value.uncertainties||'未列出'}</p>}
    <div className="flex">{editingThis?<><button disabled={busy} onClick={()=>{if(confirm('放棄尚未儲存的大綱修改？')){setEditing(null);setDraft(null);}}}>取消編輯大綱</button><button disabled={busy} className="primary" onClick={()=>run(save)}>儲存大綱修改</button></>:<><button disabled={busy||!!editing} onClick={()=>{setEditing(row);setDraft(structuredClone(row.content));}}>編輯大綱</button><button disabled={busy||!!editing} className="primary" onClick={()=>run(()=>review(row,'accept'))}>核准並用於翻譯</button>{!!row.active_chapters.length&&<button disabled={busy||!!editing} onClick={()=>run(()=>review(row,'disable'))}>停用大綱</button>}{!row.active_chapters.length&&<button disabled={busy||!!editing} onClick={()=>run(()=>review(row,'reject'))}>略過大綱</button>}</>}</div>
   </article>;
  })}{!results.length&&<p className="muted">尚無大綱。選取章節後，以長篇理解模型建立第一份結果。</p>}</div>
 </section></div>;
}
