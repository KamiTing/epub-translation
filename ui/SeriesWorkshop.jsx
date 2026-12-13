import ExportLinks from './ExportLinks.jsx';
import SourceCoverage,{consumeLocation,sectionFor} from './SourceCoverage.jsx';
import React,{useEffect,useRef,useState} from 'react';
import {readLocal,writeLocal} from './Reader.jsx';
import './seriesWorkshop.css';
import {Formatter,autoHidden} from './Formatter.jsx';

const languages = {ja:'日文','zh-Hans':'簡體中文','zh-Hant':'繁體中文',mixed:'混合語言',und:'未確認'};
const roles = {body:'正文',extra:'特典／後記',publication:'出版資訊',illustration:'插圖頁',contents:'原版目錄頁',navigation:'導覽資源'};
const statuses = {queued:'等待掃描',scanning:'掃描中',ready:'掃描完成',failed:'需要重試',published:'已建立工作專案',source:'已登錄來源',cancelled:'已取消'};
const imageActions = {original:'留在原位',appendix:'移到插圖附錄',hidden:'隱藏此處',before:'移到指定段前',after:'移到指定段後'};
const encodings = {auto:'自動（UTF-8 或 BOM）','utf-8':'UTF-8','utf-16':'UTF-16（需 BOM）',big5:'Big5',gb18030:'GB18030',cp932:'CP932（日文）'};
const message = err=>err.message.replace(/^Error invoking remote method.*?Error: /,'');
const noop = ()=>{};

function useResource(api,url){
 const [value,setValue]=useState(null),[error,setError]=useState('');
 useEffect(()=>{
  if(!url){setValue(null);return;}
  let live=true;
  setValue(null);setError('');
  api(url).then(data=>{if(live)setValue(data);}).catch(err=>{if(live)setError(message(err));});
  return()=>{live=false;};
 },[url]);
 return {value,error};
}

function Notice({error}) {
 return error?<p className="callout" role="alert">{error}</p>:null;
}

function Language({value,onChange,label='語言'}){
 return <select aria-label={label} value={value} onChange={e=>onChange(e.target.value)}>
  {Object.entries(languages).map(([id,title])=><option value={id} key={id}>{title}</option>)}
 </select>;
}

function Encoding({value,onChange,disabled=false,label='TXT 編碼'}){
 return <select aria-label={label} value={value} disabled={disabled} onChange={e=>onChange(e.target.value)}>
  {Object.entries(encodings).map(([id,title])=><option value={id} key={id}>{title}</option>)}
 </select>;
}

function TextEncodingRetry({entry,disabled,onRetry}){
 const [encoding,setEncoding]=useState(entry.encoding_requested||'auto');
 return <div className="workshop-actions">
  <label>TXT 編碼 <Encoding value={encoding} onChange={setEncoding} disabled={disabled} label={'TXT 編碼 '+entry.filename}/></label>
  <button disabled={disabled} onClick={()=>onRetry(entry.id,encoding)}>依此編碼重新掃描</button>
 </div>;
}

export function WorkshopImport({go,disabled=false}){
 const [pending,setPending]=useState(false),[error,setError]=useState('');
 const [encoding,setEncoding]=useState('auto');
 const resume=readLocal('workshop-batch',null);
 async function start(mode){
  setPending(true);setError('');
  try{
   const batch=await window.epub.scanEpbooks(mode,encoding);
   if(batch){writeLocal('workshop-batch',batch.id);go('/imports/batches/'+batch.id);}
  }catch(err){setError(message(err));}
  finally{setPending(false);}
 }
 return <section className="setup-card workshop-import">
  <h2>掃描 EPUB 或 TXT</h2>
  <p>選擇檔案後會在本機建立結構稿。自動整理排版與來源資訊，可先查看清理對照再建立工作專案。原檔會保留。</p>
  <div className="workshop-actions">
   <button className="primary" disabled={pending||disabled} onClick={()=>start('files')}>選擇 EPUB 或 TXT（可多選）</button>
   <button disabled={pending||disabled} onClick={()=>start('folder')}>選擇資料夾</button>
   <label>TXT 編碼 <Encoding value={encoding} onChange={setEncoding} disabled={pending||disabled}/></label>
   {resume&&<button disabled={pending||disabled} onClick={()=>go('/imports/batches/'+resume)}>繼續上次掃描</button>}
  </div>
  {pending&&<p role="status">正在開啟選檔視窗…</p>}
  <Notice error={error}/>
 </section>;
}

function EntryDetails({api,url,draft,change}){
 const {value,error}=useResource(api,url);
 if(!value)return <><Notice error={error}/>{!error&&<p role="status">正在載入掃描結果…</p>}</>;
 return <LayoutControls key={value.id} api={api} result={value} settings={draft||value.settings} onChange={change} url={url}/>;
}

