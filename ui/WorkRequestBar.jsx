import React,{useEffect,useRef,useState} from 'react';
import {createPortal} from 'react-dom';
import {RangeDialog,readPlan,storePlan,clearPlan,enterWork} from './Hierarchy.jsx';
import ChapterLanguage,{languageSummary,routeName} from './ChapterLanguage.jsx';
import {destination} from './modelProfiles.mjs';
import {levelLabel} from './ReasoningPicker.jsx';
import ReviewPolicy from './ReviewPolicy.jsx';
import {reviewPolicy,reviewPolicyLabel} from './reviewPolicy.mjs';
import {pipelineProgress} from './pipelineProgress.mjs';
import VolumeHandoff,{VolumePreview} from './VolumeHandoff.jsx';
import {resumeProfiles} from './workRequestState.mjs';
import {sessionClient} from './sessionStore.mjs';
import {readLocal,writeLocal} from './Reader.jsx';

const phase={translate:'初譯',understand:'長篇理解',audit:'審核',recheck:'複查',resolve:'自動處理疑點',apply:'整理採用與待確認結果',await_human:'等待人工確認',done:'處理結束'};
const names={running:'處理中',pausing:'本階段完成後暫停',paused:'已暫停',completed:'所選範圍已完成',completed_with_warnings:'自動處理完成，尚有疑點',completed_with_issues:'範圍已處理，仍有待確認項目',cancelled:'已結束，已保存稿保留'};
const waitReason={
 manual_hold:'已保留待判，解除前不自動處理。',manual_reject:'已駁回，保留現稿。',
 claim_dependency:'譯法依賴待判身分或關係，請先確認對應主張，再沿用檢查結果。',
 stale_finalization:'人工定案的依據已變更，請重新確認現稿。',
 working_copy:'尚有未儲存的修改，請先儲存或捨棄。',
 identity_dependency:'稱呼依據尚待確認，請先檢查相關人物的定案。',
 locked_missing:'鎖定的區塊沒有選稿，請先檢查內容。'
};
function PolicyImpact({preview}){
 const machine=preview.workflow.review_mode==='machine';
 const before=preview.previous_workflow;
 const impact=useRef(null);
 useEffect(()=>{impact.current?.scrollIntoView({block:'start'});},[preview]);
 return <section role="status" className="policy-impact" ref={impact}><h3>變更後的處理範圍</h3>
  {machine&&<p>每段修正上限　{before?.review_mode==='machine'?`${before.max_repair_rounds} 輪 → `:''}{preview.workflow.max_repair_rounds} 輪</p>}
  {preview.chapters.map(c=><div key={c.chapter}>
   <p>第 {c.chapter+1} 章 · 沿用 {c.reused_units} 段，處理 {c.processing_units} 段 · {phase[c.next_stage]||c.next_stage}</p>
   {c.impact&&<>
    <p>人工已定案 {c.impact.confirmed} 段 · 待親閱 {c.impact.personal} 段（新增 {c.impact.new_personal} 段） · 等待套用 {c.impact.pending_apply} 段</p>
    <small>預計補初稿 {c.impact.draft_targets} 段，長篇理解與檢查尚需 {c.impact.check_stages} 個階段。{c.impact.conditional?'若仍有未解疑點，最多新增 '+c.impact.resolution_upper_bound+' 輪段落裁決與修補。':'無新增段落裁決。'}</small>
   </>}
   {c.awaiting_confirmation?.length>0&&<p>另有 {c.awaiting_confirmation.length} 段等待處理。{[...new Set(Object.values(c.waiting_reasons).map(r=>waitReason[r.reason]))].join(' ')}</p>}
   {c.repairs?.length>0&&<details open={c.repairs.length<=5}>
    <summary>已有修補紀錄 {c.repairs.length} 段 · 重新嘗試 {c.repairs.filter(r=>r.action==='retry').length} 段</summary>
    {c.repairs.map(r=><p key={r.unit}>第 {r.ordinal+1} 段 · 已用 {r.used} 輪 · {
     r.action==='preserve'?'保留已存結果':
     r.action==='retry'?`重新嘗試，最多 ${r.remaining} 輪`:
     r.remaining?`最多再開 ${r.remaining} 輪`:'完成進行中的步驟，不再加開新一輪'
    }</p>)}
   </details>}
  </div>)}
  <p>{preview.message}</p>
 </section>;
}
function WaitingList({preview,chapters,onOpenUnit}){
 const [limit,setLimit]=useState(8);
 if(!preview.counts.waiting)return null;
 const rows=preview.execution_plan.flatMap(p=>(p.awaiting_confirmation||[]).map(key=>({
  key,chapter:p.chapter,...p.waiting_reasons[key]
 })));
 return <details className="work-waiting">
  <summary>暫不處理 {preview.counts.waiting} 個區塊 · 查看原因</summary>
  <p>{preview.counts.processing?'其他區塊可繼續處理。':'目前沒有可派送的區塊。'}已保留現稿，重新翻譯也會保護人工定案內容。</p>
  <ol>{rows.slice(0,limit).map(r=><li key={r.key}><div>
   <span>{chapters.find(c=>c.id===r.chapter)?.title||`第 ${r.chapter+1} 章`} · {waitReason[r.reason]||'需要人工確認。'}</span>
   <button type="button" onClick={()=>onOpenUnit(r.depends_on?.[0]||r.key)}>{r.depends_on?.length?'查看依據段落':'查看段落'}</button>
  </div></li>)}</ol>
  {rows.length>limit&&<button type="button" onClick={()=>setLimit(n=>n+8)}>再顯示 {Math.min(rows.length-limit,8)} 個區塊</button>}
 </details>;
}

