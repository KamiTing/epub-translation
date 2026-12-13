import React,{useState} from 'react';
import {sourceRoles,langs,grants,isText,volumeName,cleanRange,resetGrants,changeRange,originalRange,rangeSummary,versionRef,workRef} from './sourceAssignments.mjs';

export function Sections({sections,value,onChange,label}){
 return <label>{label}<select aria-label={label} value={value} onChange={e=>onChange(e.target.value)}>
  {sections.map((c,i)=><option key={c.id} value={c.id}>{i+1} · {c.title}{c.placeholder?'（待補圖）':''}</option>)}
 </select></label>;
}
function VolumeFields({a,set}){
 return <>
  <label>卷別<select aria-label="卷別" value={a.kind} onChange={e=>set({kind:e.target.value})}>
   <option value="main">正篇</option><option value="extra">外傳／短篇</option>
  </select></label>
  <label>卷次<input aria-label="卷次" type="number" min="1" max="10000" value={a.volume||''}
   onChange={e=>set({volume:Number(e.target.value)})}/></label>
 </>;
}
function PermissionFields({a,set,disabled=false}){
 return <div className="src-flags">{Object.entries(grants).map(([k,label])=><label key={k}>
  <input type="checkbox" aria-label={label} disabled={disabled} checked={a[k]} onChange={e=>set({[k]:e.target.checked})}/>{label}</label>)}</div>;
}
export function WorkEditor({item,save,cancel,dirty}){
 const [draft,setDraft]=useState({volume:item.volume,kind:item.kind,edition:item.edition});
 const patch=p=>{dirty();setDraft(old=>({...old,...p}));};
 return <section className="src-panel">
  <h2>標記工作版本</h2><p>{item.title}</p>
  <p>供比對版本及揭露位置使用。更新後，原有的配對和揭露設定需重新核對。現有章節、譯稿與工作進度會保留。</p>
  <div className="src-fields"><label>版本名稱<input aria-label="版本名稱" maxLength={80} value={draft.edition} onChange={e=>patch({edition:e.target.value})}/></label>
   <VolumeFields a={draft} set={patch}/></div>
  <div className="workshop-actions"><button className="primary" disabled={!draft.edition.trim()||!draft.volume}
   onClick={()=>save('edition',{...workRef(item),...draft})}>儲存工作版本</button><button onClick={cancel}>取消</button></div>
 </section>;
}

