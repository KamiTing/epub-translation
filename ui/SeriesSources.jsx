import React,{useEffect,useRef,useState} from 'react';
import {readLocal,writeLocal} from './Reader.jsx';
import {beforeClose} from './closeState.mjs';
import SourceEditor,{WorkEditor} from './SourceEditor.jsx';
import {PairEditor,DisclosureEditor,RuleList,Point} from './SourceRules.jsx';
import {sourceRoles,langs,grants,isText,areaRef,versionRef,volumeName,span} from './sourceAssignments.mjs';
import ParallelEditor from './ParallelEditor.jsx';
import SeriesArtwork from './SeriesArtwork.jsx';
import SeriesMemory from './SeriesMemory.jsx';
import './sources.css';
import './parallel.css';

const message=e=>e.message.replace(/^Error invoking remote method.*?Error: /,'');
const pages={sources:'來源檔案',works:'翻譯工作',pair:'配對範圍',art:'跨版補圖',memory:'人物與術語',disclosure:'揭露位置'};
const empty={works:[],sources:[],rules:[],publications:[]};
const editions={auto:'自動辨識 TXT 編碼','utf-8':'UTF-8','utf-16':'UTF-16（需 BOM）',big5:'Big5',gb18030:'GB18030',cp932:'CP932（日文）'};

function Works({data,open,go}){
 return <section className="src-panel">
  <h2>翻譯工作</h2><p>登錄各工作的版本與卷次，方便選擇對照目標。工作區內的翻譯語言仍依章節核對。</p>
  {!data.works.length&&<p>目前沒有翻譯工作。可先在「來源檔案」指定翻譯正文，再建立工作。</p>}
  {data.works.map(b=><article key={b.book} className="src-work">
   <div><small>{volumeName(b)} · {b.edition} · {langs[b.language]}</small><h3>{b.title}</h3>
   <small>{b.sections.length} 節</small></div>
   <div className="src-presets"><button onClick={()=>open('work',b)}>標記工作版本</button>
    <button onClick={()=>go('/projects/'+b.book+'/workspace')}>開啟工作區</button></div>
  </article>)}
 </section>;
}

