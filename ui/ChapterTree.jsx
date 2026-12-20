import {ChapterProducts} from './ProductStatus.jsx';
import Volumes from './VolumePlan.jsx';
import React,{useEffect,useRef,useState} from 'react';
import {readLocal,writeLocal} from './Reader.jsx';
const stages={translate:'初譯',understand:'長篇理解',audit:'審核',recheck:'複查',resolve:'自動處理疑點',apply:'採用修正',done:'範圍已處理'};
const normalized=s=>s.normalize('NFKC').toLocaleLowerCase();
const pageOf=i=>Math.floor(Math.max(0,i)/50);

function Branch({book,chapter,active,onUnit,api,refresh,cursor,choose}){
 const [request,setRequest]=useState(null),[error,fail]=useState(''),[value,set]=useState(null);
 const root=useRef(null);
 const saved=cursor?.unit===active?cursor.id:active;
 useEffect(()=>{setRequest({offset:0,anchor:saved});},[active,refresh,chapter.id]);
 useEffect(()=>{
  if(!request)return;
  let live=true;
  const path='/books/'+book.id+'/hierarchy/paragraphs?chapter='+chapter.id+'&offset='+request.offset;
  fail('');
  api(path+(request.anchor?'&anchor='+encodeURIComponent(request.anchor):'')).then(r=>{if(live)set(r);})
   .catch(e=>{if(!live)return;if(request.anchor)setRequest({offset:0});else fail(e.message);});
  return ()=>{live=false;};
 },[request]);
 const first=value?.items.find(u=>u.unit===active);
 const marked=value?.items.find(u=>u.id===cursor?.id&&u.unit===active)||first;
 useEffect(()=>{
  if(marked&&marked.id===cursor?.id)choose(marked,false);
 },[marked?.id,active,marked?.partial_text]);
 return <div ref={root} className="tree-units">
  {error?<small role="alert">{error} <button onClick={()=>setRequest({offset:0})}>重試</button></small>:
   !value?<small>載入段落…</small>:<>
   {value.offset>0&&<button onClick={()=>setRequest({offset:value.offset-50})}>前 50 個段落</button>}
   {!value.total&&<small>沒有可翻譯文字</small>}
   {value.items.map(u=><button className={'tree-unit '+(marked===u?'selected':'')} key={u.id}
    aria-current={marked===u?'location':undefined} onClick={()=>{choose(u,true);onUnit(u.unit);}}>
     <span>{String(u.order).padStart(2,'0')}　{u.snippet}</span>
     <small>{({locked:'人工鎖定',finalized:'人工定案',stale:'定案待複核',draft:'編輯中'})[u.protection]||
      (u.selected?'已有初稿':u.partial_text?'局部已保存':'未初譯')}
      {u.grouped>1?' · 區塊 '+u.unit_order:''}{u.pending?' · 待確認 '+u.pending:''}</small>
    </button>)}
   {value.offset+value.items.length<value.total&&<button onClick={()=>setRequest({offset:value.offset+50})}>後 50 個段落</button>}
  </>}
 </div>;
}

