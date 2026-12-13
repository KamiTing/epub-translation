import React,{useEffect,useRef,useState} from 'react';
import {createPortal} from 'react-dom';
import {rawSelection} from './textProjection.mjs';
import {partRanges} from './editorParts.mjs';
import './contextPreview.css';
import ReferenceChoice from './ReferenceChoice.jsx';

const stages=[
 ['translate','初譯','translation'],['understand','長篇理解','understanding'],
 ['audit','審核','audit'],['recheck','複查','understanding'],['repair','局部修正','understanding']
];
const number=n=>n==null?'未知':n.toLocaleString('zh-TW');
const range=cp=>cp[0]+1===cp[1]?'第 '+(cp[0]+1)+' 字':'第 '+(cp[0]+1)+'–'+cp[1]+' 字';

function safeProfile(p){
 const fields=['protocol','service_kind','backend','model','local_only','output_mode','draft_policy','max_source_chars',
  'context_window_tokens','output_reserve_tokens','input_budget_tokens','max_total_input_tokens','max_integrity_rounds'];
 const out=Object.fromEntries(fields.filter(k=>p[k]!=null&&p[k]!=='').map(k=>[k,p[k]]));
 if(['chat','responses'].includes(p.backend)){
  const url=new URL(p.base_url);
  out.base_url=url.origin+(/^\/v1\/?$/.test(url.pathname)?'/v1':'');
 }
 return out;
}

export default function ContextPreview({language,api,unit,dirty,editor,draftView,profiles,runs}){
 const [session,open]=useState(null);
 function begin(){
  const cp=editor.current?.selectionStart||0;
  const ranges=partRanges(unit,draftView);
  const selected=ranges.findIndex(r=>cp<=r.end);
  const part=(unit.parts||[unit])[selected<0?ranges.length-1:selected];
  const base={chapter:unit.chapter,unit:unit.id,part:part.block_id||part.id,version:unit.version};
  if(!unit.selected&&draftView.raw===unit.source_text){
   try{
    const {start}=rawSelection(draftView,cp,cp);
    base.source_cp=Array.from(draftView.raw.slice(0,start)).length;
   }catch{/* Cursor on a marker. Use the adjacent original paragraph. */}
  }
  const run=runs.find(r=>['running','pausing','paused'].includes(r.state)&&r.chapters?.some(c=>c.chapter===unit.chapter));
  open({base,language:run?run.config.chapter_languages?.[unit.chapter]:language,
        profiles:run?.config||profiles,locked:!!run,book:unit.book});
 }
 return <>
  <button className="wp-trigger" disabled={dirty} title={dirty?'請先儲存人工修改':'依游標所在段落，在本機檢視各階段可用的原文、譯稿和證據'} onClick={begin}>上下文預覽</button>
  {session&&createPortal(<PlanDialog api={api} session={session} close={()=>open(null)}/>,document.body)}
 </>;
}

