import {canRepair} from './repairSelection.mjs';
import DispatchPanel from './DispatchPanel.jsx';
import DraftRecovery from './DraftRecovery.jsx';
import ContextPreview from './ContextPreview.jsx';
import {useVolumes} from './VolumePlan.jsx';
import {beforeClose,connectCloseGuard} from './closeState.mjs';
import {consumeLocation} from './SourceCoverage.jsx';
import React,{useState,useEffect,useRef} from 'react';import{createRoot}from'react-dom/client';import './style.css';
import ChapterNavigator from './ChapterNavigator.jsx';
import TranslationCoverage from './TranslationCoverage.jsx';
import ChapterTree from './ChapterTree.jsx';
import {takeTreeJump} from './Hierarchy.jsx';
import WorkspaceContext from './WorkspaceContext.jsx';
import IssuePanel from './IssuePanel.jsx';
import CatalogEditor from './CatalogEditor.jsx';
import TermImpactPreview from './TermImpactPreview.jsx';
import CatalogDiscovery from './CatalogDiscovery.jsx';
import Understanding from './Understanding.jsx';
import ChapterReview from './ChapterReview.jsx';
import BookPipeline from './BookPipeline.jsx';
import WorkRequestBar from './WorkRequestBar.jsx';
import PersonalReview from './PersonalReview.jsx';
import AppRouter from './AppRouter.jsx';
import {ProfileEditor} from './ProfileSettings.jsx';
import {useChapterLanguages,languageSummary} from './ChapterLanguage.jsx';
import {sessionClient,flushSessions} from './sessionStore.mjs';
import {TranslationPanel,statusLabel} from './Workflow.jsx';
import {loadProfile,loadProfiles,safeProfiles,saveProfiles} from './modelProfiles.mjs';
import Reader,{readerDefaults,readLocal,writeLocal} from './Reader.jsx';
import {partRanges,measureParts} from './editorParts.mjs';
import SourceText from './SourceText.jsx';
import {projectText,textSelection,replaceVisible,updateVisible} from './textProjection.mjs';
const api=(path,body)=>window.epub.api(body===undefined?'GET':'POST',path,body);
const emptyTerm={source:'',target:'',kind:'人物',aliases:[],name_forms:[],note:''};
const termFields=t=>({source:t.source,target:t.target,kind:t.kind,note:t.note,name_forms:t.name_forms||[],aliases:typeof t.aliases==='string'?t.aliases.split(/[,，]/).map(x=>x.trim()).filter(Boolean):t.aliases});
function App({projectId,onNavigate,initialMode='edit'}){
 const [workMode,setWorkMode]=useState(()=>readLocal('work-mode:'+projectId,'auto'));
 function chooseWorkMode(value){setWorkMode(value);writeLocal('work-mode:'+projectId,value);setTool('');setFocusEditor(false);if(value!=='auto')writeLocal('work-options:'+projectId,true);requestAnimationFrame(()=>document.querySelector('.work-request-bar')?.scrollIntoView({block:'start'}));}
 const [loadedBooks,setLoadedBooks]=useState(false);
 const [tcUnit,setTcUnit]=useState('');
 const [navOpen,setNavOpen]=useState(true),[pipelineRuns,setPipelineRuns]=useState([]),[tool,setTool]=useState(''),[overview,setOverview]=useState(null),[sessionReady,setSessionReady]=useState(false),[contentView,setContentView]=useState('parallel'),[paneWidths,setPaneWidths]=useState({left:290,right:400});
 const sessionRefs=useRef({}),editorPosition=useRef(null),chapterPositions=useRef({}),layoutSnapshot=useRef(null),stateTimer=useRef(null);
 const[mode,setMode]=useState('edit'),[readerLocation,setReaderLocation]=useState(null),[readingChapter,setReadingChapter]=useState(0),[readerPrefs,setReaderPrefs]=useState(readerDefaults);const readingPosition=useRef(null),unitRequest=useRef(0),listRequest=useRef(0),navigationRequest=useRef(0);
 const[books,setBooks]=useState([]),[bid,setBid]=useState(''),[chapter,setChapter]=useState(0),[units,setUnits]=useState([]),[total,setTotal]=useState(0),[offset,setOffset]=useState(0),[query,setQuery]=useState(''),[termQuery,setTermQuery]=useState('');
 const[active,setActive]=useState(null),[draft,setDraft]=useState(''),[dirty,setDirty]=useState(false),[terms,setTerms]=useState([]),[term,setTerm]=useState({...emptyTerm}),[jobs,setJobs]=useState([]),[events,setEvents]=useState([]);
 const[modal,setModalValue]=useState(''),[language,setLanguage]=useState('ja'),[message,setMessage]=useState(''),[busy,setBusy]=useState(false);
 const [visitedTools,setVisitedTools]=useState([]),[toolDrafts,setToolDrafts]=useState({});
 function setModal(value){if(modal==='settings'&&value!==modal&&settingsDraft&&JSON.stringify(settingsDraft)!==JSON.stringify({translation:config,understanding:understandingConfig,audit:auditConfig,reference:referenceConfig})&&!confirm('捨棄尚未儲存的模型設定？'))return;if(['understanding','discovery'].includes(value)){setMode('edit');setTool(value);setModalValue('');}else setModalValue(value);}
 useEffect(()=>{if(tool)setVisitedTools(old=>old.includes(tool)?old:[...old,tool]);},[tool]);
 const[savedTerm,setSavedTerm]=useState(null),[readerTerm,setReaderTerm]=useState(null),[catalogReadingReturn,setCatalogReadingReturn]=useState(null),[settingsDraft,setSettingsDraft]=useState(null);
 const[importProgress,setImportProgress]=useState(null),[saveConflict,setSaveConflict]=useState(null);
 const[focusEditor,setFocusEditor]=useState(false),[importError,setImportError]=useState('');
 const[grouping,setGrouping]=useState('context');
 const[workflowStep,setWorkflowStep]=useState('prepare'),[understandingRows,setUnderstandingRows]=useState([]),[reviewIndex,setReviewIndex]=useState([]);
 const workflowContext={active:new Set(understandingRows.flatMap(r=>r.active_chapters)).size,terms:terms.filter(t=>t.kind!=='記憶').length};
 const[referenceConfig,setReferenceConfig]=useState(()=>loadProfile('reference'));
 const[config,setConfig]=useState(()=>loadProfile('translation'));
 const[auditConfig,setAuditConfig]=useState(()=>loadProfile('audit'));
 const[understandingConfig,setUnderstandingConfig]=useState(()=>loadProfile('understanding')),[impactPlan,setImpactPlan]=useState(null);
 const[scope,setScope]=useState(()=>readLocal('custom-translation:'+projectId,{}).scope||'chapter'),[onlyMissing,setOnlyMissing]=useState(()=>readLocal('custom-translation:'+projectId,{}).onlyMissing??true),[revs,setRevs]=useState([]),[plan,setPlan]=useState(null),[chosen,setChosen]=useState([]),[oldName,setOldName]=useState(''),[newName,setNewName]=useState(''),[changeScope,setChangeScope]=useState('book'),[lastChange,setLastChange]=useState('');
 useEffect(()=>{writeLocal('custom-translation:'+projectId,{scope,onlyMissing});},[projectId,scope,onlyMissing]);
 const[exportDrafts,setExportDrafts]=useState([]),[exportChosen,setExportChosen]=useState([]),[exportError,setExportError]=useState('');
 const[exportMode,setExportMode]=useState('translated'),[exportDraft,setExportDraft]=useState(false);const searchRef=useRef();
 const[selection,setSelection]=useState(null),[replacement,setReplacement]=useState(''),[rewriteNote,setRewriteNote]=useState('');const editorRef=useRef();
 const termDirty=JSON.stringify(termFields(term))!==JSON.stringify(termFields(terms.find(t=>t.id===term.id)||emptyTerm));
 const draftView=projectText(draft,active||{});
 const[syncText,setSyncText]=useState(false);const sourceRef=useRef(),syncing=useRef(false),composing=useRef(false),editorReturn=useRef(null);
 const [draftReview,setDraftReview]=useState(0);
 const [draftSave,setDraftSave]=useState({});const draftSaveSequence=useRef(0);
 const latestEditor=useRef();latestEditor.current={id:active?.id,dirty,text:draft};
 const book=books.find(b=>b.id===bid);const chapters=book?JSON.parse(book.chapters):[];const currentJob=jobs.find(j=>j.book===bid);const ongoing=currentJob&&['queued','running','paused'].includes(currentJob.state);
 const notify=e=>setMessage(typeof e==='string'?e:e.message);
 async function run(fn){setBusy(true);try{await fn();}catch(e){notify(e);}finally{setBusy(false);}}
 async function refreshBooks(){const data=await api('/books');setBooks(data);setLoadedBooks(true);return data;}
 async function refreshUnits(){if(!bid)return;const p=new URLSearchParams({offset,query});if(chapter!==null)p.set('chapter',chapter);const seq=++listRequest.current;const r=await api(`/books/${bid}/units?${p}`);if(seq===listRequest.current){setUnits(r.items);setTotal(r.total);}}
 async function refreshTerms(){if(bid){const data=await api(`/books/${bid}/terms`);setTerms(data);const changes=await api(`/books/${bid}/changes`);setLastChange(changes[0]?.id||'');return data;}}
 useEffect(()=>{refreshBooks().then(b=>{if(b.some(x=>x.id===projectId))setBid(projectId);else if(b.length&&!projectId)setBid(b[0].id);}).catch(notify);const unsubscribe=window.epub.onCoreExit(()=>notify('核心已停止，請重新啟動譯本工房；已保存資料仍在。'));const h=e=>{if(e.isComposing||composing.current)return;if(e.ctrlKey&&e.key.toLowerCase()==='k'){e.preventDefault();setFocusEditor(false);searchRef.current?.focus();}};document.addEventListener('keydown',h);return()=>{document.removeEventListener('keydown',h);unsubscribe?.();};},[]);
 useEffect(()=>{let live=true;unitRequest.current++;setSessionReady(false);setActive(null);setDirty(false);setSelection(null);refreshTerms().catch(notify);if(!bid)return;
  const workspace=sessionClient(api,`/books/${bid}/session/workspace`),reading=sessionClient(api,`/books/${bid}/session/reader`),setup=sessionClient(api,`/books/${bid}/session/setup`);sessionRefs.current={workspace,reading,setup};
  (async()=>{const [w,r,s]=await Promise.all([workspace.load(),reading.load(),setup.load()]);if(!live)return;const state={...(Object.keys(w.data).length?w.data:readLocal('book-view:'+bid,{}))};const treeJump=takeTreeJump(bid);if(treeJump)Object.assign(state,treeJump);const jump=consumeLocation(bid,'unit');if(jump)Object.assign(state,{unit:jump.unit,query:'',navOpen:true,tool:'',position:null});const pos=r.data.position||readLocal('reader-position:'+bid,null);readingPosition.current=pos;setReaderLocation(pos);setReaderPrefs({...readerDefaults,...(r.data.prefs||readLocal('reader-prefs:'+bid,{}))});setMode(initialMode);setWorkflowStep('review');const restoredChapter=chapters.some(c=>c.id===state.chapter)?state.chapter:chapters[0]?.id??0;setChapter(restoredChapter);setOffset(0);setQuery(state.query||'');setNavOpen(state.navOpen??true);setTool(['translate','check','catalog'].includes(state.tool)?'':state.tool||'');if(['translate','check'].includes(state.tool))setWorkMode(state.tool);setFocusEditor(state.focusEditor||false);setContentView(state.contentView||'parallel');setPaneWidths({left:Math.max(240,Math.min(360,state.paneWidths?.left||290)),right:Math.max(320,Math.min(480,state.paneWidths?.right||400))});chapterPositions.current=state.chapterPositions||{};editorPosition.current=state.position||null;editorReturn.current=state.position||null;setTerm(state.termDraft||{...emptyTerm});setToolDrafts(state.toolDrafts||{});
   const restored=loadProfiles(s.data.profiles);
   setConfig(restored.translation);setUnderstandingConfig(restored.understanding);setAuditConfig(restored.audit);setReferenceConfig(restored.reference);
   const savedDrafts=await api(`/books/${bid}/drafts`);for(const row of savedDrafts){if(row.matches||row.stale)continue;const local=readLocal('draft:'+row.id,null);if(!local||(local.updatedAt||0)<(row.data.updatedAt||0))writeLocal('draft:'+row.id,row.data);}
   if(!live)return;if(state.unit){try{const u=await api('/units/'+state.unit);if(u.book!==bid)throw Error('上次區塊不屬於此書');setChapter(u.chapter);await switchUnit(u);}catch{notify('上次區塊無法定位，已保留草稿並回到可用章節。');}}
   if(live)setSessionReady(true);
  })().catch(e=>{if(live)notify(e);});return()=>{live=false;clearTimeout(stateTimer.current);if(layoutSnapshot.current)workspace.save(layoutSnapshot.current).catch(()=>{});};
 },[bid]);
 function captureEditorPosition(){if(active&&editorRef.current){editorPosition.current={id:active.id,start:editorRef.current.selectionStart,end:editorRef.current.selectionEnd,top:editorRef.current.scrollTop};if(layoutSnapshot.current){layoutSnapshot.current.position=editorPosition.current;clearTimeout(stateTimer.current);stateTimer.current=setTimeout(()=>sessionRefs.current.workspace?.save(layoutSnapshot.current).catch(notify),300);}}}
 useEffect(()=>{
  if(!bid||!sessionReady)return;
  const unit=active?.id||null,changed=unit&&layoutSnapshot.current?.unit!==unit;
  const position=editorPosition.current?.id===unit?editorPosition.current:null;
  const state={mode,chapter,unit,navOpen,tool,focusEditor,query,contentView,paneWidths,position,
   chapterPositions:{...chapterPositions.current},termDraft:termDirty?term:null,toolDrafts};
  layoutSnapshot.current=state;
  writeLocal('book-view:'+bid,state);
  clearTimeout(stateTimer.current);
  const saveLocation=()=>sessionRefs.current.workspace.save(state).catch(notify);
  // The next unit is a checkpoint. Only coalesce layout and caret adjustments.
  if(changed)saveLocation();
  else stateTimer.current=setTimeout(saveLocation,250);
  return()=>clearTimeout(stateTimer.current);
 },[bid,sessionReady,mode,chapter,active?.id,navOpen,tool,focusEditor,query,contentView,paneWidths,term,toolDrafts]);
 function changeDraftPolicy(value){
  const translation={...config,draft_policy:value};
  const profiles=safeProfiles({translation,understanding:understandingConfig,audit:auditConfig,reference:referenceConfig});
  setConfig(translation);sessionRefs.current.setup.patch({profiles}).catch(notify);
 }
 useEffect(()=>beforeClose(async()=>{captureEditorPosition();if(layoutSnapshot.current)await sessionRefs.current.workspace?.save(layoutSnapshot.current);}),[active?.id,sessionReady]);
 useEffect(()=>beforeClose(async()=>{if(modal==='settings'&&settingsDraft&&JSON.stringify(settingsDraft)!==JSON.stringify({translation:config,understanding:understandingConfig,audit:auditConfig,reference:referenceConfig}))throw Error('模型設定尚未儲存，請返回設定選擇儲存或取消。');}),[modal,settingsDraft,config,understandingConfig,auditConfig,referenceConfig]);
 async function navigate(path){captureEditorPosition();if(layoutSnapshot.current)await sessionRefs.current.workspace?.save(layoutSnapshot.current);await flushSessions();onNavigate(path);}
 useEffect(()=>{refreshUnits().catch(notify);},[bid,chapter]);
 useEffect(()=>{const t=setTimeout(()=>refreshUnits().catch(notify),220);return()=>clearTimeout(t);},[query,offset]);
 useEffect(()=>{const t=setInterval(()=>{api('/jobs').then(setJobs).catch(()=>{});},1200);return()=>clearInterval(t);},[]);
 useEffect(()=>{if(currentJob){refreshUnits().catch(notify);refreshBooks().catch(notify);}},[currentJob?.done,currentJob?.state]);
 useEffect(()=>{if(!active||dirty||!currentJob)return;const seq=++unitRequest.current;api('/units/'+active.id).then(fresh=>{if(seq!==unitRequest.current||latestEditor.current.id!==fresh.id||latestEditor.current.dirty)return;if(fresh.version!==active.version||fresh.selected!==active.selected){setActive(fresh);setDraft(fresh.translation??fresh.source_text);setSelection(null);}}).catch(notify);},[currentJob?.done,currentJob?.state]);
 function cacheDraft(text){
  if(!active)return;
  const data={text,version:active.version,grouped:!!active.parts,bookId:bid,unitId:active.id,sourceHash:active.source_sha256,updatedAt:Date.now()};
  writeLocal('draft:'+active.id,data);
  const seq=++draftSaveSequence.current,id=active.id;
  setDraftSave({id,state:'saving'});
  sessionClient(api,'/units/'+id+'/draft').save(data).then(result=>{
   const local=readLocal('draft:'+id,null);
   if(local?.updatedAt===data.updatedAt&&local.text===data.text){
    if(result.recovery||result.already_saved)localStorage.removeItem('draft:'+id);
    else if(result.data?.text===data.text&&result.data.version!==data.version)writeLocal('draft:'+id,result.data);
   }
   if(result.recovery||result.archived_copy)setDraftReview(n=>n+1);
   if(seq===draftSaveSequence.current)setDraftSave({id,state:result.recovery?'copy':'saved'});
  }).catch(e=>{
   if(seq===draftSaveSequence.current)setDraftSave({id,state:'failed'});
   notify('草稿仍在本機暫存，但書庫保存失敗：'+e.message);
  });
  setDraft(text);setDirty(true);setSelection(null);
 }
 async function switchUnit(u){captureEditorPosition();if(active?.id===u.id&&dirty){unitRequest.current++;return;}const seq=++unitRequest.current;const fresh=await api('/units/'+u.id);if(seq!==unitRequest.current)return;
  const liveDraft=await sessionClient(api,'/units/'+fresh.id+'/draft').load();
  if(seq!==unitRequest.current)return;
  let cached=readLocal('draft:'+fresh.id,null);
  if(liveDraft.data&&liveDraft.data.version===fresh.version&&(!cached||liveDraft.data.updatedAt>=cached.updatedAt))cached=liveDraft.data;
  if(cached?.text===fresh.translation){
   localStorage.removeItem('draft:'+fresh.id);cached=null;
  }
  if(fresh.parts&&!cached?.grouped&&!fresh.selected){let found=false;const texts=fresh.parts.map(p=>{const old=readLocal('draft:'+p.id,null);if(old&&!old.grouped&&old.version===(p.legacy_version??0)){found=true;return old.text;}return p.source_text;});if(found){const text=texts.map((t,i)=>t+(fresh.boundaries[i]?'\n'+fresh.boundaries[i]+'\n':'')).join('');cached={text,version:fresh.version,grouped:true};writeLocal('draft:'+fresh.id,cached);}}
  let restore=!!cached;if(cached&&cached.version!==fresh.version){
   restore=false;setDraftReview(n=>n+1);
   if(liveDraft.data?.text!==cached.text){
    const preserved=await api('/units/'+fresh.id+'/draft',{version:liveDraft.version,data:cached});
    if(preserved.recovery||preserved.archived_copy)setDraftReview(n=>n+1);
   }
   if(seq!==unitRequest.current)return;
   notify('這段已有新版本，請按「比較暫存與選稿」查看保留的文字。');
  }
  chapterPositions.current[fresh.chapter]=fresh.id;setActive(fresh);setDraft(restore?cached.text:fresh.translation??fresh.source_text);setDirty(restore);setSelection(null);
 }
 function rememberReading(pos){if(sessionReady)sessionRefs.current.reading.save({position:pos,prefs:readerPrefs}).catch(notify);readingPosition.current=pos;setReadingChapter(pos.chapter??0);try{writeLocal('reader-position:'+bid,pos);}catch(e){notify('無法保存閱讀位置：'+e.message);}}
 function changeReaderPrefs(p){if(sessionReady)sessionRefs.current.reading.save({position:readingPosition.current,prefs:p}).catch(notify);writeLocal('reader-prefs:'+bid,p);setReaderPrefs(p);}
 async function changeMode(next){if(next===mode)return;if(next==='read'&&active&&editorRef.current)editorReturn.current={id:active.id,start:editorRef.current.selectionStart,end:editorRef.current.selectionEnd,top:editorRef.current.scrollTop};if(next==='read'){const pos=active?{anchor:active.id,chapter:active.chapter,part:partRanges(active,draftView).find(r=>(editorRef.current?.selectionStart||0)>=r.start&&(editorRef.current?.selectionStart||0)<=r.end)?.id,textOffsetUtf16:0,positionVersion:2}:readingPosition.current||{chapter:chapter??0,offset:0};setReaderLocation(pos);setReadingChapter(pos.chapter??0);}else{const pos=readingPosition.current;if(pos?.anchor){const u=await api('/units/'+pos.anchor);await switchUnit(u);if(pos.part){const saved=readLocal('draft:'+u.id,null),text=latestEditor.current.id===u.id?latestEditor.current.text:saved?.text??u.translation??u.source_text,projection=projectText(text,u),row=partRanges(u,projection).find(r=>r.id===pos.part);if(row){const start=Math.min(row.end,row.start+(pos.textOffsetUtf16||0));editorReturn.current={id:u.id,start,end:start,top:0};}}setChapter(u.chapter);setQuery('');setOffset(0);}}setMode(next);}
 useEffect(()=>{if(mode!=='edit'||!active||editorReturn.current?.id!==active.id)return;const pos=editorReturn.current;const frame=requestAnimationFrame(()=>{if(editorRef.current){editorRef.current.setSelectionRange(Math.min(pos.start,editorRef.current.value.length),Math.min(pos.end,editorRef.current.value.length));editorRef.current.scrollTop=pos.top;}});return()=>cancelAnimationFrame(frame);},[mode,active?.id]);
 function alignPart(id,toSource){if(!sourceRef.current||!editorRef.current||syncing.current||composing.current)return;syncing.current=true;const rows=measureParts(editorRef.current,draftView.text,partRanges(active,draftView));if(toSource){const node=[...sourceRef.current.querySelectorAll('[data-source-part]')].find(n=>n.dataset.sourcePart===id);if(node)sourceRef.current.scrollTop+=node.getBoundingClientRect().top-sourceRef.current.getBoundingClientRect().top;}else{const row=rows.find(r=>r.id===id);if(row)editorRef.current.scrollTop=row.top;}requestAnimationFrame(()=>requestAnimationFrame(()=>{syncing.current=false;}));}
 function syncScroll(fromSource){if(!syncText||syncing.current||composing.current||(document.activeElement===editorRef.current&&editorRef.current.selectionStart!==editorRef.current.selectionEnd)||window.getSelection()?.type==='Range')return;if(fromSource){const box=sourceRef.current.getBoundingClientRect(),node=[...sourceRef.current.querySelectorAll('[data-source-part]')].find(n=>n.getBoundingClientRect().bottom>box.top+6);if(node)alignPart(node.dataset.sourcePart,false);}else{const rows=measureParts(editorRef.current,draftView.text,partRanges(active,draftView)),row=rows.find(r=>r.bottom>editorRef.current.scrollTop+6);if(row)alignPart(row.id,true);}}
 function changeChapter(id){captureEditorPosition();navigationRequest.current++;unitRequest.current++;setActive(null);setDirty(false);setSelection(null);setChapter(id);setOffset(0);const remembered=chapterPositions.current[id];if(remembered)run(()=>openReviewUnit(remembered));}

 useEffect(()=>{let alive=true;if(bid)api(`/books/${bid}/understandings`).then(rows=>{if(alive)setUnderstandingRows(rows);}).catch(e=>{if(alive)notify(e);});return()=>{alive=false;};},[bid,modal,currentJob?.state]);
 useEffect(()=>{let alive=true;if(bid)api(`/books/${bid}/review-chapters`).then(rows=>{if(alive)setReviewIndex(rows);}).catch(notify);return()=>{alive=false;};},[bid,currentJob?.state,currentJob?.done,active?.version,workflowStep]);
 const [reviewQuote,setReviewQuote]=useState(null);
 const [treePart,setTreePart]=useState(null);
 const pointed=treePart&&active?.id===treePart.unit?treePart:null;
 useEffect(()=>{
  if(!pointed||proof)return;
  const part=(active.parts||[active]).find(p=>(p.block_id||p.id)===pointed.block);
  if(!part)return;
  const frame=requestAnimationFrame(()=>{
   const node=[...(sourceRef.current?.querySelectorAll('[data-source-part]')||[])].find(n=>n.dataset.sourcePart===part.id);
   if(node){node.classList.add('tree-mark');alignPart(part.id,true);}
   if(editorRef.current&&!dirty&&pointed.alignment==='block'){
    const range=partRanges(active,draftView).find(p=>p.id===part.id);
    if(range){const row=measureParts(editorRef.current,draftView.text,partRanges(active,draftView)).find(p=>p.id===part.id);
     if(row)editorRef.current.scrollTop=row.top;}
   }
  });
  return ()=>{cancelAnimationFrame(frame);sourceRef.current?.querySelector('.tree-mark')?.classList.remove('tree-mark');};
 },[pointed,active?.id]);
 const proof=active&&active.id===reviewQuote?.unit_id?reviewQuote:null;
 useEffect(()=>{
  if(reviewQuote&&!proof)setReviewQuote(null);
  if(proof)sourceRef.current?.querySelector('mark')?.scrollIntoView({block:'center'});
 },[reviewQuote,proof]);
 function returnToProof(){
  const button=reviewQuote?.origin;
  setReviewQuote(null);
  if(button?.isConnected){button.scrollIntoView({block:'center'});button.focus({preventScroll:true});}
 }
 async function openReviewUnit(id,evidence,origin){const intent=++navigationRequest.current;unitRequest.current++;const u=await api('/units/'+id);if(intent!==navigationRequest.current)return;if(u.book!==bid)throw Error('區塊不屬於這本書');await switchUnit(u);if(intent!==navigationRequest.current)return;setChapter(u.chapter);setWorkflowStep('review');
  if(evidence){
   const chars=Array.from(u.plain_source||'');
   const {start_cp:a,end_cp:b,quote}=evidence;
   if(chars.slice(a,b).join('')!==quote)throw Error('這處證據已無法對回原文，請重新核對。');
   setReviewQuote({...evidence,origin,before:chars.slice(0,a).join(''),after:chars.slice(b).join('')});
  }
 }
 async function adoptReviewCandidate(u,candidate){
  if(readLocal('draft:'+u.id,null)||(active?.id===u.id&&dirty))throw Error('此區塊有未儲存的人工草稿，請先開啟區塊保存，再重新核對或比較。');
  await sessionClient(api,'/units/'+u.id+'/draft').commitSelection(u.version,()=>api(`/units/${u.id}/select`,{candidate:candidate.id,version:u.version,locked:true}));
  if(active?.id===u.id){const fresh=await api('/units/'+u.id);setActive(fresh);setDraft(fresh.translation);setDirty(false);}
  await refreshBooks();await refreshUnits();notify('已採用修正候選，舊版本保留。');
 }
 async function save(base=active){
  if(!base||base.id!==active?.id)return false;
  const savedUnit=base,savedText=draft,client=sessionClient(api,'/units/'+base.id+'/draft');
  const comparing=base===saveConflict;
  try{
   await client.commitSelection(savedUnit.version,async state=>{
    if(state.recovery&&!comparing)throw Error('另存副本需要比較');
    return api('/units/'+base.id+'/edit',{text:savedText,version:base.version,
     draft_version:comparing?base.draftVersion:state.version,recovery:state.recovery});
   });
  }catch(error){
   let fresh,status;
   try{[fresh,status]=await Promise.all([api('/units/'+savedUnit.id),api('/units/'+savedUnit.id+'/draft')]);}catch{}
   if(fresh&&status&&latestEditor.current.id===savedUnit.id&&(client.get()?.recovery||fresh.version!==savedUnit.version||client.get()?.version!==status.version)){
    setSaveConflict({...fresh,draftVersion:status.version,other:status.data});setModal('saveConflict');return false;
   }
   throw error;
  }
  const fresh=await api('/units/'+savedUnit.id),current=latestEditor.current;
  const cached=readLocal('draft:'+savedUnit.id,null);
  if(cached?.text===savedText&&cached.version<=savedUnit.version)localStorage.removeItem('draft:'+savedUnit.id);
  if(current.id===savedUnit.id){
   setActive(fresh);
   if(current.text===savedText){setDirty(false);setDraft(fresh.translation);}
   else setDirty(true);
  }
  setDraftReview(n=>n+1);
  setMessage(current.id===savedUnit.id&&current.text!==savedText?'人工稿已保存並鎖定，新輸入保留為草稿。':'人工稿已保存並鎖定。');
  await refreshUnits();await refreshBooks();return true;
 }

 async function importBook(sample){setImportError('');try{if(termDirty&&!confirm('目前詞條尚未儲存，仍要匯入？'))return;let r=await window.epub.importBook(language,sample,grouping);if(!r)return;setImportProgress(r);while(!['completed','failed','cancelled'].includes(r.stage)){await new Promise(resolve=>setTimeout(resolve,250));r=await api('/imports/'+r.id);setImportProgress(r);}if(r.stage!=='completed')throw Error(r.error||'匯入已取消');r={id:r.book};setImportProgress(null);writeLocal('book-view:'+r.id,{mode:'edit',step:'prepare',chapter:0});await refreshBooks();setBid(r.id);setChapter(0);setOffset(0);setQuery('');setModal('');notify('已匯入。原始 EPUB 保持不變。');}catch(e){setImportError(e.message.replace(/^Error invoking remote method.*?Error: /,''));throw e;}}
 function openSettings(role){setSettingsDraft({translation:{...config},understanding:{...understandingConfig},audit:{...auditConfig},reference:{...referenceConfig}});setModal('settings');}

 async function commitSettings(){
  const profiles=settingsDraft;
  await sessionRefs.current.setup.patch({profiles:safeProfiles(profiles)});
  saveProfiles(profiles);
  setConfig(profiles.translation);setUnderstandingConfig(profiles.understanding);setAuditConfig(profiles.audit);setReferenceConfig(profiles.reference);
  setSettingsDraft(null);setModalValue('');notify('模型設定已儲存，尚未啟動翻譯。');
 }
 useEffect(()=>{const h=e=>{if(e.isComposing||composing.current||mode!=='edit'||modal)return;if(e.ctrlKey&&e.key.toLowerCase()==='s'){e.preventDefault();if(active&&dirty&&!busy)run(save);}};document.addEventListener('keydown',h);return()=>document.removeEventListener('keydown',h);},[mode,modal,active,draft,dirty,busy]);
 const languages=useChapterLanguages(api,bid,sessionReady&&mode==='edit');
 const draftLanguage=languageSummary(languages,scope==='book'?null:[scope==='selected'?active?.chapter:chapter]);
 async function start(){
  if(dirty)throw Error('請先保存人工修改');
  const draftOnly=config.task!=='proofread';
  if(draftOnly&&(draftLanguage.blocked||draftLanguage.multiple))throw Error('請確認章節語言。單獨初譯請選同一種語言。');
  const local=draftOnly&&draftLanguage.local;
  if(!local&&config.backend!=='convert'&&!confirm('將把選取範圍的原文與必要上下文送到所選模型服務。確定開始？'))return;
  await api('/jobs',{book:bid,config:{...config,draft_policy:onlyMissing?'reuse':'retranslate'},scope,chapter,unit:active?.id,only_missing:onlyMissing,...(draftOnly?{language_overrides:languages.overrides}:{})});
  setJobs(await api('/jobs'));notify(local?'已開始本機處理':'已建立翻譯／校對工作');
 }
 async function history(){if(!active)return;setRevs(await api(`/units/${active.id}/revisions`));setModal('history');}
 async function chooseRevision(r){
  if(latestEditor.current.dirty)throw Error('請先保存目前人工草稿，再選用候選；人工版本會保留在歷史中。');
  const chosenUnit=active,client=sessionClient(api,`/units/${active.id}/draft`);await client.flush();
  if(latestEditor.current.id!==chosenUnit.id||latestEditor.current.dirty)throw Error('編輯內容已變更，請先保存人工草稿。');
  await client.commitSelection(chosenUnit.version,()=>api(`/units/${chosenUnit.id}/select`,{candidate:r.id,version:chosenUnit.version,locked:true}));const fresh=await api(`/units/${chosenUnit.id}`);
  if(latestEditor.current.id===chosenUnit.id){setActive(fresh);if(!latestEditor.current.dirty){if(readLocal('draft:'+chosenUnit.id,null)?.text===r.text)localStorage.removeItem('draft:'+chosenUnit.id);setDraft(r.text);setDirty(false);}else{const data={text:latestEditor.current.text,version:fresh.version,grouped:!!fresh.parts,bookId:bid,unitId:fresh.id,sourceHash:fresh.source_sha256,updatedAt:Date.now()};writeLocal('draft:'+fresh.id,data);await client.save(data);}}
  setModal('');await refreshUnits();notify('已選用此版本；其他人工版本與新輸入仍保留。');
 }
 async function saveTerm(keepSelected=false){const t={...term,...termFields(term)};const r=await api(`/books/${bid}/terms`,t);const data=await refreshTerms();setTerm(keepSelected?data.find(x=>x.id===r.id):{...emptyTerm});setSavedTerm(data.find(x=>x.id===r.id));notify('詞庫已更新，之後的工作使用新設定；既有稿件未被修改。');}
 function chooseTerm(next){if(next.id&&next.id===term.id)return true;if(termDirty&&!confirm('目前詞條有未儲存修改，仍要換到另一個詞條？'))return false;setSavedTerm(null);setTerm({...next});setOldName(next.target);setNewName(next.target);return true;}
 async function openCatalog(id){const data=await refreshTerms();const found=id?data.find(t=>t.id===id):null;if(id&&!found)throw Error('詞條已不存在，請重新查找');if(found&&!chooseTerm(found))return;if(found&&found.id===term.id&&!termDirty)setTerm(found);setModal('catalog');}
 function locateTerm(t){if(dirty&&!confirm('譯稿草稿已暫存，仍要查找其他位置？'))return;setQuery(t.source);setChapter(null);setOffset(0);setActive(null);setDirty(false);setSelection(null);setModal('');setTool('');setMode('edit');setWorkflowStep('review');}
 async function discover(scope){if(understandingConfig.backend==='convert'||!understandingConfig.model)throw Error('請先選擇辨識模型');if(!confirm('將把所選範圍的原文與必要上下文送到目前模型，辨識人物與專名。確定開始？'))return;await api('/jobs',{book:bid,unit:active?.id,chapter,scope,only_missing:false,config:{...understandingConfig,task:'extract_catalog'}});setJobs(await api('/jobs'));notify('已開始辨識；結果會列在這裡供核對。');}
 async function reviewed(result){await refreshTerms();notify(`已加入 ${result.accepted} 項，略過 ${result.rejected} 項；${result.existing} 項已有對應，保留原設定。`);}
 function captureSelection(e){const node=e.currentTarget;try{const range=textSelection(draftView,node.selectionStart,node.selectionEnd);if(!range){setSelection(null);return;}const {start,end,viewStart,viewEnd}=range;setSelection({unit:active.id,base:draft,start,end,viewStart,viewEnd,text:draft.slice(start,end),visibleText:draftView.text.slice(viewStart,viewEnd)});}catch{setSelection(null);}}
 function openSelection(mode){if(!selection||selection.unit!==active?.id||selection.base!==draft)throw Error('請先在譯文中拖曳選取文字');setReplacement(selection.visibleText);setRewriteNote('');setModal(mode);}
 function applyManualSelection(){if(!selection||selection.unit!==active?.id||selection.base!==draft)throw Error('文字已變更，請重新框選');cacheDraft(replaceVisible(draft,active,selection.viewStart,selection.viewEnd,replacement));setModal('');editorRef.current?.focus();notify('選取文字已替換，請保存人工稿。');}
 const rewriteProfile=canRepair(config)?config:understandingConfig;
 async function regenerateSelection(){
  if(dirty||!active?.selected)throw Error('請先保存或選用本段譯文，再請模型重寫');if(!selection||selection.base!==draft||selection.unit!==active.id)throw Error('文字已變更，請重新框選');
  if(!canRepair(rewriteProfile))throw Error('請選擇支援 JSON 的修正模型');
  if(!confirm(`將把選取文字、所在區塊原文與必要上下文送到 ${rewriteProfile.backend} / ${rewriteProfile.model}。結果先存為候選，確定開始？`))return;
  await api('/jobs',{book:bid,config:{...rewriteProfile,task:'rewrite_selection'},scope:'selected',unit:active.id,only_missing:false,selection:{base_revision_id:active.selected,unit_version:active.version,start:Array.from(draft.slice(0,selection.start)).length,end:Array.from(draft.slice(0,selection.end)).length,text:selection.text,instruction:rewriteNote}});
  setJobs(await api('/jobs'));setModal('');notify('已建立選段重寫；完成後從版本紀錄比較並採用。');
 }
 async function preview(){const r=await api(`/books/${bid}/changes/preview`,{old:oldName,new:newName,chapter:changeScope==='chapter'?chapter:null});setPlan(r);setChosen(r.items.filter(x=>x.checked).map(x=>x.unit));}
 async function apply(){
  if(dirty)throw Error('請先保存目前的人工稿，再重新預覽');
  const r=await api(`/changes/${plan.id}/apply`,{ids:chosen});
  const conflicts=r.filter(x=>x.status==='conflict'),count=r.length-conflicts.length;
  if(count)setLastChange(plan.id);
  setChosen([]);
  if(conflicts.length)setPlan({conflicts,count});
  else{setPlan(null);setModal('');}
  setActive(null);await refreshUnits();await refreshOverview();
  if(!conflicts.length)notify(`已修改 ${count} 段。名詞對應表請另外保存。`);
 }
 async function undo(){if(dirty)throw Error('請先保存目前的人工稿，再撤回批次修改');const r=await api(`/changes/${lastChange}/undo`,{});setLastChange('');setActive(null);await refreshUnits();await refreshOverview();notify(`已撤回 ${r.filter(x=>x.status==='reverted').length} 段；保留衝突 ${r.filter(x=>x.status==='conflict').length} 段。`);}
 useEffect(()=>{if(modal!=='export')return;let live=true;setExportError('');(async()=>{const rows=[];for(const key of Object.keys(localStorage).filter(k=>k.startsWith('draft:'))){const d=readLocal(key,null);if(!d||d.bookId&&d.bookId!==bid)continue;try{const u=await api('/units/'+key.slice(6));if(u.book===bid)rows.push({id:u.id,chapter:u.chapter,ordinal:u.ordinal,draft:d});}catch{}}if(live){setExportDrafts(rows);setExportChosen(rows.filter(r=>r.id===active?.id).map(r=>r.id));}})();return()=>{live=false;};},[modal,bid]);
 async function commitExportDrafts(){setExportError('');for(const row of exportDrafts.filter(r=>exportChosen.includes(r.id))){try{if(row.id===active?.id&&dirty){if(!await save())return;}else{await api('/units/'+row.id+'/edit',{text:row.draft.text,version:row.draft.version});localStorage.removeItem('draft:'+row.id);}setExportDrafts(rows=>rows.filter(r=>r.id!==row.id));}catch(e){setExportError('部分草稿尚未保存：'+e.message+'。已保存項目仍保留。');return;}}await refreshBooks();await refreshUnits();await exportBook(true);}
 async function exportBook(useSaved=false){setExportError('');try{if(dirty&&!useSaved&&!await save())return;const r=await window.epub.exportBook(bid,{bilingual:exportMode==='bilingual',draft:exportDraft});if(r){notify(`已匯出：${r.path}${r.missing?`（${r.missing} 段保留原文）`:''}`);setModal('');}}catch(e){setExportError(e.message);}}

 useEffect(()=>{if(!bid)return;let alive=true;const load=()=>api(`/books/${bid}/pipeline`).then(r=>{if(alive)setPipelineRuns(r);}).catch(notify);load();const timer=setInterval(load,2000);return()=>{alive=false;clearInterval(timer);};},[bid]);
 const [dispatchLog,setDispatchLog]=useState({pending:[],history:[]});
 const jobChanges=jobs.filter(j=>j.book===bid&&!['running','queued'].includes(j.state)).map(j=>j.id+j.state).join('|');
 const activePipeline=pipelineRuns.find(r=>['running','pausing','paused'].includes(r.state));
 const unresolved=dispatchLog.pending.length;
 const blockedRun=!!activePipeline&&dispatchLog.pending.some(item=>item.pipeline===activePipeline.id);
 async function showDispatches(){
  try{setDispatchLog(await api('/books/'+bid+'/dispatches'));setModal('dispatches');}
  catch(e){notify(e);}
 }
 async function refreshDispatches(){
  const [data,plans,recent]=await Promise.all([api('/books/'+bid+'/dispatches'),api('/books/'+bid+'/pipeline'),api('/jobs')]);
  setDispatchLog(data);setPipelineRuns(plans);setJobs(recent);await refreshOverview();
 }
 useEffect(()=>{
  if(!bid)return;
  let live=true;
  api('/books/'+bid+'/dispatches').then(data=>{if(live)setDispatchLog(data);}).catch(notify);
  return ()=>{live=false;};
 },[bid,jobChanges,activePipeline?.state]);
 const pipelineVersion=JSON.stringify(pipelineRuns.map(r=>[r.state,r.chapters.map(c=>[c.stage,c.state,c.result?.applied])]));
 useEffect(()=>{if(!bid)return;refreshUnits().catch(notify);refreshBooks().catch(notify);api(`/books/${bid}/review-chapters`).then(setReviewIndex).catch(notify);if(active&&!dirty)api('/units/'+active.id).then(u=>{if(latestEditor.current.id===u.id&&!latestEditor.current.dirty){setActive(u);setDraft(u.translation??u.source_text);}}).catch(notify);},[pipelineVersion]);
 useEffect(()=>{if(sessionReady&&!active&&units[0]?.chapter===chapter)run(()=>switchUnit(units[0]));},[units,chapter,active?.id,sessionReady]);
 const volumeState=useVolumes(book,api,JSON.stringify([overview?.status_revision,pipelineRuns.map(r=>[r.id,r.state,r.chapters.filter(c=>c.stage==='done').length])]));
 const treeChapters=overview?.chapters||chapters.map(c=>({...c,...(reviewIndex.find(x=>x.id===c.id)||{})}));
 async function refreshOverview(){if(!bid)return;setOverview(await api(`/books/${bid}/overview`));await refreshBooks();await refreshUnits();if(active&&!latestEditor.current.dirty){const u=await api('/units/'+active.id);if(latestEditor.current.id===u.id&&!latestEditor.current.dirty){setActive(u);setDraft(u.translation??u.source_text);}}}
 useEffect(()=>{if(!bid)return;let live=true;const poll=()=>api(`/books/${bid}/overview`).then(r=>{if(live)setOverview(r);}).catch(notify);poll();const timer=setInterval(poll,2000);return()=>{live=false;clearInterval(timer);};},[bid]);
 async function personalIssues({unit,chapter}){
  const focus=await api(`/books/${bid}/issues?chapter=${chapter}&state=pending&focus=${encodeURIComponent(unit)}`);
  if(!focus.focus)throw Error('此段沒有待判的修改建議。可直接比對原文與現稿，或在工作紀錄查看已通過的判定。');
  setToolDrafts(old=>({...old,issues:{...old.issues,scope:'chapter',filter:'pending',focus:focus.focus}}));
  setTool('issues');
 }
 async function refreshPersonal(){
  await refreshOverview();
  const results=await api('/books/'+bid+'/pipeline');
  setPipelineRuns(results);return results[0]?.personal;
 }
 async function verifyCurrent(){if(dirty)throw Error('請先保存人工稿，再確認目前版本');await api(`/units/${active.id}/verify`,{basis:active.verification_basis});notify('已記錄此版本的人工確認，後續改稿會需要重新確認。');return refreshPersonal();}

 const focusReturn=useRef({tool:null,modal:null,previousTool:'',previousModal:''});
 useEffect(()=>{const state=focusReturn.current;for(const [key,value,previous] of [['tool',tool,'previousTool'],['modal',modal,'previousModal']]){if(value&&!state[previous]){const focused=document.activeElement;state[key]=focused===document.body||focused?.closest('.workspace-menu')?document.querySelector('.workspace-menu summary'):focused;}else if(!value&&state[previous]){const target=state[key];if(target?.isConnected&&target.getClientRects().length)target.focus();else document.querySelector('.workspace-menu summary')?.focus();}state[previous]=value;}},[tool,modal]);
 useEffect(()=>{const handle=e=>{if(e.key!=='Escape'||e.isComposing||composing.current)return;const menu=document.querySelector('.workspace-menu[open]');if(readerTerm){setReaderTerm(null);}else if(modal){if(!busy)setModal('');}else if(menu){menu.open=false;menu.querySelector('summary')?.focus();}else if(focusEditor){setFocusEditor(false);}else if(tool){setTool('');}else return;e.preventDefault();e.stopPropagation();};document.addEventListener('keydown',handle);return()=>document.removeEventListener('keydown',handle);},[modal,busy,focusEditor,tool,readerTerm,settingsDraft,config,understandingConfig,auditConfig,referenceConfig]);
 const matching=terms.filter(t=>(t.source+' '+t.target+' '+t.aliases.join(' ')+' '+(t.name_forms||[]).map(f=>f.source+' '+f.target).join(' ')+' '+t.note).includes(termQuery));
 const relatedTerms=active?terms.filter(t=>t.kind!=='記憶'&&[t.source,t.target,...t.aliases,...(t.name_forms||[]).flatMap(f=>[f.source,f.target])].some(x=>x&&(active.source_text+' '+draft).includes(x))):[];
 return <div className={'app unified-workspace mode-'+mode+(focusEditor?' focus-editor':'')+(!navOpen?' nav-closed':'')+(tool?' has-tool':'')} style={{'--nav-width':paneWidths.left+'px','--tool-width':paneWidths.right+'px'}}>
  {mode==='read'?<header className="workspace-header reader-header"><button aria-label="返回書籍總覽" onClick={()=>run(()=>navigate(`/projects/${bid}`))}>↶</button><strong>{book?.title||'閱讀'}</strong><button onClick={()=>run(()=>changeMode('edit'))}>返回翻譯工作</button></header>:<header className="workspace-header"><button aria-label="返回書籍首頁" onClick={()=>run(()=>navigate(`/projects/${bid}`))}>↶</button><strong>{book?.title||'工作區'}</strong><div className="workspace-actions"><button onClick={()=>setNavOpen(v=>!v)}>{navOpen?'收起章節':'展開章節'}</button><button onClick={()=>run(()=>changeMode('read'))}>沉浸閱讀</button><details className="workspace-menu"><summary>更多工具</summary><div onClick={e=>{if(e.target.closest('button'))e.currentTarget.closest('details').open=false;}}><button onClick={()=>chooseWorkMode('translate')}>只翻譯</button><button onClick={()=>chooseWorkMode('check')}>校對現有譯稿</button><button onClick={()=>run(()=>openCatalog())}>名詞對應表</button><button onClick={()=>setModal('understanding')}>人物關係與大綱</button><button onClick={()=>setModal('discovery')}>模型辨識人物與術語</button><button onClick={()=>{setPlan(null);setModal('rename');}}>批次修改譯名</button>{lastChange&&<button onClick={()=>run(undo)}>撤回上次批次修改</button>}<button onClick={showDispatches}>派送紀錄</button><button onClick={()=>openSettings('translation')}>模型與連線</button><button onClick={()=>run(()=>navigate(`/projects/${bid}/export`))}>匯出閱讀成品</button></div></details><button onClick={()=>setFocusEditor(v=>!v)}>{focusEditor?'退出專注':'專注'}</button></div></header>}
  <div className="shell"><aside className="library workspace-navigation"><label className="pane-size">章節欄寬度<input aria-label="章節欄寬度" type="range" min="240" max="360" step="10" value={paneWidths.left} onChange={e=>setPaneWidths(p=>({...p,left:Number(e.target.value)}))}/></label>{book&&<ChapterTree onCoverage={setTcUnit} key={book.id} onPart={setTreePart} volumeState={volumeState} ready={sessionReady} book={book} chapters={treeChapters} current={chapter} active={active?.id} activeChapter={active?.chapter} onChapter={changeChapter} onUnit={id=>run(async()=>{await openReviewUnit(id);if(window.matchMedia("(max-width: 850px)").matches)setNavOpen(false);})} onIssues={(id,filter='pending')=>{changeChapter(id);setToolDrafts(old=>({...old,issues:{...old.issues,scope:'chapter',filter}}));setTool('issues');}} api={api} refresh={(overview?.status_revision||pipelineVersion)+':'+active?.version}/>}</aside>
  <main className={mode==='edit'?'workflow-review':undefined}>{book&&mode==='read'?<Reader key={bid} book={book} terms={terms} api={api} onTerm={id=>setReaderTerm(terms.find(t=>t.id===id))} location={readerLocation} onPosition={rememberReading} prefs={readerPrefs} onPrefs={changeReaderPrefs} notify={notify} refresh={`${currentJob?.id}:${currentJob?.done}:${currentJob?.state}`}/>:!book&&projectId?<p role="status">{loadedBooks?"找不到這本書，請返回書庫。":"正在開啟工作專案…"}</p>:!book?<div className="welcome"><div className="eyebrow">一本書，從初譯到定稿。</div><h1>保留故事，<br/>也保留你的每一次修改。</h1><p>日文翻譯、簡中轉繁中、人物與術語管理。<br/>在同一個工作台完成翻譯與校對。</p><div className="welcome-cards"><button onClick={()=>{setLanguage('ja');setModal('import');}}><b>日文 → 繁中</b><span>Codex 或相容模型翻譯</span></button><button onClick={()=>{setLanguage('zh-Hans');setModal('import');}}><b>簡中 → 繁中</b><span>離線轉換，選配模型校對</span></button></div><button className="primary" onClick={()=>setModal('import')}>開始第一本書 →</button></div>:<>
   <DraftRecovery key={'drafts:'+bid} api={api} book={bid} revision={draftReview} notify={notify} onResolved={async(id,text)=>{
    const fresh=await api('/units/'+id);
    const current=latestEditor.current;
    if(current.id===id&&(!current.dirty||current.text===text)){
     setActive(fresh);setDraft(fresh.translation??fresh.source_text);setDirty(false);setSelection(null);
    }
    await refreshBooks();await refreshUnits();
   }}/>
   {modal==='dispatches'&&<DispatchPanel api={api} book={bid} profiles={[config,understandingConfig,auditConfig]} data={dispatchLog} refresh={refreshDispatches} onClose={()=>setModal('')}/>}
   {tcUnit&&<TranslationCoverage key={tcUnit} unit={tcUnit} api={api} onClose={()=>setTcUnit('')} onChanged={refreshOverview}
    onEdit={id=>{setTcUnit('');run(()=>openReviewUnit(id));}} onTerms={()=>{setTcUnit('');run(()=>openCatalog());}}
    onDraft={(row,f)=>run(async()=>{
      if(dirty||active?.id!==row.unit_id)throw Error('請先開啟此區塊並保存編輯內容');
      const fresh=await api('/units/'+row.unit_id);
      if(latestEditor.current.id!==row.unit_id||latestEditor.current.dirty||active.version!==row.version||fresh.version!==row.version||fresh.locked||fresh.translation!==row.target)throw Error('稿件已改變，請重新檢查');
      const chars=Array.from(row.target),[a,b]=f.target_cp;
      chars.splice(a,b-a,f.suggestion);cacheDraft(chars.join(''));setTcUnit('');
    })}/>}
   <WorkRequestBar unitId={active?.id} onOpenUnit={id=>run(()=>openReviewUnit(id))} go={path=>run(()=>navigate(path))} statusRevision={(overview?.status_revision||'')+':'+volumeState.plan?.revision} languages={languages} draftSummary={draftLanguage} onDispatch={showDispatches} blocked={blockedRun} volumes={volumeState.plan?.volumes||[]} key={bid} book={book} chapter={chapter} chapters={treeChapters} profiles={{translation:config,understanding:understandingConfig,audit:auditConfig}} onDraftPolicy={changeDraftPolicy} api={api} runs={pipelineRuns} jobs={jobs} ready={sessionReady} onSettings={openSettings} onDetails={()=>setTool('pipeline')} workMode={workMode} onWorkMode={chooseWorkMode} customContent={workMode==='translate'?<TranslationPanel languages={config.task!=='proofread'?draftLanguage:null} api={api} book={book} chapter={chapter} config={config} context={workflowContext} scope={scope} onScope={setScope} onlyMissing={onlyMissing} onOnlyMissing={setOnlyMissing} busy={busy} ongoing={ongoing} active={active} chapterTitle={chapters.find(c=>c.id===chapter)?.title} onStart={()=>run(start)} onSettings={()=>openSettings('translation')} onReview={()=>chooseWorkMode('auto')} onCheck={()=>chooseWorkMode('check')} job={jobs.find(j=>j.book===bid&&['translate','proofread'].includes(j.task))} chapters={chapters} progress={scope==='book'?{done:book.done||0,total:book.total}:scope==='selected'?{done:active?.selected?1:0,total:active?1:0}:{done:reviewIndex.find(c=>c.id===chapter)?.translated||0,total:reviewIndex.find(c=>c.id===chapter)?.units||0}}/>:workMode==='check'?<ChapterReview key={bid} book={book} chapter={chapter} config={understandingConfig} translation={config} api={api} job={currentJob} ongoing={ongoing} onStarted={async()=>setJobs(await api('/jobs'))} onSettings={openSettings} onOutlines={()=>setModal('understanding')} onTerms={()=>setModal('discovery')} onOpenUnit={openReviewUnit} onAdopt={adoptReviewCandidate} onFinish={()=>chooseWorkMode('auto')}/>:null} onStarted={async()=>{setPipelineRuns(await api(`/books/${bid}/pipeline`));setJobs(await api('/jobs'));}}/>
   <div className="workspace-location">{active&&<button onClick={()=>setTcUnit(active.id)}>檢查本段</button>}{!!dispatchLog.effort_alerts?.length&&<button className="dispatch-warning" onClick={showDispatches}>推理差異待確認 · {dispatchLog.effort_alerts.length} 筆</button>}{unresolved>0&&!blockedRun&&<button className="dispatch-warning" onClick={showDispatches}>派送待確認 · {unresolved} 筆</button>}<span>{chapters.find(c=>c.id===chapter)?.title}</span><button onClick={()=>run(()=>openCatalog())}>人物與詞語</button><button onClick={()=>{setToolDrafts(old=>({...old,issues:{...old.issues,scope:'book',filter:'pending'}}));setTool('issues');}}>全書待確認 {overview?.pending??'…'} 項</button>{overview?.machine_warnings>0&&<button onClick={()=>{setToolDrafts(old=>({...old,issues:{...old.issues,scope:'book',filter:'warnings'}}));setTool('issues');}}>機器保留疑點 {overview.machine_warnings} 項</button>}<button disabled={!sessionReady} onClick={()=>setTool('pipeline')}>進度</button></div>
   {<aside hidden={!tool||tool==='issues'} className="workspace-tool" aria-label="工作工具"><div className="tool-heading"><b>{({pipeline:'翻譯進度與紀錄',translate:'自訂翻譯',check:'全章核對',issues:'人工驗證清單',catalog:'名詞對應表',understanding:'人物關係與大綱',discovery:'模型辨識候選'})[tool]}</b><button aria-label="收起工作工具" onClick={()=>setTool('')}>×</button></div>
   <label className="pane-size">工具欄寬度<input aria-label="工具欄寬度" type="range" min="320" max="480" step="10" value={paneWidths.right} onChange={e=>setPaneWidths(p=>({...p,right:Number(e.target.value)}))}/></label>
   {tool==='issues'&&<IssuePanel repairConfig={understandingConfig} onClose={()=>setTool('')} uiState={toolDrafts.issues||{}} onState={value=>setToolDrafts(old=>({...old,issues:value}))} book={book} chapter={chapter} api={api} onOpenUnit={id=>{setTool('');return openReviewUnit(id);}} onChanged={refreshOverview} onCatalog={()=>run(()=>openCatalog())}/>}
   {tool==='pipeline'&&<BookPipeline onDispatch={showDispatches} blocked={blockedRun} managed expanded key={'pipeline:'+bid} book={book} chapter={chapter} translation={config} understanding={understandingConfig} audit={auditConfig} api={api} onSettings={openSettings} onOpenUnit={id=>{setTool('');return openReviewUnit(id);}}/>}
   {visitedTools.includes('understanding')&&<div hidden={tool!=='understanding'}><Understanding uiState={toolDrafts.understanding||{}} onState={value=>setToolDrafts(old=>({...old,understanding:value}))} docked visible={tool==='understanding'} book={book} chapter={chapter} config={understandingConfig} api={api} job={currentJob?.task==='understand_chapters'?currentJob:null} ongoing={ongoing} onStarted={async()=>setJobs(await api('/jobs'))} onClose={()=>setTool('')} onSettings={()=>openSettings('understanding')} onTerms={()=>setModal('discovery')}/></div>}
   {visitedTools.includes('discovery')&&<div hidden={tool!=='discovery'}><CatalogDiscovery uiState={toolDrafts.discovery||{}} onState={value=>setToolDrafts(old=>({...old,discovery:value}))} docked visible={tool==='discovery'} book={book} config={understandingConfig} active={active} chapter={chapter} job={currentJob?.task==='extract_catalog'?currentJob:null} ongoing={ongoing} busy={busy} api={api} onStart={scope=>run(()=>discover(scope))} onReviewed={reviewed} onClose={()=>setTool('')} onSettings={()=>openSettings('understanding')}/></div>}
   </aside>}
   {<>
   <div className="searchbar"><span>⌕</span><input ref={searchRef} aria-label="搜尋全文" value={query} onChange={e=>{setQuery(e.target.value);setOffset(0);}} placeholder="搜尋本章原文或譯文…"/><kbd>Ctrl K</kbd><span>{total} 區塊</span></div>
   {query&&<div className="workspace-search-results">{units.map(u=><button key={u.id} onClick={()=>run(()=>switchUnit(u))}>{projectText(u.source_text,u).text.slice(0,80)}</button>)}</div>}
   <div className="edit-work">
   <WorkspaceContext active={active} api={api} view={contentView} onSelect={u=>run(()=>switchUnit(u))}><section className="editor"><PersonalReview key={active?.id||'none'} queue={pipelineRuns[0]?.book===bid?pipelineRuns[0]?.personal:null} active={active} dirty={dirty} busy={busy} run={run} api={api} onRefresh={refreshPersonal} job={pipelineRuns[0]} onOpen={openReviewUnit} onIssues={personalIssues} onConfirm={verifyCurrent}/>{active?<><div className="editor-top"><select aria-label="正文顯示方式" value={contentView} onChange={e=>setContentView(e.target.value)}><option value="parallel">原譯對照</option><option value="translation">只看譯文</option><option value="source">只看原文</option></select><b>區塊 {active.ordinal+1}</b><span className="badge">{active.locked?'人工選稿':active.selected?'已選稿':pointed?.partial_text?'本段已保存':'尚未選稿'}</span>{!pipelineRuns[0]?.personal?.pending.some(p=>p.unit===active.id)&&<button disabled={dirty||!active.selected} onClick={()=>run(verifyCurrent)}>確認目前譯稿並定案</button>}<ContextPreview language={workMode==='check'?null:languageSummary(languages,[active.chapter]).rows[0]?.choice} key={active.id} unit={active} dirty={dirty} api={api} editor={editorRef} draftView={draftView} runs={pipelineRuns} profiles={{translation:{...config,...(workMode==='translate'?{draft_policy:onlyMissing?'reuse':'retranslate'}:{})},understanding:understandingConfig,audit:auditConfig}}/><button onClick={()=>run(history)}>版本紀錄</button></div><label className="checkbox"><input type="checkbox" checked={syncText} onChange={e=>setSyncText(e.target.checked)}/>同步原譯段落</label><button onClick={()=>{const row=partRanges(active,draftView).find(r=>editorRef.current.selectionStart>=r.start&&editorRef.current.selectionStart<=r.end);if(row)alignPart(row.id,true);}}>定位到游標段落</button><div className={"review-text-panels view-"+(proof&&contentView==='translation'?'parallel':contentView)}><section className="review-source-panel"><label className="field-label">{({ja:'日文原文','zh-Hans':'簡中原文','zh-Hant':'繁中原文',mixed:'混合語言原文'})[book.language]||'原文'} <span>唯讀</span></label>{proof&&<div className="scene-return"><button onClick={returnToProof}>↶ 回到證據</button><small>原文第 {proof.start_cp+1}～{proof.end_cp} 字 · 純文字定位</small></div>}<div className="source" ref={sourceRef} onScroll={()=>{if(!proof)syncScroll(true);}} data-testid="source">{proof?<>{proof.before}<mark className="scene-highlight">{proof.quote}</mark>{proof.after}</>:active.rendered_source?<SourceText tree={active.rendered_source}/>:projectText(active.source_text,active).text}</div>{active.tw&&<details key={active.selected} className="context-info"><summary>Breeze2 · 已驗證格式，查看轉換前後</summary><b>轉換前</b><div className="source">{projectText(active.tw.before,active).text}</div><b>轉換後</b><div className="source">{projectText(active.tw.after,active).text}</div></details>}{active.parts&&<small className="context-info">這個工作區塊含 {active.parts.length} 個原文段落。可從「分層選取」指定單段。</small>}
   {pointed&&<aside className="part-locator">章內第 {pointed.order} 段 · {pointed.snippet}
   {pointed.partial_text&&!active.selected&&<p><b>局部初稿</b>　{projectText(pointed.partial_text,active).text}<small>其他段落補齊後合併成完整選稿。</small></p>}</aside>}</section><section className="review-translation-panel"><label className="field-label">{active.selected?'臺灣繁體中文':dirty?'人工草稿':pointed?.partial_text?'原文底稿 · 待同區塊補齊':'原文底稿 · 尚未翻譯'} <span role="status">{dirty?(draftSave.id===active.id&&draftSave.state==='copy'?'版本已變更，已另存副本':draftSave.id===active.id&&draftSave.state==='saving'?'草稿保存中…':draftSave.id===active.id&&draftSave.state==='failed'?'書庫保存失敗；本機草稿仍保留':'草稿已暫存，尚未選稿'):'可編輯'}</span></label>{dirty&&draftSave.id===active.id&&draftSave.state==='failed'&&<button onClick={()=>{setMessage('');cacheDraft(draft);}}>重試保存草稿</button>}<textarea ref={editorRef} aria-label="譯文編輯" className="translation" onScroll={()=>{syncScroll(false);captureEditorPosition();}} onCompositionStart={()=>{composing.current=true;}} onCompositionEnd={()=>{composing.current=false;}} value={draftView.text} onSelect={e=>{captureSelection(e);captureEditorPosition();}} onChange={e=>{try{cacheDraft(updateVisible(draft,active,e.target.value));}catch(error){notify('草稿無法暫存：'+error.message);}}} spellCheck={false}/>
</section></div>
   {selection&&selection.unit===active.id&&selection.base===draft&&<div className="selection-actions"><span>已框選 {Array.from(selection.visibleText).length} 字</span><button disabled={busy} onClick={()=>run(()=>openSelection('manualSelection'))}>手動修改選取文字</button><button disabled={busy||ongoing} onClick={()=>run(()=>openSelection('rewriteSelection'))}>請模型重新生成</button></div>}
   {!!relatedTerms.length&&<div className="related-terms"><span>相關名詞</span>{relatedTerms.slice(0,6).map(t=><button key={t.id} aria-label={'編輯對應：'+t.source} onClick={()=>run(()=>openCatalog(t.id))}>{t.source} → {t.target}</button>)}</div>}<div className="editor-foot"><small>段落與格式由程式保留，可直接編輯文字。</small><button className="primary" disabled={!dirty||busy} onClick={()=>run(save)}>保存人工稿</button></div></>:<div className="empty-editor"><span>☷</span><h2>選擇一個區塊</h2><p>對照原文、編輯譯文，或比較不同候選版本。</p></div>}</section></WorkspaceContext></div>
   </>}
   <section className="jobbar" data-state={currentJob?.state}><div><span className={'dot '+(ongoing?'running':'done')}/><b>{ongoing?'工作進行中':currentJob?'最近工作':'準備就緒'}</b><span>{currentJob?`${currentJob.done} / ${currentJob.total} ${currentJob.manual_windows?'窗口':currentJob.task==='understand_chapters'?'份理解':'區塊'} · ${statusLabel(currentJob.state)}`:'選擇模型與處理範圍後開始'}</span></div>{ongoing&&!currentJob.pipeline_id&&<div><button onClick={()=>run(()=>api(`/jobs/${currentJob.id}/action`,{action:currentJob.state==='paused'?'resume':'pause',config:currentJob.manual_windows?understandingConfig:undefined}))}>{currentJob.state==='paused'?'繼續':currentJob.manual_windows?'本窗口完成後暫停':'暫停'}</button><button onClick={()=>run(()=>api(`/jobs/${currentJob.id}/action`,{action:'cancel'}))}>取消</button></div>}<button onClick={()=>{run(async()=>{setEvents(await api('/events'));setModal('jobs');});}}>執行紀錄</button>{currentJob?.error&&<small>{ongoing?'模型正在處理，完成後會保存結果。':currentJob.error}</small>}</section>
  </>}</main></div>
   {modal==='catalog'&&book&&<CatalogEditor onCancel={()=>{setTerm({...terms.find(t=>t.id===term.id)||emptyTerm});setSavedTerm(null);}} onReturnReading={catalogReadingReturn?()=>run(async()=>{setModal('');await changeMode("read");setReaderLocation(catalogReadingReturn);setCatalogReadingReturn(null);}):undefined} uiState={toolDrafts.catalog||{}} onState={value=>setToolDrafts(old=>({...old,catalog:value}))} savedTerm={savedTerm} onDismissSaved={()=>setSavedTerm(null)} onImpact={t=>run(async()=>{const p=await api(`/books/${bid}/terms/${t.id}/impact-preview`,{version:t.version});setImpactPlan(p);setModal('');})} onLocate={locateTerm} book={book} terms={terms} term={term} onChange={setTerm} onChoose={chooseTerm} onSave={()=>run(()=>saveTerm(true))} onReset={()=>chooseTerm({...emptyTerm})} onClose={()=>{if(!busy)setModal('');}} busy={busy} dirty={termDirty}/>}
  {readerTerm&&<div className="overlay"><section className="modal" role="dialog" aria-label="閱讀詞語說明"><button className="close" aria-label="返回閱讀" onClick={()=>setReaderTerm(null)}>×</button><h2>{readerTerm.source} → {readerTerm.target}</h2><p>{readerTerm.note}</p>{(readerTerm.name_forms||[]).map((f,i)=><p key={i}>{f.source} → {f.target}</p>)}<button onClick={()=>run(async()=>{const id=readerTerm.id;setCatalogReadingReturn(readingPosition.current||readerLocation);setReaderTerm(null);await openCatalog(id);})}>修改此詞條</button></section></div>}
  {impactPlan&&book&&<TermImpactPreview initial={impactPlan} book={book} config={config} api={api} job={currentJob} ongoing={ongoing} onStarted={async()=>setJobs(await api('/jobs'))} onAdopt={adoptReviewCandidate} onClose={()=>{setImpactPlan(null);setModal('catalog');}}/>}
  {modal==='understanding'&&book&&<Understanding book={book} chapter={chapter} config={understandingConfig} api={api} job={currentJob?.task==='understand_chapters'?currentJob:null} ongoing={ongoing} onStarted={async()=>setJobs(await api('/jobs'))} onClose={()=>setModal('')} onSettings={()=>openSettings('understanding')} onTerms={()=>setModal('discovery')}/>}
  {modal==='discovery'&&book&&<CatalogDiscovery book={book} config={understandingConfig} active={active} chapter={chapter} job={currentJob?.task==='extract_catalog'?currentJob:null} ongoing={ongoing} busy={busy} api={api} onStart={scope=>run(()=>discover(scope))} onReviewed={reviewed} onClose={()=>setModal('')} onSettings={()=>openSettings('understanding')}/>}
  {message&&<div className="toast" role="status"><span>{message}</span><button onClick={()=>setMessage('')}>×</button></div>}
  {modal&&!['catalog','discovery','understanding','dispatches'].includes(modal)&&<div className="overlay"><section className={'modal '+(['rename','jobs','settings','saveConflict'].includes(modal)?'wide':'')}><button className="close" aria-label="關閉目前對話框" onClick={()=>setModal('')}>×</button>
   {modal==='saveConflict'&&saveConflict&&<><h2>譯稿已更新，你的草稿仍保留</h2><p>請比較目前已保存的版本。確認後可將你的草稿另存為新的人工選稿；先前版本仍留在版本紀錄。</p><div className="review-text-panels"><section><h3>目前已保存版本</h3><pre className="source">{projectText(saveConflict.translation??saveConflict.source_text,saveConflict).text}</pre></section><section><h3>你的草稿</h3><pre className="source">{draftView.text}</pre></section></div>{saveConflict.other&&saveConflict.other.text!==draft&&<details open><summary>另一份草稿會保留</summary><pre className="source">{projectText(saveConflict.other.text,saveConflict).text}</pre></details>}<div className="flex"><button className="primary" disabled={busy||saveConflict.id!==active?.id} onClick={()=>run(async()=>{if(await save(saveConflict)){setSaveConflict(null);setModal('');}})}>以我的草稿建立新人工稿</button><button disabled={busy} onClick={()=>setModal('')}>保留草稿，返回編輯</button></div></>}
   {modal==='manualSelection'&&selection&&<><div className="eyebrow">只修改框選範圍</div><h2>手動修改選取文字</h2><div className="source selection-original">{selection.visibleText}</div><label className="field-label">替換內容</label><textarea className="selection-replacement" aria-label="選取文字的替換內容" value={replacement} onChange={e=>setReplacement(e.target.value)}/><p>範圍外文字保持原樣。套用後仍是編輯草稿，需保存人工稿。</p><button className="primary" disabled={busy} onClick={()=>run(applyManualSelection)}>套用到編輯草稿</button></>}
   {modal==='rewriteSelection'&&selection&&<><div className="eyebrow">結果先存候選，可比較後採用</div><h2>請模型重新生成選取文字</h2><div className="source selection-original">{selection.visibleText}</div><label className="field-label">重寫要求（選填）</label><textarea className="selection-replacement" aria-label="選段重寫要求" value={rewriteNote} maxLength={1000} onChange={e=>setRewriteNote(e.target.value)} placeholder="例如：語氣更自然，保留人物稱呼與原意。"/><p>使用{rewriteProfile===config?'小段模型':'長篇理解模型'} {rewriteProfile.backend} · {rewriteProfile.model||'尚未選模型'}。原文整段與必要上下文也會提供給模型，範圍外文字由程式保留。</p>{(dirty||!active?.selected)&&<p className="callout">請先保存或選用本段譯文，再框選重寫。</p>}{!canRepair(rewriteProfile)&&<button onClick={()=>openSettings('understanding')}>開啟模型與連線</button>}<button className="primary" disabled={busy||ongoing||dirty||!active?.selected||!canRepair(rewriteProfile)} onClick={()=>run(regenerateSelection)}>產生替換候選</button></>}
   {modal==='import'&&<>{importProgress&&<div role="status"><b>{({queued:'排隊中',inspecting:'檢查原檔',parsing:'解析章節',committing:'正在完成匯入',failed:'匯入失敗',cancelled:'已取消'})[importProgress.stage]}</b><p>{importProgress.filename} · {importProgress.done}/{importProgress.total||'?'} 章 · {importProgress.raw_units} 個原文區塊</p><button disabled={['committing','failed','cancelled','completed'].includes(importProgress.stage)} onClick={()=>api('/imports/'+importProgress.id+'/cancel',{}).catch(notify)}>取消匯入</button></div>}{importError&&<p role="alert" className="callout">{importError}。未建立書籍，請選擇其他檔案。</p>}<div className="eyebrow">建立工作</div><h2>匯入一本 EPUB</h2><p>先確認來源語言。原始書籍會保存在本機，不被覆寫。</p><label className="field-label">來源模式</label><select aria-label="來源語言" value={language} onChange={e=>setLanguage(e.target.value)}><option value="ja">日文 → 臺灣繁中</option><option value="zh-Hans">簡中 → 臺灣繁中</option></select><label className="field-label">翻譯分段</label><select aria-label="翻譯分段" value={grouping} onChange={e=>setGrouping(e.target.value)}><option value="context">依上下文組成區塊（建議）</option><option value="source">保留原始排版區塊</option></select><small className="muted">依空行、標題與長度分組，原書的段落和換行仍保留。</small><div className="import-area"><span>▤</span><b>EPUB 文字型電子書</b><small>支援 128 MiB／每書 250,000 個原文區塊；不支援 DRM。</small><button className="primary" disabled={busy} onClick={()=>run(()=>importBook(false))}>選擇 EPUB 檔案</button></div><button disabled={busy} onClick={()=>run(()=>importBook(true))}>使用自製範例書，先試用看看</button><button disabled={busy} onClick={()=>run(()=>importBook('fantasy'))}>使用奇幻辨識範例（空白詞庫）</button></>}
   {modal==='settings'&&settingsDraft&&<><h2>翻譯設定</h2><p>儲存後供新工作使用。暫停中的工作保留原設定。</p><ProfileEditor profiles={settingsDraft} setProfiles={setSettingsDraft}/><div className="flex settings-actions"><button className="primary" disabled={busy} onClick={()=>run(commitSettings)}>儲存設定</button><button disabled={busy} onClick={()=>setModal('')}>取消</button></div></>}
   {modal==='history'&&<><h2>候選與人工版本</h2><p>選用任何候選都會保留其他版本。</p>{revs.length?revs.map(r=><article className="revision" key={r.id}><div><b>{r.author}</b><small>{new Date(r.created*1000).toLocaleString('zh-TW')}</small></div><p className="revision-text">{projectText(r.text,active||{}).text}</p><button onClick={()=>run(()=>chooseRevision(r))}>選用這一版</button></article>):<p>目前尚無已保存候選。</p>}</>}
   {modal==='rename'&&<><div className="eyebrow">可預覽、可撤回</div><h2>批次修改既有譯稿</h2><p>只修改勾選的譯稿，不改原文。請排除同名人物與普通詞中的誤命中。</p><div className="rename-fields"><input aria-label="舊譯名" placeholder="舊譯名" value={oldName} onChange={e=>{setOldName(e.target.value);setPlan(null);}}/><span>→</span><input aria-label="新譯名" placeholder="新譯名" value={newName} onChange={e=>{setNewName(e.target.value);setPlan(null);}}/><select value={changeScope} onChange={e=>{setChangeScope(e.target.value);setPlan(null);}}><option value="book">本書</option><option value="chapter">本章</option></select><button disabled={busy} onClick={()=>run(preview)}>{plan?.conflicts?'重新預覽':'預覽影響'}</button></div>
   {plan?.conflicts&&<div role="status"><p>已修改 {plan.count} 段，另有 {plan.conflicts.length} 段衝突，已保留現稿。請確認後重新預覽。</p>
    <div className="diff-list">{plan.conflicts.map(p=><article key={p.unit}><strong>第 {p.chapter+1} 章 · {p.reason}</strong><p>預覽時的譯文　{projectText(p.before,p).text}</p><p>未套用的修改　{projectText(p.after,p).text}</p></article>)}</div></div>}
   {plan?.items&&<><p>{plan.items.length} 段命中；人工鎖定預設不勾選。勾選表示明確同意修改該段。</p><div className="diff-list">{plan.items.map(p=><label key={p.unit} className="diff"><input type="checkbox" checked={chosen.includes(p.unit)} onChange={e=>setChosen(e.target.checked?[...chosen,p.unit]:chosen.filter(x=>x!==p.unit))}/><div><small>第 {p.chapter+1} 章 {p.locked?'· 人工鎖定':''}</small><del>{projectText(p.before,p).text}</del><ins>{projectText(p.after,p).text}</ins></div></label>)}</div><button className="primary" disabled={!chosen.length||busy} onClick={()=>run(apply)}>套用勾選的 {chosen.length} 段</button></>}</>}
   {modal==='export'&&<>{exportDrafts.length>0&&<div className="callout"><b>本書有 {exportDrafts.length} 個暫存草稿，匯出預設只包含已保存選稿。</b>{exportDrafts.map(r=><label className="checkbox" key={r.id}><input type="checkbox" checked={exportChosen.includes(r.id)} onChange={e=>setExportChosen(ids=>e.target.checked?[...ids,r.id]:ids.filter(id=>id!==r.id))}/>第 {r.chapter+1} 章 · 區塊 {r.ordinal+1}</label>)}<button disabled={busy||!exportChosen.length} onClick={()=>run(commitExportDrafts)}>保存勾選草稿並匯出</button><button disabled={busy} onClick={()=>run(()=>exportBook(true))}>只匯出已保存選稿，保留草稿</button></div>}{exportError&&<p role="alert">{exportError}</p>}{dirty&&<p className="callout">目前區塊有未保存修改。<button onClick={()=>run(()=>exportBook(true))}>沿用已保存選稿匯出（保留草稿）</button></p>}<div className="eyebrow">保留原始資源</div><h2>匯出翻譯 EPUB</h2><label>內容模式<select value={exportMode} onChange={e=>setExportMode(e.target.value)}><option value="translated">純臺灣繁中</option><option value="bilingual">原文＋繁中雙語</option></select></label><label className="checkbox"><input type="checkbox" checked={exportDraft} onChange={e=>setExportDraft(e.target.checked)}/>草稿匯出：未完成區塊保留原文</label><details className="export-review-status"><summary>查看各章核對狀態</summary>{reviewIndex.map(c=><p key={c.id}>{c.id+1}. {c.title}：{c.review_status}</p>)}</details><p>已有選稿不代表已核對；未核對內容仍可匯出。</p><p>正式匯出需所有區塊都有選稿。圖片與未修改資源保留；版面仍建議在閱讀器確認。</p><button className="primary" disabled={busy} onClick={()=>run(()=>exportBook())}>{dirty?'保存目前草稿並匯出':'另存 EPUB'}</button></>}
   {modal==='jobs'&&<><h2>執行紀錄與模型建議</h2>{jobs.map(j=><article className="revision" key={j.id}><b>{statusLabel(j.state)} · {j.done}/{j.total}</b><p>{j.chapter!=null?'第 '+(j.chapter+1)+' 章 · ':''}{({translate:'初譯',understand:'長篇理解',audit:'審核',recheck:'複查'})[j.stage]||j.task} · {j.model||j.backend||'未記錄模型'}</p><small>{new Date(j.created*1000).toLocaleString('zh-TW')}</small>{j.error&&<p>{j.error}</p>}</article>)}<h3>人物／校對建議（未自動套用）</h3>{events.filter(e=>e.type.startsWith('epub_')).map(e=><pre key={e.id}>{JSON.parse(e.data).proposal}</pre>)}</>}
  </section></div>}
 </div>;
}
connectCloseGuard();
createRoot(document.getElementById('root')).render(<AppRouter Workspace={App}/>);