export default function ChapterTree({onCoverage,volumeState,book,chapters,current,active,activeChapter,onChapter,onUnit,onPart,onIssues,api,refresh,ready=true}){
 const storage='tree-view:'+book.id;
 const saved=useRef(readLocal(storage,{}));
 const [expanded,expand]=useState(()=>readLocal('tree:'+book.id,[])),[collapsed,collapse]=useState(()=>saved.current.closed||[]);
 const [query,setQuery]=useState(saved.current.query||''),[filter,setFilter]=useState(saved.current.filter||'all');
 const [page,setPage]=useState(saved.current.page||0),[jump,setJump]=useState(''),[error,fail]=useState('');
 const [cursor,mark]=useState(()=>saved.current.cursor);
 const treeRef=useRef(null),last=useRef(null),locate=useRef(false),restored=useRef(false);
 const volumes=volumeState.plan?.volumes||[];
 const index=new Map(chapters.map(c=>[c.id,c]));
 const groups=volumes.map(v=>({...v,rows:v.chapters.map(n=>index.get(n)).filter(Boolean)}));
 const shown=c=>(normalized(c.title).includes(normalized(query))||c.id===current)&&
    (filter==='all'||c.id===current||filter==='missing'&&!c.workflow_complete&&c.units>0||
     filter==='review'&&c.pending>0||filter==='failed'&&c.pipeline_error);
 const ordered=groups.flatMap(v=>v.rows);
 const visible=ordered.filter(shown);
 const pageRows=new Set(visible.slice(page*50,page*50+50).map(c=>c.id));
 const pinned=index.get(current)&&!pageRows.has(current);
 function remember(patch){saved.current={...saved.current,...patch};writeLocal(storage,saved.current);}
 useEffect(()=>{
  if(!ready||!volumes.length)return;
  const first=last.current===null;
  if(last.current===current)return;
  last.current=current;
  if(!first||saved.current.current!==current){
   expand(a=>a.includes(current)?a:[...a,current]);
   const owner=groups.find(v=>v.chapters.includes(current));
   if(owner)collapse(a=>a.filter(k=>k!==owner.id));
   setPage(pageOf(visible.findIndex(c=>c.id===current)));
  }
 },[current,ready,volumeState.plan?.revision]);
 useEffect(()=>{
  if(!ready||!volumes.length)return;
  writeLocal('tree:'+book.id,expanded);
  remember({current,closed:collapsed,query,filter,page,cursor});
 },[expanded,collapsed,current,query,filter,page,cursor,ready,volumeState.plan?.revision]);
 useEffect(()=>{
  if(ready&&volumes.length&&page>pageOf(visible.length-1))setPage(pageOf(visible.length-1));
 },[ready,visible.length,page]);
 useEffect(()=>{
  const pane=treeRef.current?.closest('.workspace-navigation');if(!pane||!ready||!volumes.length)return;
  const save=()=>{if(restored.current)remember({scrollTop:pane.scrollTop});};
  const frame=requestAnimationFrame(()=>{if(!restored.current){pane.scrollTop=saved.current.scrollTop||0;restored.current=true;}});
  pane.addEventListener('scroll',save,{passive:true});
  return ()=>{cancelAnimationFrame(frame);pane.removeEventListener('scroll',save);};
 },[ready,!!volumes.length]);
 useEffect(()=>{
  if(!locate.current)return;
  const target=treeRef.current?.querySelector('[data-chapter-id="'+current+'"]');
  if(target){target.scrollIntoView({block:'start'});locate.current=false;}
 },[current,page,expanded,collapsed,filter,query]);
 function focus(id,move=true){
  const v=volumes.find(v=>v.chapters.includes(id));
  if(v)collapse(old=>old.filter(x=>x!==v.id));
  expand(old=>old.includes(id)?old:[...old,id]);
  if(move&&id!==current)onChapter(id);
 }
 function go(id){
  fail('');setQuery('');setFilter('all');locate.current=true;
  setPage(pageOf(ordered.findIndex(c=>c.id===id)));
  focus(id);
 }
 function choose(u,click){
  if(click)mark({id:u.id,unit:u.unit});
  onPart(u);
 }
 function row(c){
  const open=expanded.includes(c.id);
  return <div key={c.id} data-chapter-id={c.id} className={'tree-chapter '+(current===c.id?'current':'')}>
   <div className="tree-heading">
    <button className="tree-arrow" aria-label={(open?'收起':'展開')+'章節 '+c.title} aria-expanded={open}
     onClick={()=>expand(a=>open?a.filter(x=>x!==c.id):[...a,c.id])}>{open?'▾':'▸'}</button>
    <button className="tree-title" aria-current={c.id===current?'location':undefined} onClick={()=>focus(c.id)}>{c.id+1}　{c.title}</button>
   </div>
   <div className="tree-progress">{c.units!=null?<><small>初譯 {c.translated_paragraphs??c.translated??0}／{c.paragraphs??c.units} 段</small><progress max={c.paragraphs||c.units||1} value={c.translated_paragraphs??c.translated??0}/>{c.partial_saved>0&&<small>其中 {c.partial_saved} 段已保存，待同區塊補齊</small>}<small>{c.missing?`未初譯 ${c.paragraphs!=null?c.paragraphs-c.translated_paragraphs:c.missing} 段`:c.units?'初稿齊備':'無文字區塊'}{c.pipeline_stage?' · '+(c.pipeline_stage==='done'?'':c.run_state==='paused'?'已暫停 · ':c.run_state==='cancelled'?'已結束 · ':c.pipeline_state==='running'?'正在':c.pipeline_state==='failed'?'未完成：':'等待')+stages[c.pipeline_stage]:''}</small></>:<small>正在讀取進度…</small>}{c.coverage&&<><small>缺譯 {c.coverage.gaps} 段 · 稱呼待定 {c.coverage.pending_names} 區塊 · 語意已核 {c.coverage.verified}／{c.units}</small>{c.coverage.first&&<button className="tree-issue" onClick={()=>onCoverage(c.coverage.first)}>{c.coverage.gaps?'查看缺譯':'查看待核對'}</button>}</>}<ChapterProducts chapter={c} open={open} onUnit={onUnit}/>{c.human_verified>0&&<small>人工確認 {c.human_verified} 區塊</small>}{c.model_passed&&<small>模型檢查通過</small>}{c.skipped_rechecks>0&&<small>{c.skipped_rechecks} 段僅經首查</small>}{c.machine_warnings>0&&<button className="tree-issue" onClick={()=>onIssues(c.id,'warnings')}>機器保留疑點 {c.machine_warnings} 項</button>}{c.pending>0&&<button className="tree-issue" onClick={()=>onIssues(c.id)}>待人工驗證 {c.pending} 項</button>}{c.pipeline_error&&<small className="tree-error">未完成：{c.pipeline_error}</small>}</div>
   {open&&ready&&<Branch book={book} chapter={c} active={activeChapter===c.id?active:null}
     onUnit={onUnit} api={api} cursor={cursor} choose={choose} refresh={refresh}/>}
  </div>;
 }
 return <section ref={treeRef} className="chapter-tree" aria-label="章節與段落" aria-busy={!ready}>
  <fieldset disabled={!ready} style={{border:0,padding:0,margin:0,minWidth:0}}>
   <h2>章節與段落</h2>
   <Volumes key={book.id} state={volumeState} chapters={chapters} current={current} go={go}/>
   <input aria-label="搜尋章名" placeholder="搜尋章名…" value={query} onChange={e=>{setQuery(e.target.value);setPage(0);}}/>
   <select aria-label="章節篩選" value={filter} onChange={e=>{setFilter(e.target.value);setPage(0);}}>
    <option value="all">全部章節</option><option value="missing">流程未完成</option>
    <option value="review">待人工驗證</option><option value="failed">失敗／中斷</option>
   </select>
   <button onClick={()=>go(current)}>定位目前章節</button>
   <form onSubmit={e=>{e.preventDefault();const c=chapters[Number(jump)-1];if(c)go(c.id);else fail('請輸入有效的目錄序號');}}>
    <label>跳至目錄序號<input aria-label="目錄序號" type="number" min="1" max={chapters.length} value={jump} onChange={e=>setJump(e.target.value)}/></label>
    <button type="submit">前往章節</button>
   </form>
   {error&&<p role="alert">{error}</p>}
   {pinned&&<button className="tree-pinned" onClick={()=>go(current)}>目前章節：{index.get(current).title} · 點此定位</button>}
   <div className="tree-nodes">{groups.map(v=>{
    const rows=v.rows.filter(c=>pageRows.has(c.id)),open=!collapsed.includes(v.id);
    if(!rows.length)return null;
    const count=key=>v.rows.reduce((n,c)=>n+(Number(c[key])||0),0);
    const pending=count('pending');
    return <section key={v.id} className="tree-volume">
     <button className="tree-volume-title" aria-expanded={open} onClick={()=>collapse(old=>open?[...old,v.id]:old.filter(k=>k!==v.id))}>
      <b>{open?'▾':'▸'}　{v.title}</b>
      <small>{v.rows.some(c=>c.products)?'正文 '+count('text_complete')+'／'+v.rows.length+' 章可用':count('workflow_complete')+'／'+v.rows.length+' 章完成'} · 初稿 {count('translated_paragraphs')}／{count('paragraphs')} 段</small>
      {pending>0&&<small className="tree-attention">{v.rows.filter(c=>c.pending).length} 章待確認</small>}
     </button>
     {open&&rows.map(row)}
    </section>;
   })}</div>
   {visible.length>50&&<div className="flex">
    <button disabled={!page} onClick={()=>setPage(p=>p-1)}>上一批</button><span>{page+1}／{Math.ceil(visible.length/50)}</span>
    <button disabled={(page+1)*50>=visible.length} onClick={()=>setPage(p=>p+1)}>下一批</button>
   </div>}
  </fieldset>
 </section>;
}
