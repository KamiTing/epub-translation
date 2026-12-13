import React,{useState} from 'react';
import {Point} from './SourceRules.jsx';
import {areaRef,scopeOptions,workOptions,volumeName} from './sourceAssignments.mjs';
import {Choice,Loading,useResource} from './SourceShared.jsx';
const labels={none:'尚未補入',front:'卷首',before:'段前',after:'段後',appendix:'附錄',hidden:'已暫藏'};

function Placement({api,base,result,from,to,index,choose,save,go}){
 const img=result.items[index],proposal=result.suggestion;
 const [mode,setMode]=useState(img.anchor?img.placement:proposal?'before':'');
 const [at,pick]=useState(null),[title,rename]=useState(to.title.slice(0,160)+' · 補圖版');
 const [accept,consent]=useState(false),[edition,setEdition]=useState('');
 const [applied,useProposal]=useState(false);
 const [decoded,setDecoded]=useState(null);
 const position=applied?proposal:null;
 const section=from.sections.find(s=>s.id===img.section);
 const need=mode==='before'||mode==='after';
 const initial=position||img.anchor;
 async function change(placement){
  const anchor=['before','after'].includes(placement)?{section:at.section,block:at.block}:null;
  const ok=await save('place',{origin:from.ref,target:to.ref,revision:img.revision,occurrence:img.occurrence,placement,anchor});
  if(ok)choose(index);
 }
 async function create(){
  const receipt=await save('illustrated',{target:to.ref,title,acknowledge_links:accept,placements:result.placements});
  if(receipt)setEdition(receipt.edition);
 }
 return <section className="src-panel">
  <div className="src-bar"><h3>第 {index+1}／{result.items.length} 處 · {section?.title}</h3>
   <div className="src-presets">
    <button disabled={!index} onClick={()=>choose(index-1)}>上一張</button>
    <select aria-label="選擇補圖位置" value={index} onChange={e=>choose(Number(e.target.value))}>
     {result.items.map((it,i)=><option key={it.occurrence} value={i}>{i+1} · {labels[it.placement]}</option>)}
    </select>
    <button disabled={index+1>=result.items.length} onClick={()=>choose(index+1)}>下一張</button>
   </div>
  </div>
  <div className="src-points">
   <div className="art-preview">
    <small>{img.cover?'封面':img.inline?'內文圖位':'獨立圖頁'} · {img.alt}{img.repeated>1?' · 同圖共 '+img.repeated+' 處':''}</small>
    {result.before.map((s,i)=><p key={i}>{s}</p>)}
    <img src={result.data_url} alt={img.alt||'來源插圖'} onLoad={()=>setDecoded(true)} onError={()=>setDecoded(false)}/>
    {decoded===false&&<p className="src-warning">無法顯示這張圖，請先檢查來源檔。仍可暫藏或撤回此圖位。</p>}
    {result.after.map((s,i)=><p key={i}>{s}</p>)}
    {!result.visible_text&&<small>此圖位沒有可用的相鄰正文。若要看前後文，請另指定相同區間為可本機讀取的對照本。</small>}
   </div>
   <div>
    <div className="src-bar"><h3>目的地</h3><span className="src-badge">{labels[img.placement]}</span></div>
    {proposal?<div className="src-note">
     <p>圖前與圖後各有一段已確認的唯一對照。建議放在「{result.sections.find(s=>s.id===proposal.section)?.title}」第 {proposal.number} 段前。</p>
     <button onClick={()=>{pick(null);useProposal(true);setMode('before');}} disabled={applied}>查看建議位置</button>
    </div>:<p>沒有唯一且相鄰的兩段對照，請自行選擇位置。</p>}
    <Choice label="放置方式" value={mode} change={v=>{setMode(v);if(!['before','after'].includes(v))pick(null);}}
     empty="選擇位置" items={['before','after','front','appendix'].map(key=>({key,title:labels[key]}))}/>
    {need&&<Point key={applied?'proposal':'manual'} {...{api,base}} choice={{...to,sections:result.sections}} label="補圖目標"
     initial={initial&&{section:initial.section,block:initial.block,paragraph:initial.number||1}} onPick={pick} paragraphOnly/>}
    <div className="src-presets art-operations">
     <button className="primary" disabled={!decoded||!mode||need&&!at} onClick={()=>change(mode)}>儲存圖位</button>
     {img.placement!=='hidden'?<button onClick={()=>change('hidden')}>暫藏這一處</button>:
       img.previous&&<button onClick={()=>change('restore')}>還原原位置</button>}
     {img.placement!=='none'&&<button onClick={()=>change('none')}>撤回補圖</button>}
    </div>
    <p><small>只調整這一次出現的位置。原檔、已儲存的譯文與舊成品都會保留。</small></p>
   </div>
  </div>
  <section className="src-note">
   <strong>這份目的地已有 {result.active} 處補圖</strong>
   {to.ref.book?<p>下次匯出工作稿或整理版時會一併加入。<button onClick={()=>go('/projects/'+to.ref.book+'/export')}>前往工作匯出</button></p>:<>
    <p>直接從所選對照範圍建立一份新的唯讀 EPUB，原書插圖照常保留。</p>
    <div className="src-fields"><label>成品名稱<input aria-label="成品名稱" value={title} onChange={e=>rename(e.target.value)}/></label>
     <button disabled={!title.trim()||decoded===false} onClick={create}>建立唯讀成品</button>
     {edition&&<button onClick={()=>go('/editions/'+edition+'/read')}>閱讀新成品</button>}
    </div>
    <details><summary>連結處理</summary>
     <label className="src-ack"><input type="checkbox" checked={accept} onChange={e=>consent(e.target.checked)}/>即使部分連結無法保留，仍同意建立此範圍的成品</label>
    </details>
   </>}
  </section>
 </section>;
}

export default function SeriesArtwork({api,base,data,save,go}){
 const images=data.sources.flatMap(s=>s.enabled?s.areas.filter(a=>a.role==='images').map(a=>({
  key:s.source+a.id,title:volumeName(a)+' · '+s.filename,ref:areaRef(s,a),sections:s.sections})):[]);
 const [src,select]=useState(''),[destination,target]=useState(''),[index,page]=useState(0),[version,tick]=useState(0);
 const from=images.find(r=>r.key===src)||images[0];
 const targets=[...scopeOptions(data).filter(x=>x.area.role==='reference'&&x.area.read&&x.ref.source!==from?.ref.source),...workOptions(data)];
 const to=targets.find(r=>r.key===destination);
 function choose(i){page(i);tick(v=>v+1);}
 const state=useResource(api,base+'/artwork',from&&to?{origin:from.ref,target:to.ref,index}:null,version);
 return <>
  <section className="src-panel">
   <h2>跨版補圖</h2>
   <p>先選圖源，再指定要補圖的卷或工作。圖片只在本機處理，不交給模型。</p>
   {!from||!targets.length?<p className="src-warning">請先加入「圖片來源」，再加入可本機讀取的中文對照本或建立翻譯工作。</p>:
    <div className="src-fields src-bounds">
     <Choice label="圖片來源" items={images} value={from.key} change={v=>{select(v);target('');page(0);}}/>
     <Choice label="補圖到" items={targets} value={destination} change={v=>{target(v);page(0);}} empty="選擇卷次與版本"/>
    </div>}
  </section>
  {from&&to&&(state.value?<Placement key={from.key+to.key+'-'+version} result={state.value} {...{from,to,index,choose,save,go,api,base}}/>:<Loading state={state}/>)}
 </>;
}