export function BatchWorkbench({id,api,go,Frame}){
 const base='/imports/batches/'+id;
 const draftKey='workshop-batch-drafts:'+id;
 const [batch,setBatch]=useState(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 const [active,setActive]=useState(()=>readLocal(draftKey,{}).active||''),[group,setGroup]=useState(()=>readLocal(draftKey,{}).group||'');
 const [name,setName]=useState(''),[edits,setEdits]=useState(()=>readLocal(draftKey,{}).edits||{}),[published,setPublished]=useState(null);
 const [seriesId,setSeriesId]=useState('');
 const {value:series}=useResource(api,'/library/series');
 const lastRequest=useRef(null);
 const groups=[...new Set((batch?.entries||[]).filter(entry=>entry.stage==='ready').map(entry=>entry.group))];
 const eligible=(batch?.entries||[]).filter(entry=>entry.stage==='ready'&&(!group||entry.group===group));
 const suggestedReference=entry=>entry.source_format==='txt'&&/(?:正確|正确|對照|对照|參考|参考)(?:本|譯本|译本)?(?:[\s._-]|$)/.test(entry.filename);
 const isSelected=entry=>edits[entry.id]?.selected??!suggestedReference(entry);
 const selected=eligible.filter(isSelected);
 function assignSource(entry){
  writeLocal('source-title:'+id,name.trim()||entry.group);
  go('/series/'+(seriesId||'new')+'/sources/'+id+'/'+entry.id);
 }
 const namesKey='workshop-batch-names:'+id;
 useEffect(()=>{
  let live=true,timer;
  async function poll(){
   try{
    const data=await api(base);
    if(!live)return;
    setBatch(data);
    if(['scanning','publishing','cancelling'].includes(data.stage))timer=setTimeout(poll,450);
   }catch(err){if(live)setError(message(err));}
  }
  poll();
  return()=>{live=false;clearTimeout(timer);};
 },[base,busy]);
 useEffect(()=>{
  if(group&&!groups.includes(group))setGroup('');
  if(!group&&groups.length>1)setGroup(groups[0]);
 },[group,groups.join('|')]);
 useEffect(()=>{
  const suggested=group||groups[0]||'';
  const old=readLocal(namesKey,{});
  const owner=series?.find(item=>item.id===seriesId);
  setName(owner?.title||old[suggested]||suggested);
 },[group,groups.join('|'),seriesId,series]);
 useEffect(()=>{
  if(!eligible.some(entry=>entry.id===active))setActive(eligible[0]?.id||'');
 },[active,eligible.map(entry=>entry.id).join()]);
 useEffect(()=>writeLocal(draftKey,{active,group,edits}),[active,group,edits]);

 function modify(entry,patch){
  lastRequest.current=null;
  setEdits(old=>({...old,[entry]:{...old[entry],...patch}}));
 }
 function changeName(value){
  setName(value);lastRequest.current=null;
  writeLocal(namesKey,{...readLocal(namesKey,{}),[group||groups[0]||'']:value});
 }
 async function action(path,body,onDone=noop){
  setBusy(true);setError('');
  try{const result=await api(base+path,body);onDone(result);}
  catch(err){setError(message(err));}
  finally{setBusy(false);}
 }
 function retryText(entry,encoding){
  action('/retry',{entry,encoding},result=>{
   setEdits(old=>({...old,[entry]:{...old[entry],settings:undefined}}));
   lastRequest.current=null;
   setBatch(result);
  });
 }
 function assemble(){
  const used=new Set();
  return selected.map((entry,index)=>{
   const update=edits[entry.id]||{};
   const suggested=entry.kind==='extra'?1+Math.max(0,...eligible.filter(r=>r.kind!=='extra').map(r=>r.order)):entry.order||index+1;
   let order=update.order??suggested;
   if(update.order===undefined)while(used.has(order))order++;
   used.add(order);
   return {...update.settings,id:entry.id,order,kind:update.kind||entry.kind,duplicate:update.duplicate||(entry.duplicate&&!entry.duplicate.series?'independent':'skip')};
  });
 }
 async function publish(){
  if(!lastRequest.current)lastRequest.current=crypto.randomUUID();
  await action('/publish',{title:name.trim(),request_key:lastRequest.current,entries:assemble(),...(seriesId?{series:seriesId}:{})},result=>{
   lastRequest.current=null;
   setPublished({...result,title:name.trim()});
  });
 }

 return <Frame title="匯入與整理預覽" back="/import" actions={batch&&batch.stage!=='cancelled'&&batch.entries.some(e=>!['source','published'].includes(e.stage))&&<div className="workshop-actions">
  {!!groups.length&&<button className="primary" disabled={busy||batch.stage!=='ready'||!name.trim()||!selected.length} onClick={publish}>
   {busy?'正在處理…':'建立系列工作專案'}{selected.length?'（'+selected.length+' 本）':''}</button>}
  <button disabled={busy||batch.stage==='cancelling'||batch.stage==='publishing'} onClick={()=>{
   if(confirm('要取消本批未發布的掃描項目嗎？已建立的工作專案會保留。'))action('/cancel',{},setBatch);
  }}>取消未發布項目</button>
 </div>}>
  <Notice error={error}/>
  {!batch&&!error&&<p role="status">正在載入批次…</p>}
  {batch&&<>
   <p role="status">{batch.entries.length} 本 · {batch.entries.filter(e=>['ready','published','source'].includes(e.stage)).length} 本已掃描
    {busy&&' · 正在處理'}{batch.stage==='cancelled'&&' · 已取消'}</p>
   <details open={batch.stage==='scanning'||batch.entries.some(row=>row.stage==='failed')||batch.entries.every(e=>e.stage==='source')||undefined} className="setup-card">
    <summary>各卷掃描進度</summary>
    <ul className="workshop-list">{batch.entries.map(entry=><li key={entry.id}>
     <strong>{entry.filename}</strong> <span>{statuses[entry.stage]||entry.stage}{entry.total>0&&' · '+entry.done+'／'+entry.total+' 份文件'}</span>
     {entry.error&&<p>{entry.error}</p>}
     {entry.stage==='failed'&&(entry.source_format==='txt'?
      <TextEncodingRetry key={entry.encoding_requested} entry={entry} disabled={busy||batch.stage!=='ready'} onRetry={retryText}/>:
      <button disabled={busy||batch.stage!=='ready'} onClick={()=>action('/retry',{entry:entry.id},setBatch)}>重試這一卷</button>)}
     {entry.book&&<button onClick={()=>go('/projects/'+entry.book)}>開啟工作專案</button>}
     {entry.series&&<button onClick={()=>go('/series/'+entry.series+'/sources')}>檢視對照來源</button>}
    </li>)}</ul>
   </details>
   {!!groups.length&&batch.stage!=='cancelled'&&<section className="setup-card">
    <div className="workshop-actions">
     {groups.length>1&&<label>建議系列 <select value={group} onChange={e=>{setGroup(e.target.value);setSeriesId('');setPublished(null);lastRequest.current=null;}}>
      <option value="" disabled>選擇要整理的系列</option>{groups.map(g=><option value={g} key={g}>{g}</option>)}
     </select></label>}
     <label>加入書庫 <select value={seriesId} onChange={e=>{setSeriesId(e.target.value);lastRequest.current=null;}}>
      <option value="">建立新系列</option>{series?.map(item=><option value={item.id} key={item.id}>{item.title}</option>)}
     </select></label>
     <label>系列名稱 <input aria-label="系列名稱" value={name} onChange={e=>changeName(e.target.value)} maxLength={300} disabled={!!seriesId}/></label>
    </div>
    <div className="workshop-columns">
     <nav className="workshop-volumes" aria-label="待整理卷冊">
      {eligible.map((entry,index)=>{
       const edit=edits[entry.id]||{};
       const suggested=entry.kind==='extra'?1+Math.max(0,...eligible.filter(r=>r.kind!=='extra').map(r=>r.order)):entry.order||index+1;
       return <article className={entry.id===active?'active':''} key={entry.id}>
        <label><input type="checkbox" checked={isSelected(entry)} onChange={e=>modify(entry.id,{selected:e.target.checked})}/> 建立翻譯工作</label>
        <button className="workshop-volume-title" aria-current={entry.id===active?'true':undefined} onClick={()=>setActive(entry.id)}>{entry.title||entry.filename}</button>
        <small>{languages[edit.settings?.language||entry.language]} · {entry.stats?.documents} 份文件 · {entry.stats?.images} 處插圖
         {entry.language_conflict&&' · 出版語言與正文不同'}</small>
        {entry.source_format==='txt'&&<>
         <small>TXT · {encodings[entry.encoding]||entry.encoding}</small>
         {entry.id===active&&<TextEncodingRetry key={entry.encoding_requested} entry={entry} disabled={busy||batch.stage!=='ready'} onRetry={retryText}/>}
        </>}
        <div className="workshop-actions">
         <label>卷序 <input type="number" min="1" max="10000" aria-label={'卷序 '+entry.filename} value={edit.order??suggested} onChange={e=>modify(entry.id,{order:e.target.valueAsNumber})}/></label>
         <select aria-label={'卷別 '+entry.filename} value={edit.kind||entry.kind} onChange={e=>modify(entry.id,{kind:e.target.value})}>
          <option value="main">正篇</option><option value="extra">外傳／短篇</option>
         </select>
        </div>
         {suggestedReference(entry)&&<small>檔名可能是對照本，預設不建立翻譯工作。請核對用途。</small>}
         <button disabled={busy||batch.stage!=='ready'} onClick={()=>assignSource(entry)}>指定來源與對照</button>
        {entry.duplicate&&<div className="workshop-actions">
         <select aria-label={'重複處理 '+entry.filename} value={edit.duplicate||(entry.duplicate.series?'skip':'independent')} onChange={e=>modify(entry.id,{duplicate:e.target.value})}>
          <option value="skip">{entry.source_format==='txt'?'略過重複文字':'略過重複原檔'}</option><option value="independent">建立獨立整理專案</option>
         </select>
         <button onClick={()=>go('/projects/'+entry.duplicate.id)}>開啟既有卷冊</button>
        </div>}
       </article>;
      })}
     </nav>
     {active&&<EntryDetails key={active} api={api} url={base+'/entries/'+active} draft={edits[active]?.settings} change={settings=>modify(active,{settings})}/>}
    </div>
   </section>}
  </>}
  {published&&<section className="setup-card">
   <h2>{published.title} · 發布結果</h2>
   <ul className="workshop-list">{published.entries.map(row=><li key={row.id}>
    {row.filename} · {row.status==='published'?'已建立':row.status==='skipped'?'已略過重複來源':row.error}
    {row.book&&<button onClick={()=>go('/projects/'+row.book)}>開啟工作專案</button>}
   </li>)}</ul>
   {published.entries.some(row=>row.status==='published')&&<button className="primary" onClick={()=>{writeLocal('workshop-series-origin:'+published.series,base);go('/series/'+published.series);}}>開啟系列</button>}
  </section>}
 </Frame>;
}

function moveContext(image,choice,scan){
 const target=scan.chapters.filter(c=>c.document===choice.document&&c.node<=choice.node).at(-1);
 return (target||scan.chapters.find(c=>c.id===image.section)||scan.chapters[0])?.id||'';
}

function IllustrationDialog({image,scan,settings,url,api,onChange,onClose}){
 const choice=settings.images[image.id]||{placement:'original'};
 const action=typeof choice==='string'?choice:choice.placement;
 const [selected,setSelected]=useState(()=>moveContext(image,choice,scan));
 const [option,setOption]=useState(action),[anchor,setAnchor]=useState(choice.node||''),[offset,setOffset]=useState(0);
 const {value:picture,error:pictureError}=useResource(api,image.missing?null:url+'/image?occurrence='+image.id);
 const movement=option==='before'||option==='after';
 const {value:paragraphs,error:paragraphError}=useResource(api,movement?url+'/paragraphs?'+new URLSearchParams({section:selected,offset}):null);
 const dialog=useRef();
 useEffect(()=>{dialog.current?.showModal();},[]);
 const matches=scan.images.filter(o=>o.id!==image.id&&image.sha256&&o.sha256===image.sha256);
 return <dialog ref={dialog} className="workshop-illustration" onCancel={event=>{event.preventDefault();onClose();}}>
  <header className="workshop-actions"><h2>插圖位置</h2><button onClick={onClose}>關閉</button></header>
  <p>{image.path} · {image.inline?'與文字同頁':'純圖頁'}{image.dimensions?' · '+image.dimensions.join(' × '):''}{image.cover?' · 封面':''}{image.banner?' · 橫幅':''}</p>
  {picture?<img src={picture.data_url} alt={image.alt}/>:<p>{image.missing?'原始圖檔遺失':image.image_warning||pictureError||'載入插圖…'}</p>}
  {image.before&&<p><strong>前段</strong> {image.before}</p>}
  {image.after&&<p><strong>後段</strong> {image.after}</p>}
  {matches.length>0&&<details><summary>同圖另有 {matches.length} 個位置</summary><ul>{matches.map(o=><li key={o.id}>{o.path} · {o.before||o.after||'純圖頁'}</li>)}</ul></details>}
  <label>這一處的排列 <select value={option} onChange={e=>setOption(e.target.value)}>
   {Object.entries(imageActions).map(([key,value])=><option value={key} key={key}>{value}</option>)}
  </select></label>
  {movement&&<>
   <label>目的章節 <select value={selected} onChange={e=>{setSelected(e.target.value);setAnchor('');setOffset(0);}}>
    {scan.chapters.filter(c=>!settings.hidden_documents.includes(c.document)&&!autoHidden(scan,settings,c.document)).map(c=><option value={c.id} key={c.id}>{c.title}</option>)}
   </select></label>
   <label>目的段落 <select value={anchor} onChange={e=>setAnchor(e.target.value)}>
    <option value="">請選擇段落</option>{paragraphs?.items.filter(row=>!settings.hidden_paragraphs?.[paragraphs.document]?.includes(row.node)&&!autoHidden(scan,settings,paragraphs.document,row.node)).map(row=><option value={row.node} key={row.node}>{row.text.slice(0,120)}</option>)}
   </select></label>
   <div className="workshop-actions">
    <button disabled={!offset} onClick={()=>{setAnchor('');setOffset(Math.max(0,offset-40));}}>前 40 段</button>
    <button disabled={!paragraphs||offset+40>=paragraphs.total} onClick={()=>{setAnchor('');setOffset(offset+40);}}>後 40 段</button>
   </div>
   <Notice error={paragraphError}/>
  </>}
  <button className="primary" disabled={movement&&(!anchor||!paragraphs?.items.some(p=>p.node===Number(anchor)))} onClick={()=>{
   const next={...settings.images};
   if(option==='original')delete next[image.id];
   else next[image.id]=movement?{placement:option,document:paragraphs.document,node:Number(anchor)}:{placement:option};
   onChange({...settings,images:next});onClose();
  }}>套用此處</button>
 </dialog>;
}

function ParagraphCleanup({api,url,chapter,settings,onChange,sourceView,scan}){
 const [offset,setOffset]=useState(0);
 const {value,error}=useResource(api,url+'/paragraphs?'+new URLSearchParams({section:chapter.id,offset}));
 const existing=settings.hidden_paragraphs?.[chapter.document]||[];
 function toggle(node,hidden){
  const next={...settings.hidden_paragraphs};
  next[chapter.document]=hidden?[...existing,node]:existing.filter(item=>item!==node);
  if(!next[chapter.document].length)delete next[chapter.document];
  onChange(next);
 }
 return <>
  <h4>逐段清理</h4>
  <Notice error={error}/>
  {!value&&!error&&<p role="status">讀取原文段落…</p>}
  {value&&<>
   {value.items.length===0&&<p>此處是純圖或沒有可清理的段落。</p>}
   <ul className="workshop-list workshop-cleanup">{value.items.map(row=>{
    const hidden=existing.includes(row.node),automatic=autoHidden(scan,settings,chapter.document,row.node);
    const isDestination=Object.values(settings.images).some(image=>image.document===chapter.document&&image.node===row.node);
    const origin=row.origin&&<small title={row.origin.xpath||''}>{row.origin.path?row.origin.path+' · 節點 '+row.node:'原檔第 '+row.origin.line+' 行'}</small>;
    if(sourceView)return <li key={row.node}>{origin}<span className="fmt-raw">{row.raw_text??row.text}</span></li>;
    if(automatic)return <li key={row.node}>{origin}<small>自動排除 · {automatic.label}。可在「查看清理對照」保留這組。</small></li>;
    return <li key={row.node}>
     {origin}<span className="fmt-raw">{(settings.clean_spacing?row.clean_text:row.raw_text)??row.text}</span>
     {row.protection||isDestination?<small>{row.protection||'目前是插圖的指定位置'}</small>:
      <label><input type="checkbox" checked={hidden} onChange={e=>toggle(row.node,e.target.checked)}/> 從整理版隱藏此段</label>}
    </li>;
   })}</ul>
   {value.total>40&&<div className="workshop-actions">
    <button disabled={!offset} onClick={()=>setOffset(Math.max(0,offset-40))}>前 40 段</button>
    <span>{offset+1} 至 {Math.min(value.total,offset+40)}／{value.total} 段</span>
    <button disabled={offset+40>=value.total} onClick={()=>setOffset(offset+40)}>後 40 段</button>
   </div>}
  </>}
 </>;
}

function ChapterExcerpt({api,url,scan,chapter,settings,organized}){
 const {value,error}=useResource(api,url+'/paragraphs?'+new URLSearchParams({section:chapter.id,offset:0}));
 if(error)return <Notice error={error}/>;
 if(!value)return <small>讀取段落…</small>;
 const doc=chapter.document;
 if(organized&&(autoHidden(scan,settings,doc)||settings.hidden_documents.includes(doc)))
  return <p>這份文件已從整理版排除，切換「原始」即可查看。</p>;
 const visible=value.items.filter(row=>!organized||(!settings.hidden_paragraphs?.[doc]?.includes(row.node)&&!autoHidden(scan,settings,doc,row.node)));
 return <blockquote>{visible.length?visible.slice(0,4).map(row=>
  <p key={row.node} className={organized&&settings.standard_indent?'workshop-preview-indent':''}>{(organized&&settings.clean_spacing?row.clean_text:row.raw_text)??row.text}</p>
 ):<p>{value.total>40?'前 40 段皆隱藏，可展開段落查看後文。':'這個章節沒有可抽樣的正文。'}</p>}</blockquote>;
}

function LayoutControls({api,result,settings,onChange,url}){
 const {scan}=result;
 const [origin]=useState(()=>result.book?consumeLocation(result.book,'layout')?.item:null);
 const [located,setLocated]=useState(origin);
 const [tab,setTab]=useState('chapters'),[compare,setCompare]=useState(origin?'source':'organized'),[search,setSearch]=useState('');
 const [differences,setDifferences]=useState(false),[limit,setLimit]=useState(28),[image,setImage]=useState(null);
 const [chapter,setChapter]=useState(origin?sectionFor(scan,origin)?.id:null),[error,setError]=useState(''),[summary,setSummary]=useState(null),[checking,setChecking]=useState(false);
 const [cleanup,setCleanup]=useState(false);
 const [group,setGroup]=useState('');
 const groups=[...new Set(scan.chapters.map(c=>c.parents?.join(' › ')).filter(Boolean))];
 const chapterById=new Map(scan.chapters.map(c=>[c.id,c]));
 const docById=new Map(scan.documents.map(d=>[d.id,d]));
 const filteredDocs=new Set((scan.formatter?.groups||[]).filter(g=>settings.clean_extras&&!settings.keep_groups?.includes(g.id)).map(g=>g.document));
 const changed=tab==='images'?row=>!!settings.images[row.id]||settings.hidden_documents.includes(row.document):
  row=>filteredDocs.has(row.document)||!!settings.chapters[row.id]||settings.hidden_documents.includes(row.document)||settings.hidden_paragraphs?.[row.document]?.length||scan.toc.some(t=>t.section===row.id&&t.status==='repaired');
 const rows=(tab==='images'?scan.images:scan.chapters).filter(row=>{
  const chapter=tab==='images'?chapterById.get(row.section):row;
  if(group&&chapter?.parents?.join(' › ')!==group)return false;
  const label=[row.path,chapter?.title,settings.chapters[chapter?.id]?.title,row.resource].filter(Boolean).join(' ');
  return (!differences||changed(row))&&label.toLowerCase().includes(search.toLowerCase().trim());
 });
 const update=patch=>{setSummary(null);onChange({...settings,...patch});};
 function chapterChange(id,patch){
  const previous=settings.chapters[id]||{};
  update({chapters:{...settings.chapters,[id]:{...previous,...patch}}});
 }
 async function check(){
  setChecking(true);setError('');
  try{setSummary((await api(url+'/preview',result.version?{...settings,version:result.version}:settings)).preview);}
  catch(err){setError(message(err));}
  finally{setChecking(false);}
 }
 const s=summary||(JSON.stringify(settings)===JSON.stringify(result.settings)?result.preview:null);
 const current=chapter?chapterById.get(chapter):null;
 const currentDoc=current?docById.get(current.document):null;
 return <section className="workshop-review">
  <h2>{scan.title}</h2>
  {scan.manuscript?<p><strong>結構稿</strong> · {scan.manuscript.groups>0&&scan.manuscript.groups+' 個目錄群組 · '}發布後，工作區與成品都會排除隱藏的正文。只改排版不會重譯。</p>:<p>舊專案的整理設定只影響原文整理版。重新匯入可建立共用結構稿。</p>}
  <p>{scan.stats.documents} 份閱讀順序文件 · {scan.stats.chapters} 個章節 · {scan.stats.images} 處插圖、{scan.stats.assets} 種圖檔</p>
  <p>{scan.source_format==='txt'?'TXT · '+(encodings[scan.encoding]||scan.encoding):'出版標記 '+(scan.declared_language||'未標記')} · 正文抽樣 {languages[scan.language]}{scan.language_conflict&&' · 需確認語言'}</p>
  <SourceCoverage value={s?.coverage||scan.coverage} onLocate={item=>{
    setLocated(item);setTab('chapters');setSearch('');setDifferences(false);setGroup('');
    setChapter(sectionFor(scan,item)?.id||null);setCompare('source');
    requestAnimationFrame(()=>document.getElementById('source-location')?.scrollIntoView({block:'center'}));
  }}/>
  {located&&<div className="callout" id="source-location"><strong>{located.reason}</strong> · {located.path} · 節點 {located.source_node} {located.field==='tail'?'之後':'內'}
    <p>{located.sample||scan.coverage?.issues?.find(i=>i.path===located.path&&i.source_node===located.source_node&&i.field===located.field)?.sample}</p>
    {sectionFor(scan,located)?<p>對應章節「{sectionFor(scan,located).title}」。請核對原始文件與下方章節預覽。</p>:<p>原檔沒有可對應的章節，請另建整理專案。</p>}
    <button onClick={()=>setLocated(null)}>收起位置</button></div>}
  <Formatter scan={scan} settings={settings} onChange={update}/>
  <div className="workshop-actions">
   <label>整理版語言 <Language value={settings.language} label="整理版語言" onChange={language=>update({language})}/></label>
   <label><input type="checkbox" checked={settings.collapse_spaces} onChange={e=>update({collapse_spaces:e.target.checked})}/> 折疊空段</label>
   <label><input type="checkbox" checked={settings.standard_indent} onChange={e=>update({standard_indent:e.target.checked})}/> 統一正文縮排</label>
  </div>
  <div className="workshop-actions">
   <button onClick={()=>setCompare('source')} aria-pressed={compare==='source'}>原始</button>
   <button onClick={()=>setCompare('organized')} aria-pressed={compare==='organized'}>整理後</button>
   <button disabled={checking} onClick={check}>{checking?'檢查中…':'檢查整理預覽'}</button>
  </div>
  <Notice error={error}/>
  {s?.scope&&<p role="status">保留 {s.scope.included} 段 · 排除 {s.scope.excluded} 段{(s.scope.removed>0||s.scope.restored>0)&&'（本次移除 '+s.scope.removed+' 段、還原 '+s.scope.restored+' 段）'} · 不計空白行</p>}
  {s&&<p role="status">章節修改 {s.chapter_changes} · 折疊空段 {s.empty_paragraphs} · 隱藏段落 {s.hidden_paragraphs} · 隱藏文件 {s.hidden_documents} · 附錄插圖 {s.images.appendix||0} · 隱藏插圖 {s.images.hidden||0} · 目錄待確認 {s.toc_unresolved} · 缺漏圖片 {s.blockers.length}</p>}
  <nav className="workshop-actions" aria-label="整理項目">
   {[['chapters','章節'],['toc','目錄'],['images','插圖'],['notes','掃描說明']].map(([id,label])=><button key={id} aria-pressed={id===tab} onClick={()=>{setTab(id);setLimit(28);setSearch('');}}>{label}</button>)}
  </nav>
  {(tab==='chapters'||tab==='images')&&<>
   <div className="workshop-actions">
    {groups.length>0&&<select aria-label="篩選卷冊或篇章" style={{maxWidth:'100%'}} value={group} onChange={e=>{setGroup(e.target.value);setChapter(null);setLimit(28);}}>
     <option value="">全部卷冊與篇章</option>{groups.map(name=><option key={name} value={name}>{name}</option>)}
    </select>}
    <input aria-label="篩選章節或插圖" placeholder="篩選章節或插圖…" value={search} onChange={e=>{setSearch(e.target.value);setLimit(28);}}/>
    <label><input type="checkbox" checked={differences} onChange={e=>{setDifferences(e.target.checked);setLimit(28);}}/> 只看差異</label>
   </div>
   {tab==='chapters'&&current&&<section className="workshop-detail">
    <div className="workshop-actions"><h3>{compare==='source'?current.title:settings.chapters[current.id]?.title||current.title}</h3><button onClick={()=>{setChapter(null);setCleanup(false);}}>關閉章節預覽</button></div>
    {current.parents?.length>0&&<small>{current.parents.join(' › ')}</small>}
    <p>{roles[current.role]||current.role} · {current.path} · {current.paragraphs} 段</p>
    {!!current.toc_titles.length&&<p>原目錄名稱 {current.toc_titles.join('、')}</p>}
    <ChapterExcerpt key={current.id} api={api} url={url} scan={scan} settings={settings} chapter={current} organized={compare==='organized'}/>
    <small>語言抽樣 {languages[current.language]} · {current.confidence==='high'?'信心高':'需確認'}</small>
    {compare==='organized'&&<>
     <div className="workshop-actions">
      <label>整理章名 <input aria-label="整理章名" value={settings.chapters[current.id]?.title??current.title} onChange={e=>chapterChange(current.id,{title:e.target.value})} maxLength={300}/></label>
      <label>章節語言 <Language label="章節語言" value={settings.chapters[current.id]?.language||current.language} onChange={language=>chapterChange(current.id,{language})}/></label>
      <button onClick={()=>{const next={...settings.chapters};delete next[current.id];update({chapters:next});}}>還原章名與語言</button>
     </div>
     {currentDoc&&<label><input type="checkbox" checked={settings.hidden_documents.includes(current.document)} onChange={e=>update({
      hidden_documents:e.target.checked?[...settings.hidden_documents,current.document]:settings.hidden_documents.filter(id=>id!==current.document)
     })}/> 從整理版隱藏整份文件{currentDoc.sections.length>1?'（含 '+currentDoc.sections.length+' 個章節）':''}</label>}
    </>}
    <div className="workshop-actions"><button aria-expanded={cleanup} onClick={()=>setCleanup(v=>!v)}>{cleanup?'收起段落':'查看並清理段落'}</button></div>
    {cleanup&&<ParagraphCleanup scan={scan} key={current.id} api={api} url={url} chapter={current} settings={settings} sourceView={compare==='source'}
                                onChange={hidden_paragraphs=>update({hidden_paragraphs})}/>}
   </section>}
   <ul className="workshop-list workshop-review-list">
    {rows.slice(0,limit).map(row=><li key={row.id}>
     {tab==='chapters'?<>
      <button onClick={()=>{setChapter(row.id);setCleanup(false);}}>{compare==='source'?row.title:settings.chapters[row.id]?.title||row.title}</button>
      <small>{row.parents?.length>0&&row.parents.join(" › ")+" · "}{roles[row.role]} · {languages[compare==='source'?row.language:settings.chapters[row.id]?.language||row.language]}
       {compare==='organized'&&(settings.hidden_documents.includes(row.document)?' · 整份文件將隱藏':
       autoHidden(scan,settings,row.document)?' · 自動排除整頁':filteredDocs.has(row.document)?' · 已整理來源資訊':'')}</small>
     </>:<>
      <button onClick={()=>setImage(row)}>{chapterById.get(row.section)?.title||'插圖'} · {row.inline?'同頁':'純圖'} · {row.resource?.split('/').pop()||'未找到圖片'}</button>
      {compare==='organized'&&<small>{settings.hidden_documents.includes(row.document)?'整份文件將隱藏':imageActions[settings.images[row.id]?.placement||settings.images[row.id]||'original']}</small>}
      {row.duplicates>1&&<small>同圖片共 {row.duplicates} 處</small>}
     </>}
    </li>)}
   </ul>
   {!rows.length&&<p>沒有符合條件的項目。</p>}
   {rows.length>limit&&<button onClick={()=>setLimit(n=>n+28)}>再載入 28 項（共 {rows.length} 項）</button>}
  </>}
  {tab==='toc'&&<>
   <p>{scan.stats.toc_repaired} 條自動修復 · {scan.stats.toc_unresolved} 條來源連結需要確認</p>
   <ul className="workshop-list">{scan.toc.filter(row=>!differences||row.status!=='valid'||settings.toc[row.section_key]).slice(0,limit).map(row=><li key={row.section_key}>
    <strong>{row.label||row.href}</strong><small>{compare==='source'?row.href:row.status==='valid'?'連結可用':row.status==='repaired'?'已定位至正文':'需要指定目標'}</small>
    {compare==='organized'&&row.status!=='valid'&&<>
     <span>{chapterById.get(settings.toc[row.section_key]||row.section)?.title||'尚未指定'}</span>
     <select aria-label={'目錄目標 '+row.label} value={settings.toc[row.section_key]||''} onChange={e=>{
      const toc={...settings.toc};if(e.target.value)toc[row.section_key]=e.target.value;else delete toc[row.section_key];
      update({toc});
     }}>
      <option value="">採用掃描建議</option>{scan.chapters.filter(c=>!settings.hidden_documents.includes(c.document)&&!autoHidden(scan,settings,c.document)).map(c=><option key={c.id} value={c.id}>{c.title}</option>)}
     </select>
    </>}
   </li>)}</ul>
   {scan.toc.length>limit&&<button onClick={()=>setLimit(n=>n+28)}>再載入目錄項目</button>}
   {!scan.toc.length&&<p>來源沒有可用目錄，整理版會依閱讀順序產生。</p>}
  </>}
  {tab==='notes'&&<>
   {scan.notes.length?<ul className="workshop-list">{scan.notes.map((note,i)=><li key={i}>{note.text}{note.path&&' · '+note.path}{note.counts&&' · '+Object.entries(note.counts).map(([k,v])=>k+' '+v).join('、')}</li>)}</ul>:<p>掃描沒有發現其他需要確認的項目。</p>}
   <p>特典、後記與版權頁預設保留。自動排除項目可在清理對照還原，手動隱藏項目可到章節取消勾選。</p>
  </>}
  {image&&<IllustrationDialog key={image.id} image={image} scan={scan} settings={settings} url={url} api={api} onChange={onChange} onClose={()=>setImage(null)}/>}
 </section>;
}

export function LayoutWorkbench({id,api,go,Frame}){
 const base='/books/'+id+'/layout',key='workshop-layout-draft:'+id;
 const [ackLinks,setAckLinks]=useState(false);
 const [record,setRecord]=useState(null),[settings,setSettings]=useState(null),[error,setError]=useState('');
 const [busy,setBusy]=useState(''),[edition,setEdition]=useState(null),[name,setName]=useState('');
 const request=useRef(null);
 useEffect(()=>{
  let live=true;
  api(base).then(result=>{
   if(!live)return;
   setRecord(result);
   const draft=readLocal(key,null);
   setSettings(draft?.version===result.version?draft.settings:result.settings);
   if(draft&&draft.version!==result.version)setError('整理版已更新，先前版本的暫存設定已保留，可重新檢查後輸入。');
  }).catch(err=>{if(live)setError(message(err));});
  return()=>{live=false;};
 },[base]);
 function update(value){
  setSettings(value);setEdition(null);request.current=null;
  if(record)writeLocal(key,{version:record.version,settings:value});
 }
 const dirty=record&&settings&&JSON.stringify(settings)!==JSON.stringify(record.settings);
 const missingLinks=!!record?.preview?.unresolved_links?.length;
 useEffect(()=>setAckLinks(false),[id,record?.version,dirty]);
 async function save(){
  setBusy('儲存整理版');setError('');
  try{
   const result=await api(base+'/publish',{...settings,version:record.version});
   setRecord({...record,...result});setSettings(result.settings);
   writeLocal(key,null);request.current=null;
  }catch(err){setError(message(err));}
  finally{setBusy('');}
 }
 async function publishEdition(){
  setBusy('建立原文整理版');setError('');
  if(!request.current)request.current=crypto.randomUUID();
  try{
   const result=await api(base+'/export',{version:record.version,request_key:request.current,acknowledge_links:ackLinks,...(name.trim()?{title:name.trim()}:{})});
   setEdition(result);
  }catch(err){setError(message(err));}
  finally{setBusy('');}
 }
 return <Frame title="書籍整理" back={readLocal('workshop-layout-origin:'+id,record?.series?'/series/'+record.series:'/projects/'+id)} actions={record&&settings&&
  <div className="workshop-actions">
   {dirty&&<button disabled={!!busy} onClick={()=>{update(record.settings);writeLocal(key,null);}}>還原至已發布版本</button>}
   <button className="primary" disabled={!!busy||(!dirty&&missingLinks&&!ackLinks)} onClick={dirty?save:publishEdition}>
    {busy?'正在'+busy+'…':dirty?'發布此版整理':'建立原文整理版'}
   </button>
  </div>}>
  <Notice error={error}/>
  {record&&settings?<>
   <section className="setup-card workshop-export" aria-label="原文整理版">
    <p>整理版第 {record.version} 版 · 成品保存在書庫</p>
    {!dirty&&<ExportLinks report={edition||record.preview} layout finished={!!edition}/>}
    {!dirty&&missingLinks&&!edition&&<label className="checkbox"><input type="checkbox" checked={ackLinks} onChange={e=>setAckLinks(e.target.checked)}/>已檢查目標，同意略過無法保留的連結並建立原文整理版</label>}
    {!dirty&&<div className="workshop-actions">
     <label>成品名稱（選填） <input value={name} maxLength={300} onChange={e=>{setName(e.target.value);request.current=null;setEdition(null);}}/></label>
    </div>}
    {busy&&<p role="status">正在{busy}…</p>}
    {edition&&<div className="workshop-actions"><strong>{edition.title} 已建立</strong>
     <button onClick={()=>go('/editions/'+edition.id+'/read')}>閱讀成品</button>
     <button onClick={()=>window.epub.saveEdition(edition.id).catch(err=>setError(message(err)))}>另存 EPUB 副本</button>
     {edition.source_format==='txt'&&<button onClick={()=>window.epub.saveEdition(edition.id,'txt').catch(err=>setError(message(err)))}>另存整理 TXT（UTF-8）</button>}
    </div>}
    {edition?.layout_summary&&<details>
     <summary>查看成品核對摘要</summary>
     <p>已修復目錄 {edition.layout_summary.toc_repaired} 項 · 隱藏文件 {edition.layout_summary.hidden_documents} 份 · 隱藏段落 {edition.layout_summary.hidden_paragraphs} 段</p>
     <p>插圖附錄 {edition.layout_summary.images.appendix||0} 處 · 隱藏插圖 {edition.layout_summary.images.hidden||0} 處</p>
     {edition.layout_diagnostics?.unresolved_toc?.length>0&&<p>尚未定位的原目錄 {edition.layout_diagnostics.unresolved_toc.join('、')}</p>}
     {edition.layout_diagnostics?.unresolved_links?.length>0&&<ul className="workshop-list">
      {edition.layout_diagnostics.unresolved_links.map((item,i)=><li key={i}>未帶入成品的來源連結 {item.path} · {item.href}</li>)}
     </ul>}
    </details>}
   </section>
   <section className="setup-card"><LayoutControls key={record.version} api={api} result={record} settings={settings} onChange={update} url={base}/></section>
  </>:!error&&<p role="status">載入整理資料…</p>}
 </Frame>;
}

export function SeriesShelf({api,go,query=''}){
 const {value,error}=useResource(api,'/library/series');
 const results=value?.filter(item=>item.title.toLowerCase().includes(query.toLowerCase().trim()));
 return <><Notice error={error}/>{!!results?.length&&<div className="book-grid workshop-series-shelf">
  {results.map(item=><button className="book-card" key={item.id} onClick={()=>go('/series/'+item.id)}>
   <span className="book-cover" aria-hidden="true">冊</span><div><h2>{item.title}</h2><p>{item.volumes} 本工作專案{item.sources?' · '+item.sources+' 份來源':''}</p></div>
  </button>)}
 </div>}</>;
}

export function SeriesOverview({id,api,go,Frame}){
 const {value,error}=useResource(api,'/library/series/'+id);
 const back=readLocal('workshop-series-origin:'+id,'/library');
 return <Frame title={value?.title||'系列'} back={back} actions={<div className="workshop-actions">
   <button className="primary" onClick={()=>go('/series/'+id+'/sources')}>來源與對照</button>
   <button onClick={()=>go('/import')}>掃描其他卷冊</button>
  </div>}>
  <Notice error={error}/>
  {!value&&!error&&<p role="status">正在載入系列…</p>}
  {value&&!value.books.length&&<p className="setup-card">已登錄 {value.sources} 份來源，尚未建立翻譯工作。到「來源與對照」指定翻譯正文即可建立。</p>}
  {value&&['main','extra'].map(kind=>{
   const books=value.books.filter(book=>(book.source_kind||book.kind)===kind)
    .sort((a,b)=>(a.source_volume||a.order)-(b.source_volume||b.order));
   return books.length>0&&<section className="setup-card" key={kind}>
    <h2>{kind==='main'?'正篇':'外傳與短篇'}</h2>
    <ol className="workshop-list workshop-series-books">{books.map(book=><li key={book.id}>
     <div><strong>{book.source_volume||book.order} · {book.title}</strong><span>{book.edition_name&&book.edition_name+' · '}{languages[book.language]} · 初稿 {book.done||0}／{book.total} 區塊</span>
      {book.volumes?.length>1&&<details><summary>共 {book.volumes.length} 卷</summary>{book.volumes.map(v=><p key={v.id}>{v.title} · {v.chapters.length} 章</p>)}</details>}</div>
     <div className="workshop-actions">
      <button className="primary" onClick={()=>go('/projects/'+book.id+'/workspace')}>開啟工作區</button>
      <button onClick={()=>go('/projects/'+book.id)}>{book.volumes?.length>1?'作品首頁':'單卷首頁'}</button>
      <button onClick={()=>go('/projects/'+book.id+'/layout')}>整理與匯出</button>
      <button onClick={()=>go('/projects/'+book.id+'/setup/2')}>參考提取設定</button>
      <button onClick={()=>go(book.edition?'/editions/'+book.edition+'/read':'/projects/'+book.id+'/reader')}>閱讀</button>
     </div>
    </li>)}</ol>
   </section>;
  })}
 </Frame>;
}