export default function SourceEditor({draft,save,cancel,dirty}){
 const {record,staged,replacement,fresh}=draft;
 const initial=record.areas.map(cleanRange);
 const [areas,setAreas]=useState(initial);
 const [edition,setEdition]=useState(record.edition||replacement?.edition||'');
 const [title,setTitle]=useState(draft.title||'');
 const [extras,setExtras]=useState(false);
 const {sections}=record;
 const stats=rangeSummary(sections,areas);
 const editing=!staged;
 const isChanged=a=>!!replacement||(editing&&(edition.trim()!==record.edition||!originalRange(initial,a)));
 const canGrant=a=>isText(a)&&!isChanged(a);
 const stop=!areas.length||stats.warnings.length||!edition.trim()||(fresh&&!title.trim());
 function update(next){dirty();setAreas(next);}
 function patch(i,data){update(areas.map((a,j)=>i===j?changeRange(a,data):a));}
 function add(){
  const first=stats.unassigned[0]||sections[0];
  if(!first)return;
  const a=areas.at(-1)||initial[0];
  const role=stats.unassigned.length?(a?.role||'reference'):'images';
  let last=sections.at(-1);
  if(stats.unassigned.length){
   const start=sections.indexOf(first);
   last=first;
   for(const [n,row] of stats.unassigned.entries()){if(sections[start+n]!==row)break;last=row;}
  }
  update([...areas,resetGrants({role,volume:a?.volume||1,kind:a?.kind||'main',language:a?.language||record.language,
   first:first.id,last:last.id})]);
 }
 function split(i){
  const row=areas[i],j=sections.findIndex(s=>s.id===row.first);
  if(j<0||row.first===row.last)return;
  // Keep both ranges disjoint. Start the next one at the next visible chapter.
  const second=resetGrants({...row,volume:row.volume+1,first:sections[j+1].id});
  update([...areas.slice(0,i),resetGrants({...row,last:row.first}),second,...areas.slice(i+1)]);
 }
 function submit(){
  const data={edition:edition.trim(),areas:areas.map(cleanRange)};
  if(editing)return save('edit',{...versionRef(record),...data});
  return save('add',{batch:staged.batch,entry:record.asset,snapshot:record.snapshot,...data,
    ...(staged.settings?{settings:staged.settings}:{}),...(fresh?{title:title.trim()}:{}),
    ...(replacement?versionRef(replacement):{})});
 }
 const modifiable=areas.filter(canGrant);
 return <section className="src-panel src-editor">
  <h2>{replacement?'替換來源檔案':editing?'編輯來源':'核對來源'}</h2>
  <p className="src-file">{record.filename} · {sections.length} 節</p>
  {replacement&&<p className="src-warning">原有檔案與工作稿會保留。請重新核對分卷，再授予新版本權限。</p>}
  {editing&&<p className="src-muted">修改後建立新修訂，舊配對與揭露位置需重新核對。已建立的工作與人工定案不會變動。</p>}
  <div className="src-fields">
   {fresh&&<label>系列名稱<input aria-label="系列名稱" value={title} maxLength={300} onChange={e=>{dirty();setTitle(e.target.value);}}/></label>}
   <label>版本名稱<input aria-label="版本名稱" value={edition} maxLength={80} placeholder="例如 文庫版、Web 版、臺版初版"
     onChange={e=>{const label=e.target.value;dirty();setEdition(label);if(editing&&label.trim()!==record.edition)setAreas(areas.map(resetGrants));}}/></label>
   {!editing&&<div className="src-presets">{['文庫版','Web 版','中文譯本'].map(s=><button key={s} onClick={()=>{dirty();setEdition(s);}}>{s}</button>)}</div>}
  </div>
  <div className="src-bar"><h3>分卷與用途</h3><span>{stats.used}／{sections.length} 節已分配{stats.pictures>0&&' · 待補圖 '+stats.pictures+' 節'}</span></div>
  <p>可指定多段範圍。中文對照本、日文原稿和圖片不建立翻譯工作。正文需儲存後另外建立工作。</p>
  {stats.unassigned.length>0&&<details className="src-note"><summary>未分配 {stats.unassigned.length} 節，保留在原檔</summary>
    <ul>{stats.unassigned.map(c=><li key={c.id}>{c.title}</li>)}</ul></details>}
  {areas.some(isText)&&<div className="src-note">
    <p>權限預設關閉。本機讀取供你檢視段落及日後提取。信任來源仍須另外核准用語。外送包含原文及衍生資料，實際使用還需要引用授權與有效揭露位置。</p>
    {modifiable.length>1&&<details><summary>批次設定 {modifiable.length} 個文字參考範圍的權限</summary>
     <p>只套用到本檔可編輯的中文對照本及日文原稿。已變更範圍請先儲存。</p>
     <div className="src-presets"><button onClick={()=>update(areas.map(a=>canGrant(a)?{...a,read:true}:a))}>全部允許本機讀取</button>
      <button onClick={()=>update(areas.map(a=>canGrant(a)?resetGrants(a):a))}>全部關閉權限</button></div>
    </details>}
   </div>}
  {areas.length>2&&<nav aria-label="快速前往來源範圍" className="src-presets src-jumps">
   {areas.map((a,i)=><button key={i} className={stats.rows[i].problem?'src-warning':''} title={sourceRoles[a.role]}
    onClick={()=>{const row=document.getElementById('source-range-'+i);row?.scrollIntoView({block:'center'});row?.focus({preventScroll:true});}}>
    {volumeName(a)}{stats.rows[i].problem?' · 待核對':''}</button>)}
  </nav>}
  <div className="src-ranges">{areas.map((a,i)=>{
   const meta=stats.rows[i];
   return <section key={i} id={'source-range-'+i} tabIndex={-1} className="src-range" aria-label={'來源範圍 '+(i+1)}>
    <div className="src-bar"><b>範圍 {i+1}　{meta.count} 節{meta.images>0&&' · '+meta.images+' 處圖片'}{meta.missing>0&&' · 待補圖 '+meta.missing+' 節'}</b>
     <div className="src-presets">{meta.count>1&&<button disabled={areas.length>=512} onClick={()=>split(i)}>分出首節</button>}
      {meta.images>0&&a.role!=='images'&&areas.length<512&&
       !areas.some(b=>b.role==='images'&&b.first===a.first&&b.last===a.last)&&
       <button onClick={()=>update([...areas.slice(0,i+1),changeRange(a,{role:'images'}),...areas.slice(i+1)])}>兼作圖源</button>}
      {areas.length>1&&<button onClick={()=>update(areas.filter((_,j)=>j!==i))}>移除此範圍</button>}</div></div>
    <div className="src-fields src-row"><VolumeFields a={a} set={v=>patch(i,v)}/>
     <label>用途<select aria-label="用途" value={a.role} onChange={e=>patch(i,{role:e.target.value})}>
      {Object.entries(sourceRoles).map(([k,v])=><option value={k} key={k}>{v}</option>)}</select></label>
     <label>語言<select aria-label="語言" disabled={a.role==='original'} value={a.language} onChange={e=>patch(i,{language:e.target.value})}>
      {Object.entries(langs).filter(([k])=>a.role!=='reference'||['zh-Hans','zh-Hant'].includes(k)||k===a.language).map(([k,v])=><option value={k} key={k}>{v}</option>)}</select></label>
    </div>
    <div className="src-fields src-bounds"><Sections sections={sections} value={a.first} label="起始章節" onChange={v=>patch(i,{first:v})}/>
     <Sections sections={sections} value={a.last} label="結束章節" onChange={v=>patch(i,{last:v})}/></div>
    {meta.problem&&<p className="src-warning">{meta.problem}</p>}
    {isText(a)&&<><PermissionFields a={a} disabled={isChanged(a)} set={v=>patch(i,v)}/>
      {isChanged(a)&&<small>版本或範圍已改變。儲存後再編輯以重新授權。</small>}
      {a.send&&<small className="src-warning">此範圍已勾選外送。目前只登錄權限，沒有送出資料。</small>}</>}
   </section>;
  })}</div>
  <div className="workshop-actions"><button disabled={!sections.length||areas.length>=512} onClick={add}>新增範圍</button>
   <button aria-expanded={extras} onClick={()=>setExtras(!extras)}>查看全部章節</button></div>
  {extras&&<ol className="src-scroll">{sections.map(s=><li key={s.id}>{s.title} · {s.blocks} 段{s.placeholder&&' · 待補圖'}{s.images>0&&' · '+s.images+' 處圖片'}</li>)}</ol>}
  <div className="src-sticky">
   <div><strong>{stop?stats.warnings[0]||(!edition.trim()?'請填寫版本名稱':'請核對系列名稱或範圍'):'共 '+areas.length+' 個範圍 · 允許本機讀取 '+stats.readable+' 個'}</strong>
    <small>只儲存來源，現在不會呼叫模型。</small></div>
   <button onClick={cancel}>取消</button><button className="primary" disabled={!!stop} onClick={submit}>{editing?'儲存變更':replacement?'儲存新版本':'儲存來源'}</button>
  </div>
 </section>;
}