function FileDetails({record:r,data,open,save,scan,go,api,base}){
 const accessible=r.areas.filter(a=>a.available).reduce((n,a)=>n+a.available,0);
 const pairs=data.rules.filter(t=>t.valid&&t.kind==='pair');
 const imageRequest=useRef(0);
 const [peek,setPeek]=useState(null),[issue,setIssue]=useState(''),[reading,setReading]=useState('');
 async function image(area,index){
  const token=++imageRequest.current;
  setIssue('');
  try{
   const result=await api(base+'/image',{...areaRef(r,area),index});
   if(imageRequest.current===token)setPeek({...result,index,area});
  }catch(e){if(imageRequest.current===token)setIssue(message(e));}
 }
 return <section className="src-panel src-detail">
  <div className="src-bar"><small>{r.edition} · 修訂 {r.revision} · {r.areas.length} 個範圍</small>
   <span className={r.enabled?'src-badge':'src-warning'}>{r.enabled?'已啟用':'已停用'}</span></div>
  <h2 className="src-file">{r.filename}</h2>
  <div className="workshop-actions">
   {r.enabled&&<button onClick={()=>open('edit',r)}>編輯來源</button>}
   <button onClick={()=>scan(r)}>替換檔案</button>
   <button onClick={()=>{if(!r.enabled||confirm('停用後會撤銷本檔所有權限，配對和揭露設定會失效。已建立的翻譯工作和人工稿會保留。'))
    save('enabled',{...versionRef(r),enabled:!r.enabled});}}>{r.enabled?'停用來源':'重新啟用（不恢復權限）'}</button>
  </div>
  {!r.enabled?<p className="src-warning">已關閉所有權限。重新啟用後需重新授權。</p>:
   <div className="src-note"><strong>參考資料預覽</strong><p>本檔可讀 {accessible} 節 · 系列累計提取 {data.actual.extracted} 筆候選 · 已收到引用回執 {data.actual.cited} 筆（其中遠端 {data.actual.sent} 筆）</p>
    <small>請到「人物與術語」提取中文稱呼及用語。沒有核准的日中對齊時，不會推測日文譯名。</small>
   </div>}
  {issue&&<p className="src-warning" role="alert">{issue}</p>}
  {r.areas.map(a=>{
   const project=data.publications.find(p=>p.source===r.source&&p.area===a.id);
   const linked=pairs.filter(t=>[t.origin,t.target].some(p=>p.source===r.source&&p.area===a.id));
   const flags=Object.entries(grants).filter(([k])=>a[k]).map(([,v])=>v);
   return <article key={a.id} className="src-area">
    <div className="src-bar"><strong>{volumeName(a)} · {sourceRoles[a.role]}</strong><span>{langs[a.language]} · {a.chapters} 節</span></div>
    <p>{a.first_title}{a.first!==a.last&&' ～ '+a.last_title}</p>
    <div className="src-tags">
     {isText(a)&&<span>{linked.length?'已指定 '+linked.length+' 個配對範圍 · 已確認 '+linked.reduce((sum,t)=>sum+(t.confirmed||0),0)+' 組':'單語'}</span>}
     {a.placeholders>0&&<span className="src-warning">待補圖 {a.placeholders} 節</span>}
     {a.images>0&&<span>圖片 {a.images} 處</span>}
     {isText(a)&&<span>{flags.join(' · ')||'未授權'}</span>}
    </div>
    {!!a.available&&<button aria-expanded={reading===a.id} onClick={()=>setReading(reading===a.id?'':a.id)}>{reading===a.id?'收起段落':'預覽段落'}</button>}
    {reading===a.id&&!!a.available&&<div className="src-note"><Point base={base} api={api} label="預覽" source
     choice={{ref:areaRef(r,a),sections:span(r.sections,a)}}/></div>}
    {a.role==='body'&&(project?<button onClick={()=>go('/projects/'+project.book+'/workspace')}>開啟已建立的工作</button>:
     r.enabled&&<button onClick={()=>save('publish',areaRef(r,a))}>為此範圍建立翻譯工作</button>)}
    {a.role==='images'&&r.enabled&&<button onClick={()=>image(a,0)}>查看圖片</button>}
    {peek?.area.id===a.id&&r.enabled&&<div className="src-image">
     <small>原書位置 · {peek.title} · {peek.inline?'內文插圖':'獨立圖頁'}</small>
      <img src={peek.data_url} alt={'第 '+(peek.index+1)+' 處圖片'}/>
     <div className="src-presets">
      <button disabled={!peek.index} onClick={()=>image(a,peek.index-1)}>上一張</button>
      <select aria-label="選擇圖片位置" value={peek.index} onChange={e=>image(a,Number(e.target.value))}>
        {Array.from({length:peek.total},(_,i)=><option key={i} value={i}>第 {i+1}／{peek.total} 處</option>)}
       </select>
      <button disabled={peek.index+1>=peek.total} onClick={()=>image(a,peek.index+1)}>下一張</button>
      <button onClick={()=>{imageRequest.current++;setPeek(null);}}>收起圖片</button>
     </div></div>}
   </article>;
  })}
  <details><summary>來源修訂紀錄（{r.history.length}）</summary>
   {r.history.map(h=><p key={h.revision}>修訂 {h.revision} · {new Date(h.created*1000).toLocaleString('zh-TW')} · {h.enabled?'啟用':'停用'} · {h.edition} · {h.filename} · {h.ranges} 個範圍</p>)}
  </details>
 </section>;
}

function Files({data,active,choose,...props}){
 const record=data.sources.find(s=>s.source===active)||data.sources[0];
 return record?<div className="src-grid">
  <nav aria-label="來源檔案清單">{data.sources.map(s=><button key={s.source} aria-current={s.source===record.source?'true':undefined} onClick={()=>choose(s.source)}>
   <small>{s.enabled?s.edition:'已停用'} · {s.areas.length} 個範圍</small><strong>{s.filename}</strong>
  </button>)}</nav>
  <FileDetails key={record.source+':'+record.revision} {...{record,data,...props}}/>
 </div>:<section className="src-panel src-empty">
  <h2>加入第一份對照資料</h2>
  <p>可先放入正確中文譯本，再補日文原稿或含插圖的 EPUB。同一檔案可以分給多卷。指定為參考的內容不會列入翻譯進度。</p>
  {data.works.length>0&&<p>這個系列已有 {data.works.length} 份翻譯工作，可到「翻譯工作」標記版本。</p>}
 </section>;
}