export default function WorkRequestBar({unitId,onOpenUnit,go,statusRevision,languages,draftSummary,blocked=false,onDispatch,volumes=[],book,chapter,chapters,profiles,onDraftPolicy,api,runs,jobs,onSettings,onDetails,workMode,onWorkMode,customContent,onStarted,ready}){
 const client=sessionClient(api,`/books/${book.id}/session/setup`);
 const [scope,setScope]=useState('chapter'),[chosen,setChosen]=useState([]),[loaded,setLoaded]=useState(false),[expanded,setExpanded]=useState(false),[preview,setPreview]=useState(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 const [workflow,setWorkflow]=useState(reviewPolicy());
 const [picking,pick]=useState(false),[queue,setQueue]=useState(()=>readPlan(book.id));
 const requestWork=queue.find(w=>w.book===book.id);
 const layered=scope==='hierarchy';
 const [policyDraft,setPolicyDraft]=useState(null),[policyPreview,setPolicyPreview]=useState(null),[policyError,setPolicyError]=useState('');
 const [retry,setRetry]=useState(0),[showRange,setShowRange]=useState(false);
 const [loadError,setLoadError]=useState(''),[loadRetry,setLoadRetry]=useState(0);
 const intent=useRef(''),key=useRef(crypto.randomUUID()),sending=useRef(false);
 const active=runs.find(r=>['running','pausing','paused'].includes(r.state)),other=jobs.find(j=>j.book===book.id&&['queued','running','paused'].includes(j.state));
 useEffect(()=>{let live=true;setLoaded(false);setLoadError('');client.load().then(s=>{if(!live)return;setWorkflow(reviewPolicy(s.data.workflow));setScope(requestWork?'hierarchy':s.data.scope||'chapter');setChosen(requestWork?.chapters||s.data.chapters||[]);setExpanded(workMode!=='auto'||readLocal('work-options:'+book.id,false));setLoaded(true);}).catch(e=>{if(live)setLoadError(e.message);});return()=>{live=false;};},[book.id,loadRetry]);
 useEffect(()=>{if(!policyDraft)return;const close=e=>{if(e.key==='Escape'&&!busy){e.stopImmediatePropagation();setPolicyDraft(null);}};document.addEventListener('keydown',close,true);return()=>document.removeEventListener('keydown',close,true);},[!!policyDraft,busy]);
 const previousMode=useRef(workMode);
 useEffect(()=>{if(previousMode.current!==workMode){setExpanded(workMode!=='auto');writeLocal('work-options:'+book.id,workMode!=='auto');previousMode.current=workMode;}},[workMode,book.id]);
 const selected=scope==='chapter'?[chapter]:chosen;
 // Ask the same reuse planner used by preview/start before blocking on language.
 // No credentials or model connections are required to determine scope.
 const [range,setRange]=useState(null);
 const rangeKey=scope==='remaining'&&!active&&loaded&&ready&&workMode==='auto'?JSON.stringify({
  bid:book.id,revision:statusRevision,policy:profiles.translation.draft_policy||'reuse',
  workflow,overrides:languages.overrides,retry
 }):null;
 useEffect(()=>{
  if(!rangeKey){setRange(null);return;}
  let live=true;
  const {bid,policy,workflow,overrides}=JSON.parse(rangeKey);
  const timer=setTimeout(()=>api('/books/'+bid+'/pipeline/remaining',{
   profiles:{translation:{draft_policy:policy}},workflow,language_overrides:overrides
  }).then(value=>{if(live)setRange({key:rangeKey,...value});})
    .catch(err=>{if(live)setRange({key:rangeKey,error:err.message});}),120);
  return ()=>{live=false;clearTimeout(timer);};
 },[rangeKey]);
 const remaining=rangeKey&&range?.key===rangeKey?range:null;
 const emptyRange=remaining?.chapters?.length===0;
 const summary=languageSummary(languages,scope==='remaining'?remaining?.chapters||[]:['chapter','selected','hierarchy'].includes(scope)?selected:null);
 const activeLanguages=Object.values(active?.config?.chapter_languages||{});
 const local=active?!!activeLanguages.length&&!activeLanguages.includes('ja'):summary.local;
 const modelReady=!summary.blocked&&(local||(profiles.translation.backend!=='convert'&&profiles.translation.model&&profiles.understanding.model&&(!workflow.audit||(profiles.audit||profiles.understanding).model)));
 const draftPolicy=local&&scope!=='remaining'&&profiles.translation.draft_policy==='reunderstand'?'reuse':profiles.translation.draft_policy||'reuse';
 const requestProfiles={translation:{...profiles.translation,draft_policy:draftPolicy},understanding:profiles.understanding,audit:profiles.audit};
 const request=JSON.stringify({profiles:requestProfiles,workflow,scope,language_overrides:languages.overrides,...(layered?{selection:requestWork?.selection}:['chapter','selected'].includes(scope)?{chapters:selected}:{})});
 useEffect(()=>{if(!loaded||!ready||active||!modelReady||workMode!=='auto'){setPreview(null);setError('');return;}let live=true;setPreview(null);setError('');key.current=crypto.randomUUID();intent.current=request;
  const timer=setTimeout(()=>{const body=JSON.parse(request);if((body.chapters||[]).some(c=>c==null)||scope==='selected'&&!chosen.length)return;
   api(`/books/${book.id}/pipeline/preview`,body).then(p=>{if(live&&intent.current===request)setPreview({...p,intent:request});}).catch(e=>{if(live)setError(e.message);});},200);
  return()=>{live=false;clearTimeout(timer);};
 },[request,loaded,ready,!!active,!!modelReady,workMode,retry,statusRevision]);
 async function persist(nextScope=scope,nextChosen=chosen){return client.patch({scope:nextScope,chapters:nextChosen,workflow});}
 const matchVolume=scope==='selected'&&volumes.length>1&&volumes.find(v=>v.chapters.length===chosen.length&&v.chapters.every((id,i)=>chosen[i]===id));
 function chooseScope(value){
  if(value==='hierarchy'){pick(true);return;}
  clearPlan(book.id);setQueue([]);
  const v=volumes.find(vol=>vol.id===value);
  if(v){setScope('selected');setChosen(v.chapters);persist('selected',v.chapters).catch(e=>setError(e.message));return;}
  if(value==='selected'&&matchVolume){setChosen([]);setScope('selected');persist('selected',[]).catch(e=>setError(e.message));return;}
  setScope(value);persist(value).catch(e=>setError(e.message));}
 function chooseChapters(value){setChosen(value);persist(scope,value).catch(e=>setError(e.message));}
 async function start(){if(sending.current||active||other)return;sending.current=true;setBusy(true);setError('');try{
  if(!preview||preview.intent!==request)throw Error('處理範圍已變更，請等待新預覽。');
  if(!modelReady)throw Error('請先確認各章語言及模型。');
  await persist();await api(`/books/${book.id}/pipeline`,{...JSON.parse(request),request_key:key.current,preview_revision:preview.preview_revision});await onStarted();
 }catch(e){setError(e.message);}finally{sending.current=false;setBusy(false);}}
 async function action(value){if(sending.current)return;sending.current=true;setBusy(true);setError('');try{await api(`/books/${book.id}/pipeline/${active.id}/action`,{action:value,...(value==='pause_volume'?{before:active.handoff?.next_boundary}:{}),...(value==='resume'?{profiles:resumeProfiles(active.config,profiles),volume_confirmation:active.handoff?.confirmation}:{})});await onStarted();}catch(e){setError(e.message);}finally{sending.current=false;setBusy(false);}}
 async function reselect(){
  if(sending.current||active?.state!=='paused')return;
  if(!confirm('結束這個暫停工作並重新選擇範圍？已保存譯稿、人工鎖定稿及工作紀錄都會保留。下一步可選章節與模型；按「開始翻譯」才會呼叫模型。'))return;
  sending.current=true;setBusy(true);setError('');
  try{const ids=active.chapters.map(c=>c.chapter);await api(`/books/${book.id}/pipeline/${active.id}/action`,{action:'cancel'});const next=active.config.unit_scope?'hierarchy':'selected';setScope(next);setChosen(ids);setExpanded(true);setShowRange(false);onWorkMode('auto');if(next==='hierarchy')pick(true);await persist(next,ids);await onStarted();}
  catch(e){setError(e.message);await onStarted();}finally{sending.current=false;setBusy(false);}
 }
 const personalOnly=!!preview?.counts?.personal&&preview.counts.processing===0&&preview.execution_plan.some(p=>p.personal_due>0);
 const noWork=!personalOnly&&!!preview?.chapters.length&&preview.intent===request&&preview.counts?.processing===0&&
  preview.execution_plan.every(p=>['done','await_human'].includes(p.next_stage)&&!p.pending_apply);
 const current=active?.chapters.find(c=>c.state==='running')||active?.chapters.find(c=>c.stage!=='done');
 const shown=active?.config||profiles;
 const shownWorkflow=reviewPolicy(active?.config.workflow||workflow);
 function changeWorkflow(change){const next=reviewPolicy(change);setWorkflow(next);client.patch({workflow:next}).catch(e=>setError(e.message));}
 async function previewPolicy(){setBusy(true);setPolicyError('');try{setPolicyPreview(await api(`/books/${book.id}/pipeline/${active.id}/policy`,{workflow:policyDraft}));}catch(e){setPolicyError(e.message);}finally{setBusy(false);}}
 async function savePolicy(){if(!policyPreview||sending.current)return;sending.current=true;setBusy(true);setPolicyError('');try{await api(`/books/${book.id}/pipeline/${active.id}/policy`,{workflow:policyDraft,preview_revision:policyPreview.preview_revision,apply:true});setWorkflow(policyDraft);await client.patch({workflow:policyDraft});setPolicyDraft(null);setPolicyPreview(null);await onStarted();}catch(e){setPolicyError(e.message);setPolicyPreview(null);}finally{sending.current=false;setBusy(false);}}
 return <section className="work-request-bar" data-active={!!active} aria-label="翻譯控制">{!active&&<label>這次要做什麼？<select aria-label="翻譯處理方式" value={workMode} onChange={e=>onWorkMode(e.target.value)}><option value="auto">翻譯並校對</option><option value="translate">只翻譯</option><option value="check">校對現有譯稿</option></select></label>}<div className="work-request-main">{active?<><div><b>{names[active.state]||active.state}</b><p>{current?`本次第 ${active.chapters.indexOf(current)+1}／${active.chapters.length} 章 · ${chapters.find(c=>c.id===current.chapter)?.title||'第 '+(current.chapter+1)+' 章'} · ${pipelineProgress(current)}`:'正在整理結果'}</p></div><div className="flex">{active.state==='running'&&<button disabled={busy} onClick={()=>action('pause')}>本階段完成後暫停</button>}{active.state==='paused'&&(blocked?<button className="primary" disabled={busy} onClick={onDispatch}>檢查待確認派送</button>:<button className="primary" disabled={busy||active.can_resume===false||!!active.handoff?.error} onClick={()=>action('resume')}>{active.handoff?.confirmation?'確認新分卷並繼續':'依原設定繼續'}</button>)}<button aria-expanded={showRange} onClick={()=>setShowRange(v=>!v)}>{showRange?'收起原範圍':'查看原範圍'}</button>{!local&&active.state==='paused'&&<button disabled={busy||active.worker_active} onClick={()=>{setPolicyDraft(reviewPolicy(active.config.workflow));setPolicyPreview(null);setPolicyError('');}}>變更審查方式</button>}{active.state==='paused'&&<button disabled={busy||active.worker_active} onClick={reselect}>結束此工作並重選範圍</button>}<button onClick={onDetails}>本次進度</button></div></>:workMode!=='auto'?<div><b>{workMode==='translate'?'只翻譯':'校對現有譯稿'}</b><button onClick={()=>onWorkMode('auto')}>返回翻譯並校對</button></div>:<><label>翻譯範圍<select aria-label="翻譯工作範圍" value={matchVolume?.id||scope} disabled={!loaded||busy} onChange={e=>chooseScope(e.target.value)}><option value="chapter">目前章節 · {chapters.find(c=>c.id===chapter)?.title||'先選章節'}</option><option value="selected">指定章節</option><option value="hierarchy">依系列、卷或段落選取</option>{volumes.length>1&&<optgroup label="依卷選擇">{volumes.map(v=><option key={v.id} value={v.id}>{v.title} · {v.chapters.length} 章</option>)}</optgroup>}<option value="remaining">其餘未完成章節</option><option value="book">整本書（依沿用設定處理）</option></select></label><button disabled={!loaded||busy} onClick={()=>pick(true)}>{layered?'重選範圍':'分層選取'}</button><button className="primary" disabled={noWork||!ready||busy||!modelReady||!preview?.chapters.length||preview.intent!==request||!!other} onClick={start}>{busy?'正在建立工作…':noWork?(preview.counts.waiting?'等待人工確認':'無需重跑'):personalOnly?'建立人工校閱清單':`${local?'開始本機整理':'開始翻譯'}${preview?.chapters.length?(layered?' '+preview.counts?.paragraphs+' 段':' '+preview.chapters.length+' 章'):''}`}</button></>}</div>
  {active&&<VolumeHandoff run={active} busy={busy} action={action}/>}
  {picking&&<RangeDialog api={api} book={book.id} current={chapter} initial={queue} close={()=>pick(false)}
    apply={(works,first)=>{
     storePlan(works);pick(false);
     if(first.book!==book.id){clearPlan(book.id);enterWork(go,first.book,first.chapters[0]);return;}
     setScope('hierarchy');setChosen(first.chapters);setQueue(works);setRetry(n=>n+1);
     persist('hierarchy',first.chapters).catch(e=>setError(e.message));
    }}/>}
  {!active&&layered&&queue.length>1&&<details className="series-queue"><summary>系列範圍 · 共 {queue.length} 個工作檔，逐本確認</summary>
   {queue.map(w=><div className="flex" key={w.book}><span>{w.title} · {w.paragraphs} 段</span>
   {w.book===book.id?<b>目前工作</b>:<button onClick={()=>enterWork(go,w.book,w.chapters[0])}>切換工作檔</button>}</div>)}
  </details>}
  {!active&&workMode==='auto'&&preview?.counts&&<div className="hier-preview" role="status">
   {layered&&<strong>已選 {preview.counts.paragraphs} 段 · {preview.counts.units} 區塊</strong>}
   <span>本次處理 {preview.counts.processing} 個區塊</span><span>沿用或保留 {preview.counts.reused} 個</span>
   {preview.counts.personal>0&&<span>待親閱 {preview.counts.personal} 段</span>}
   {preview.counts.human_verified>0&&<span>其中人工定案 {preview.counts.human_verified} 個</span>}
   {preview.counts.carried_analysis>0&&<span>已保留 {preview.counts.carried_analysis} 個區塊的理解結果</span>}
   {preview.counts.pending_apply>0&&<span>等待套用 {preview.counts.pending_apply} 個區塊</span>}
   {preview.counts.pending>0&&<span className="tree-attention">待確認 {preview.counts.pending} 項</span>}
   {preview.included?.some(c=>c.coverage)&&<details><summary>查看所選章節的缺譯與核對範圍</summary>{preview.included.map(c=><p key={c.id}>{c.title} · 本章缺譯 {c.coverage?.gaps} 段 · 稱呼待定 {c.coverage?.pending_names} 區塊 · 語意未核對 {c.coverage?.unchecked} 區塊 · 受保護 {c.coverage?.protected} 區塊</p>)}</details>}
   <VolumePreview visits={preview.volume_visits}/>
   <WaitingList preview={preview} chapters={chapters} onOpenUnit={onOpenUnit}/>
   {noWork&&!preview.counts.waiting&&<small>選取範圍已有可沿用的結果或受保護。你可以重選範圍或調整沿用程度。</small>}
   {preview.execution_plan.some(p=>p.draft_only_units>0)&&<small>{local?'只整理勾選的段落。補齊同區塊後，才會合成完整選稿。':'部分勾選的區塊只做初譯。待段落補齊，選取整個區塊即可校對。'}</small>}
  </div>}
  {rangeKey&&(!remaining?<p role="status">正在排除已完成章節…</p>:remaining.error?<p role="alert">{remaining.error} <button onClick={()=>setRetry(n=>n+1)}>重新檢查範圍</button></p>:emptyRange?<p role="status">已全部完成，沒有需要接續的章節。</p>:<p role="status">待處理 {remaining.chapters.length} 章 · 略過已完成 {remaining.excluded.length} 章</p>)}
  {!active&&workMode!=='check'&&<ChapterLanguage languages={languages} chapters={chapters} summary={workMode==='translate'?draftSummary:summary} busy={busy} draftOnly={workMode==='translate'}/>}
  {current?.tw_progress&&<p role="status">{current.tw_progress.message} · 初稿已保存 {current.tw_progress.saved}/{current.tw_progress.total}</p>}
  {workMode!=='check'&&shown.translation?.conversion_policy?.startsWith('breeze')&&<p className="work-destination">Breeze2 Q4 · 本機逐章轉繁並驗證{shown.translation.conversion_policy==='breeze_mixed'?'（含繁中來源）':'（簡中來源及 Sakura、GalTransl 初譯）'}</p>}
  {(active||workMode==='auto')&&local&&<p className="work-destination">本機離線 · 簡中依設定轉繁，{shown.translation?.conversion_policy==='breeze_mixed'?'繁中也整理用詞':'繁中保留原文'}。只處理未完成部分或選定的重譯範圍，略過長篇理解、審核與複查。
    {!active&&<button onClick={()=>onSettings('translation')}>轉換設定</button>}</p>}
  {(active||workMode==='auto')&&!local&&<>{!active&&<b>日文章節的模型</b>}<div className="work-model-summary"><span>初譯：{shown.translation.model|| (shown.translation.backend==='convert'?'本機簡繁轉換':'尚未選模型')}</span><span>理解／複查：{shown.understanding.model||'尚未選模型'}</span>{(shownWorkflow.audit)&&<span>審核：{(shown.audit||shown.understanding).model||'尚未選模型'}</span>}{!active&&<button onClick={()=>onSettings('translation')}>模型設定</button>}</div>
  <p><b>{reviewPolicyLabel(shownWorkflow)}</b></p><small>{['初譯','長篇理解',...(shownWorkflow.audit?['審核']:[]),...(shownWorkflow.recheck?[shownWorkflow.sampling?'重點複查＋抽查 '+shownWorkflow.sampling.percent+'%':'複查']:[]),shownWorkflow.review_mode==='machine'?(shownWorkflow.audit||shownWorkflow.recheck?'自動處理疑點並採用':'依長篇結果採用，未做獨立語意檢查'):shownWorkflow.adoption==='manual'?'等待人工確認':'疑點由我確認，其餘自動採用'].join(' → ')}</small>
  <p className="work-destination">初譯：{destination(shown.translation)} · 理解／複查：{destination(shown.understanding)}{(shownWorkflow.audit)&&<> · 審核：{destination(shown.audit||shown.understanding)}</>}</p>
  <details className="route-preview"><summary>核對各階段的推理與可見範圍</summary>
   <p>初譯 · {['llama_completion','ollama_generate'].includes(shown.translation.protocol)?'專用翻譯模板':['basalt_chat','ollama_chat'].includes(shown.translation.protocol)?'要求關閉思考':levelLabel(shown.translation.reasoning_effort||'auto')} · 本段原文與相關前文、稱呼及詞條。</p>
   <p>理解 · {levelLabel(shown.understanding.reasoning_effort||'auto')} · 選取範圍的原文、初稿與可讀的前情。</p>
   {shownWorkflow.audit&&<p>審核 · {levelLabel((shown.audit||shown.understanding).reasoning_effort||'auto')} · 待審譯文、修正與證據。</p>}
   {shownWorkflow.recheck&&<p>複查 · {levelLabel(shown.understanding.recheck_effort||shown.understanding.reasoning_effort||'auto')} · 待採用版本與核對結果。</p>}
   <small>依選取範圍讀取可見的前情與卷內設定，排除本機整理章節。系列稱呼與前卷譯例須逐項核准，並符合揭露位置及外送權限。派送後可從「派送紀錄」查看實際回報。</small>
  </details></>}
  {active&&<><p className="muted">續跑沿用原本的語言、處理方式與範圍（{active.config.translation.draft_policy==='retranslate'?'重新完整翻譯':active.config.translation.draft_policy==='reunderstand'?'重新理解':'沿用已完成'}）。若要換模型或章節，請{active.state==='paused'?'按「結束此工作並重選範圍」。':'先暫停，待本階段完成後再重選範圍。'}</p>{showRange&&<section className="work-range-details" aria-label="原工作範圍"><h3>原工作範圍 · {active.chapters.length} 章</h3>{active.chapters.map(c=><p key={c.chapter}><b>{chapters.find(x=>x.id===c.chapter)?.title||`第 ${c.chapter+1} 章`}</b>{active.config.unit_scope?.[c.chapter]&&' · 僅選 '+active.config.unit_scope[c.chapter].paragraphs+' 段'}{active.config.chapter_languages&&' · '+routeName(active.config.chapter_languages[c.chapter])} · {pipelineProgress(c)} · {({pending:'尚未處理',running:'處理中',failed:'失敗待處理',completed:'依本次設定完成',needs_attention:'待確認',paused:'暫停'})[c.state]||c.state}{c.error&&<small> — {c.error}</small>}</p>)}</section>}</>}
  {!active&&!local&&workMode==='auto'&&<ReviewPolicy unitId={unitId} value={workflow} onChange={changeWorkflow} disabled={busy}/>}
  {!active&&workMode==='auto'&&<label className="hier-reuse">沿用程度<select aria-label="已有譯稿處理方式" value={draftPolicy} disabled={busy} onChange={e=>onDraftPolicy(e.target.value)}><option value="retranslate">重新完整翻譯</option>{(!local||draftPolicy==='reunderstand')&&<option value="reunderstand">重新理解</option>}<option value="reuse">沿用已完成</option></select><small>{local?'依現稿與沿用設定在本機整理。':profiles.translation.draft_policy==='retranslate'?'所選範圍重新產生初稿，再接續校對。舊版本保留。':profiles.translation.draft_policy==='reunderstand'?'補齊缺稿後，依設定重新理解與核對。':'補齊缺稿，接續未完成或已失效的階段。'} 人工鎖定稿與未保存的編輯保留。</small></label>}
  {!active&&<>{workMode==='auto'&&!summary.blocked&&!modelReady&&<p>請先選擇日文初譯、長篇理解與已啟用的審核模型，或切換到「只翻譯」。</p>}{other&&<p>已有模型工作執行或暫停中，請先在工作紀錄處理。</p>}
  {runs[0]&&<p role="status">最近一次自動流程：{names[runs[0].state]||runs[0].state}（{runs[0].chapters.length} 章）<button onClick={onDetails}>查看本次結果</button></p>}
  {workMode==='auto'&&scope==='selected'&&!matchVolume&&<div className="chapter-checks">{chapters.map(c=><label className="checkbox" key={c.id}><input type="checkbox" checked={chosen.includes(c.id)} onChange={e=>chooseChapters(e.target.checked?[...chosen,c.id]:chosen.filter(x=>x!==c.id))}/>{c.title}</label>)}</div>}
  <details open={expanded} onToggle={e=>{setExpanded(e.currentTarget.open);writeLocal('work-options:'+book.id,e.currentTarget.open);}}><summary>工作選項與範圍明細</summary><p>人工定案與鎖定稿保留，疑點依上方審查方式處理。</p>{workMode==='auto'&&preview&&<><p>初稿沿用 {preview.draft_counts.reuse} 區塊 · {local?'本機整理':'新處理'} {preview.draft_counts.translate} 區塊 · 保留人工稿或編輯 {preview.draft_counts.protected} 區塊</p>
    {!local&&<p>沿用檢查結果 {preview.execution_plan.reduce((n,p)=>n+p.reused_units,0)} 區塊，其中人工確認或處置 {preview.execution_plan.reduce((n,p)=>n+p.human_reused,0)} 區塊。長篇理解、審核、複查共至少 {preview.long_calls_minimum} 次，分窗和接續可能增加呼叫。</p>}</>}{customContent}{workMode!=="auto"||emptyRange?null:preview?<><p>處理 {preview.chapters.length} 章 · 沿用 {preview.excluded.length} 章 · 缺少初稿 {preview.missing_units} 區塊</p>{preview.execution_plan?.filter(p=>p.analysis_windows).map(p=><p key={'window:'+p.chapter}>第 {p.chapter+1} 章：{p.analysis_windows.status==='ready'?`${p.analysis_windows.local_retry?'局部理解 · ':''}${p.analysis_windows.scene_count??'待定'} 個場景 · ${p.analysis_windows.source_windows} 個長篇來源窗口${p.analysis_windows.needs_synthesis?'，另需整合':''}`:p.analysis_windows.note}</p>)}{preview.included.map(c=><p key={c.id}>處理：{c.title} · {routeName(preview.chapter_languages?.[c.id])}</p>)}{preview.excluded.map(c=><p key={c.id}>沿用：{c.title} · {c.reason}</p>)}</>:<p>{summary.blocked?'確認範圍與語言後即可預覽。':!modelReady?'選擇模型後即可預覽範圍。':scope==='selected'&&!chosen.length?'請勾選章節。':'正在檢查處理範圍…'}</p>}</details></>}
  {loadError&&<p role="alert" className="callout">工作設定載入失敗：{loadError}<button onClick={()=>setLoadRetry(n=>n+1)}>重新載入工作設定</button></p>}
  {active?.worker_active&&active.state==='paused'&&<p role="status">目前階段仍在收尾，完成後才可續跑。</p>}{active?.manual_stop&&<p role="status">{active.manual_stop}</p>}{active?.error&&!active.worker_active&&<p role="alert">{active.error}</p>}{error&&<p role="alert" className="callout">{error}{!busy&&<button onClick={()=>{if(active)setShowRange(true);else{setExpanded(true);setRetry(n=>n+1);}}}>{active?'查看原範圍':'重新檢查範圍'}</button>}</p>}
 {policyDraft&&createPortal(<div className="overlay"><section className="modal review-policy-modal" role="dialog" aria-modal="true" aria-label="變更審查方式"><button className="close" aria-label="關閉審查設定" disabled={busy} onClick={()=>setPolicyDraft(null)}>×</button><h2>變更審查方式</h2><p>保留初稿、已完成的檢查與人工定案。儲存後保持暫停。</p><ReviewPolicy value={policyDraft} onChange={p=>{setPolicyDraft(p);setPolicyPreview(null);}} disabled={busy} checksLocked/>{policyError&&<p role="alert">{policyError}</p>}{policyPreview&&<PolicyImpact preview={policyPreview}/>}<div className="review-policy-actions"><button disabled={busy} onClick={()=>setPolicyDraft(null)}>取消</button>{policyPreview?<button className="primary" disabled={busy} onClick={savePolicy}>儲存審查方式</button>:<button className="primary" disabled={busy} onClick={previewPolicy}>預覽變更影響</button>}</div></section></div>,document.body)}
 </section>;
}