function PlanDialog({api,session,close}){
 const ref=useRef(null),scroll=useRef(null),seq=useRef(0),cursor=useRef(null);
 const local=['zh-Hans','zh-Hant'].includes(session.language);
 const [stage,setStage]=useState('translate'),[data,setData]=useState(null),[error,fail]=useState('');
 const [retry,refresh]=useState(0),[read,show]=useState(null);
 const path='/books/'+session.book+'/context-preview';
 const request=useRef(null);
 useEffect(()=>{
  const dialog=ref.current;
  dialog.showModal();
  return ()=>{seq.current++;dialog.close();};
 },[]);
 useEffect(()=>{
  const id=++seq.current;
  setData(null);fail('');show(null);
  const role=stages.find(s=>s[0]===stage)[2];
  try{
   const profile=local?{backend:'convert',local_only:true,protocol:'local_text',draft_policy:session.profiles.translation.draft_policy||'reuse'}:safeProfile(session.profiles[role]||session.profiles.understanding||{});
   request.current={...session.base,stage,profile,position:cursor.current};
   api(path,request.current).then(result=>{
    if(id!==seq.current)return;
    cursor.current=result.where.cursor;
    setData(result);
   }).catch(e=>{if(id===seq.current)fail(e.message);});
  }catch(e){fail('請先檢查模型服務網址和設定。');}
  return ()=>{seq.current++;};
 },[stage,retry]);
 useEffect(()=>{
  if(!data||!scroll.current)return;
  const box=scroll.current,focus=box.querySelector('[data-focus="true"]');
  box.scrollTop=0;
  if(focus){
   const extra=focus.getBoundingClientRect().top-box.getBoundingClientRect().top;
   if(extra>box.clientHeight*.53)box.scrollTop=extra-(box.querySelector('.wp-status')?.offsetHeight||0)-12;
  }
 },[data]);
 function go(position){cursor.current=position;refresh(x=>x+1);}
 async function lookup(row,offset=0){
  const id=seq.current;
  show({row,busy:true});
  try{
   const page=await api(path,{...request.current,plan_id:data.plan_id,lookup:row.id,offset});
   if(id===seq.current)show({row,page,text:(offset?read.text:'')+page.source});
  }catch(e){if(id===seq.current)show({row,error:e.message});}
 }
 const where=data?.where;
 return <dialog className="wp-dialog" ref={ref} aria-labelledby="wp-title"
   onCancel={e=>{e.preventDefault();close();}} onKeyDown={e=>e.stopPropagation()}>
  <header className="wp-head">
   <div><h2 id="wp-title">上下文預覽</h2>
    <p>本機試算 · 不呼叫模型，不更動譯稿。實際分批依工作範圍與模型容量調整。</p></div>
   <button className="wp-x" aria-label="關閉上下文預覽" onClick={close}>×</button>
  </header>
  <nav className="wp-tabs" aria-label="選擇預覽階段">
   {local?<strong>{session.language==='zh-Hant'?'繁中整理':'簡中轉繁'} · 本機處理，不派送模型</strong>:stages.map(([id,title])=><button key={id} aria-pressed={stage===id} onClick={()=>setStage(id)}>{title}</button>)}
  </nav>
  {!data?<div className="wp-loading" role="status">{error?<>{error} <button onClick={()=>go(null)}>重新讀取目前段落</button></>:'正在本機核對段落位置…'}</div>:
   <>
    <div className="wp-nav">
     <div><small>{[data.series,data.volume,'第 '+(data.chapter+1)+' 章'].filter(Boolean).join(' ／ ')}</small>
      <b aria-live="polite">第 {where.paragraph} / {where.total} 段 <small>· 本章場景 {where.scene}</small></b></div>
     <div className="wp-nav-actions">
      <button disabled={!where.previous} onClick={()=>go(where.previous)}>上一窗</button>
      <button disabled={!where.previous_paragraph} title="上一段" aria-label="上一段" onClick={()=>go(where.previous_paragraph)}>‹</button>
      <button onClick={()=>go(null)}>回到游標</button>
      <button disabled={!where.next_paragraph} title="下一段" aria-label="下一段" onClick={()=>go(where.next_paragraph)}>›</button>
      <button disabled={!where.following} onClick={()=>go(where.following)}>下一窗</button>
     </div>
    </div>
    <div className="wp-split" key={data.plan_id}>
     <div className="wp-copy" ref={scroll} aria-label="取用文字">
      <div className="wp-status"><div className="wp-row"><h3>本次目標 · {data.targets.length} 段</h3>
       <span className={data.blocked.length?'wp-warn':'wp-ok'}>{data.decision}</span></div>
      {data.blocked.map(m=><p className="wp-warning" key={m}>{m}</p>)}</div>
      {data.targets.map(row=><Passage key={row.id+row.cp[0]} row={row} focus={row.paragraph===where.paragraph}/>)}
      <h3>唯讀前後文 · {data.readonly.length} 處</h3>
      {!data.readonly.length&&<p className="wp-note">此範圍沒有可加入的相鄰文字。</p>}
      {data.readonly.map(row=><Passage key={row.id+row.cp[0]} row={row} readonly/>)}
     </div>
     <aside className="wp-side" aria-label="取用依據與預算">
      <h3>{session.locked?'原工作使用的模型':'目前選用的模型'}</h3>
      {local?<p>沒有模型請求。只整理目前區塊，畫面中的前後文供本機閱讀。</p>:<>
      <p><strong>{data.model||'未指定模型'}</strong><br/>{data.destination}</p>
      {data.hierarchy&&<section className="scope-contract"><b>這一步能讀取</b><p>{data.hierarchy.read}</p>
       <b>這一步能提交</b><p>{data.hierarchy.write}</p>
       {data.hierarchy.volume_note&&<><b>本章適用的卷內設定</b><p>{data.hierarchy.volume_note}</p></>}
       <small>最多可參考前面 {data.hierarchy.prior_chapters} 章，仍須符合引用權限與視窗上限。</small>
      </section>}
      <Budget value={data.budget}/></>}
      {['translate','understand'].includes(stage)&&<ReferenceChoice info={data.references} session={session} api={api} onSaved={()=>refresh(n=>n+1)}/>}
      <h3>稱呼與證據 · {data.evidence.length} 筆</h3>
      {data.evidence.map((r,i)=><div className="wp-evidence" key={i}><b>{r.source} → {r.target}</b><small>{r.required?'必讀':'選配'} · {r.kind} · {r.location}</small></div>)}
      {data.notices.map(m=><p className="wp-note" key={m}>{m}</p>)}
      <details><summary>可補讀原文 · {data.lookups.length} 處</summary>
       <p className="wp-note">只在本機讀取。列出的內容尚未加入本窗。</p>
       {data.lookups.map(row=><div className="wp-lookup" key={row.id}>
        <button disabled={read?.busy} onClick={()=>lookup(row)}>第 {row.paragraph} 段 · {range(row.cp)}</button>
        <small>{row.reason} · {number(row.bytes)} bytes</small>
        {read?.row.id===row.id&&<div role="status">{read.busy?'讀取中…':read.error||read.text}
         {read.page?.next_offset!=null&&<button onClick={()=>lookup(row,read.page.next_offset)}>接著讀</button>}</div>}
       </div>)}
      </details>
      <details><summary>原文位置與可見範圍</summary>
       <p>{data.restriction}</p>
       <Location where={where}/>
      </details>
     </aside>
    </div>
   </>}
 </dialog>;
}