export default function SeriesSources({id,batch,entry,api,go,Frame}){
 const base='/library/series/'+id+'/sources',origin=batch?'/imports/batches/'+batch:'/series/'+id;
 const [data,setData]=useState(null),[screen,setScreen]=useState('sources'),[active,setActive]=useState('');
 const [draft,setDraft]=useState(null),[messageText,notice]=useState(''),[error,setError]=useState('');
 const [busy,setBusy]=useState(''),[encoding,setEncoding]=useState('auto'),[queue,setQueue]=useState(null);
 const [aligning,align]=useState(''),[initial,prepareExtraction]=useState(null);
 const pending=useRef(null),changed=useRef(false),alive=useRef(true),status=useRef(null);
 useEffect(()=>{
  alive.current=true;
  async function init(){
   try{
    const current=id==='new'?empty:await api(base);
    if(!alive.current)return;
    setData(current);
    if(batch&&entry){
     const options=readLocal('workshop-batch-drafts:'+batch,{}).edits?.[entry]||{};
     const settings=options.settings,record=await prepare(batch,entry,settings);
     if(alive.current)open('edit',record,{batch,settings},null,readLocal('source-title:'+batch,'')||record.filename.replace(/\.[^.]+$/,''));
    }
   }catch(e){if(alive.current)fail(e);}
  }
  init();
  return ()=>{alive.current=false;};
 },[base,batch,entry]);
 useEffect(()=>beforeClose(()=>{
  if(changed.current||busy)throw Error('來源設定尚未儲存或掃描尚未完成。請先儲存或取消。');
 }),[busy]);
 function dirty(){changed.current=true;pending.current=null;}
 function clean(){changed.current=false;pending.current=null;setError('');}
 function allow(){if(busy||changed.current&&!confirm('捨棄尚未儲存的調整？'))return false;clean();return true;}
 function switchPage(key,alignment=null){
  if(!allow())return;
  reset();align('');prepareExtraction(alignment);setScreen(key);
 }
 function refresh(){api(base).then(latest=>{if(alive.current)setData(latest);}).catch(fail);}
 function fail(e){setError(message(e));notice('');status.current?.scrollIntoView({block:'nearest'});}
 function reset(){changed.current=false;pending.current=null;setDraft(null);setError('');notice('');}
 function leave(path){
  if(!busy&&(!changed.current||confirm('捨棄尚未儲存的來源設定？')))go(path);
 }
 function open(kind,record,staged,replacement,title){
  reset();setDraft({kind,record,staged,replacement,title,fresh:id==='new'});
  requestAnimationFrame(()=>status.current?.scrollIntoView({block:'start'}));
 }
 function cancel(){
  if(changed.current&&!confirm('捨棄尚未儲存的設定？'))return;
  if(batch){go(origin);return;}
  reset();
 }
 async function save(action,body){
  if(busy)return;
  const key=JSON.stringify([action,body]);
  if(pending.current?.key!==key)pending.current={key,id:crypto.randomUUID()};
  setBusy('正在儲存…');setError('');notice('');
  try{
   const result=await api(base,{action,data:body,request_key:pending.current.id});
   changed.current=false;
   if(batch){go('/series/'+result.series+'/sources');return;}
   const latest=await api(base);
   setData(latest);
   if(result.source)setActive(result.source);
   if(draft?.staged)setQueue(old=>old&&{...old,entries:old.entries.filter(e=>e.id!==draft.record.asset)});
   reset();
   notice(({add:'已儲存來源。尚未開始翻譯或提取。',edit:'來源設定已儲存。',enabled:body.enabled?'已啟用，請重新授權。':'來源已停用。',
     pair:'已登錄章節範圍，尚未對齊段落。',disclosure:'已記錄揭露位置，可以檢查可見範圍。',withdraw:'已撤回設定。',edition:'已更新版本標記。',
     align:'對齊已儲存。只有已確認的組合能用於提取。',place:'已更新圖位。先前成品不變。',illustrated:'已建立獨立的唯讀成品。',
     decide:'核對結果已保存。',bind:'已設定引用範圍。可使用「預覽實際引用」選擇工作段落核對。',unbind:'引用已撤回。',
     publish:result.existing?'已有工作，未重複建立。':'已建立獨立翻譯工作，尚未呼叫模型。'})[action]);
   if(!['decide','place','illustrated','unbind'].includes(action))status.current?.scrollIntoView({block:'start'});
   return result;
  }catch(e){fail(e);}finally{setBusy('');}
 }
 const prepare=(b,e,settings)=>api('/imports/batches/'+b+'/entries/'+e+'/source-preview',settings?{settings}:{});
 async function prepareItem(q,item){
  setBusy('正在檢查卷章…');setError('');
  try{
   const record=await prepare(q.id,item.id);
   open('edit',record,{batch:q.id},q.replacement);
  }catch(e){fail(e);}finally{setBusy('');}
 }
 async function scan(replacement=null){
  if(busy)return;
  setBusy('選擇來源檔案…');setError('');notice('');
  try{
   let result=await window.epub.scanEpbooks('files',encoding);
   if(!result)return;
   writeLocal('workshop-batch',result.id);
   while(alive.current&&result.stage==='scanning'){
    setBusy('正在本機建立結構稿 · '+result.entries.filter(x=>x.stage==='ready').length+'／'+result.entries.length+' 份完成');
    await new Promise(r=>setTimeout(r,360));result=await api('/imports/batches/'+result.id);
   }
   if(!alive.current)return;
   if(replacement&&result.entries.length!==1){
    setError('替換來源請只選一份檔案，原有來源未變更。');return;
   }
   const q={id:result.id,entries:result.entries,replacement};
   setQueue(q);
   if(q.entries.length===1&&q.entries[0].stage==='ready')await prepareItem(q,q.entries[0]);
  }catch(e){fail(e);}finally{setBusy('');}
 }
 const common={data,api,base,save,cancel,dirty,clean,allow,fail,refresh,problem:error};
 const selectedRule=data?.rules.find(r=>r.id===aligning&&r.valid);
 const showAdd=!draft&&!batch&&screen==='sources';
 return <Frame title="來源與對照" back={origin} subtitle={data?.title||'先指定來源，再決定是否建立翻譯工作。'} navigate={leave}
  actions={showAdd&&<div className="src-add"><button disabled={!!busy} className="primary" onClick={()=>scan()}>加入檔案</button>
   <details><summary>TXT 編碼</summary><select aria-label="來源 TXT 編碼" value={encoding} onChange={e=>setEncoding(e.target.value)}>
    {Object.entries(editions).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></details></div>}>
  <div className="src-page">
   <div ref={status} className="src-status">{error&&<p className="callout" role="alert">{error}</p>}
    {(busy||messageText)&&<p role="status">{busy||messageText}</p>}</div>
   {data?<fieldset disabled={!!busy} className="src-shell">
    {draft?<>
     {draft.kind==='work'&&<WorkEditor item={draft.record} {...common}/>}
     {draft.kind==='edit'&&<SourceEditor draft={draft} {...common}/>}
     {draft.kind==='pair'&&<PairEditor {...common}/>}
     {draft.kind==='disclosure'&&<DisclosureEditor {...common} previous={draft.record}/>}
    </>:!batch&&<>
     <nav className="src-tabs" aria-label="來源管理">{Object.entries(pages).map(([k,v])=>
      <button key={k} aria-current={screen===k?'page':undefined} onClick={()=>switchPage(k)}>{v}
       {k==='sources'?' · '+data.sources.length:k==='works'?' · '+data.works.length:''}</button>)}</nav>
     {screen==='sources'&&<>
      {!!queue?.entries.length&&<section className="src-panel"><div className="src-bar"><h3>待核對的檔案</h3>
       <button onClick={()=>setQueue(null)}>收起清單</button></div>
       {queue.entries.map(item=><div key={item.id} className="src-work"><span>{item.filename}</span>
        {item.stage==='ready'?<button onClick={()=>prepareItem(queue,item)}>核對來源</button>:
         <span className="src-warning">{item.error||'尚未就緒'}<button onClick={()=>go('/imports/batches/'+queue.id)}>查看掃描</button></span>}</div>)}</section>}
      <Files {...{data,active,open,save,go,api,base,scan}} choose={setActive}/>
     </>}
     {screen==='works'&&<Works {...{data,open,go}}/>}
     {screen==='art'&&<SeriesArtwork {...common} go={go}/>}
      {screen==='memory'&&<SeriesMemory {...common} initial={initial}/>}
      {screen==='pair'&&selectedRule&&<ParallelEditor rule={selectedRule} {...common}
       extract={doc=>switchPage('memory',doc)} back={()=>switchPage('pair')}/>}
      {['pair','disclosure'].includes(screen)&&!selectedRule&&<RuleList key={screen} kind={screen} {...common} open={open}
       align={r=>{reset();align(r.id);}}/>}
    </>}
   </fieldset>:!error&&<p>正在開啟來源清單…</p>}
  </div>
 </Frame>;
}