function Passage({row,focus,readonly}){
 const readings=row.ruby?.filter(note=>!note.emphasis).length||0;
 const label=!readings?'原稿著重號':readings===row.ruby?.length?'原稿讀音':'原稿讀音與著重號';
 const flags=row.ruby?.length?row.flags.filter(f=>f!=='注音'):row.flags;
 return <article className={'wp-passage'+(readonly?' wp-quiet':'')} data-focus={!!focus}>
  <small>{focus?'目前段落 · ':''}第 {row.paragraph} 段 · {range(row.cp)}
   {readonly&&(row.required?' · 必讀':' · 選配')}{row.reason&&' · '+row.reason}</small>
  <p>{row.source}</p>
  {row.local_retry&&<small>初譯時這一行的格式位置不明，已分開補譯。請留意前後語氣。</small>}
  {row.ruby?.length>0&&<details className="wp-ruby">
    <summary>{label} · {row.ruby.length} 處{row.ruby.some(r=>r.check)?' · 留意別稱或特殊讀法':''}</summary>
    {row.ruby.map((note,i)=><div key={i}>
     <span><b>{note.base}</b>　{note.reading||'未標出讀音'}{note.emphasis&&'（著重號）'}
      {note.selected&&<strong> → {note.selected}（目前選稿）</strong>}
      {note.source_only&&<strong> · 僅原文，譯文保留整句</strong>}</span>
     <small>{range(note.cp)}{note.check?' · 留意語意':''}</small>
    </div>)}
    <small>{readings>0?'中文譯文保留著重號，日文讀音只顯示在原文。':'這些點表示強調。原文與譯文都會保留。'}</small>
  </details>}
  {row.speaker_hint&&<small>說話者候選 · {row.speaker_hint}（依句型推測）</small>}
  {row.draft&&<p className="wp-draft"><small>已選譯文 · {range(row.draft_ref.cp)}</small>{row.draft}</p>}
  {row.candidate&&<p className="wp-candidate"><small>修正候選 · 尚未套用</small>{row.candidate}</p>}
  {row.verdict&&<small>上次審核 · {row.verdict==='approved'?'通過':'未通過，不帶入複查'}</small>}
  {flags.length>0&&<small>{flags.join(' · ')}</small>}
 </article>;
}

function Budget({value:b}){
 const percent=Math.min(100,b.first_bytes/Math.max(1,b.available)*100);
 return <div className="wp-budget"><div className="wp-row"><b>預計輸入</b><span>{number(b.first_bytes)} / {number(b.available)} bytes</span></div>
  <div className="wp-meter"><div style={{width:percent+'%',background:b.first_bytes>b.available?'#f0bf74':undefined}}/></div>
  <small>依 UTF-8 位元組保守估算。尚未呼叫模型，實報 Token 未知。</small>
  <details><summary>容量與保留量</summary>
   <dl>{[['設定的總視窗',b.model_context],['輸入上限',b.input_limit],['預留格式與工具',b.allowance],
    ['輸出預留',b.output_reserve],['累計輸入上限',b.total_limit],['實際隱藏開銷',b.provider_overhead],
    ['目標原文 bytes',b.source_bytes],['目標與必讀 bytes',b.required_bytes],['補讀原文 bytes',b.lookup_bytes],
    ['單頁上限 bytes',b.page_bytes]].map(([k,v])=><div className="wp-row" key={k}><dt>{k}</dt><dd>{number(v)}</dd></div>)}</dl>
    <small>{b.source==='legacy_character_guard_times_four'?'未指定輸入上限，依字元保護值的 4 倍試算。 ':null}容量設定單位為 Token，以每 1 byte 折算 1 單位。格式與工具預留量為試算值，尚未套用實際模型模板。</small>
  </details>
 </div>;
}

function Location({where}){
 const pos=where.location;
 return <div className="wp-location">
  <p>{pos.line!=null?'TXT 第 '+pos.line+' 行 · bytes ['+pos.bytes.join(', ')+')':
    pos.path?'EPUB 原書 · '+pos.path:'舊工作檔只提供工作位置，無法作為原書引用證據。'}</p>
  {pos.path&&pos.evidence_eligible&&<details open={pos.slots.length<4}>
   <summary>原書文字位置 · {pos.slots.length} 處</summary>
   {pos.slots.map((s,i)=><div key={i}><code>{s.xpath}</code> · {s.slot} [{s.cp.join(', ')})</div>)}
  </details>}
  {pos.working&&<details><summary>整理後的工作位置</summary><code>{pos.working.xpath}</code></details>}
  <p>段內碼點 [{pos.ref.cp.join(', ')})<br/>畫面 UTF-16 [{pos.utf16.join(', ')})</p>
  <small>從 0 起算，區間不含終點。以上為本窗定位句。選稿缺少句內對齊時，以原段落為準。</small>
  <small>來源版本 {pos.ref.source.slice(0,12)} · 段落 {pos.ref.id.slice(0,12)}</small>
 </div>;
}
