import React,{useEffect,useState} from 'react';
import {presetFor} from './modelProfiles.mjs';
import {ProfileEditor} from './ProfileSettings.jsx';
import {scopeOptions,workOptions,langs} from './sourceAssignments.mjs';
import {Choice,Loading,Pages,useResource} from './SourceShared.jsx';
import {pin} from './parallelGroups.mjs';

const active=s=>['queued','running','sent'].includes(s);
const seconds=n=>n==null?'未知':(n/1000).toFixed(2)+' 秒';
export const directionName={'zh-only':'中文單語','ja-index':'日文表記索引','ja-zh':'日中對照','zh-zh':'中文對照'};
const describe=job=>job.state==='completed'?'已完成':active(job.state)?'處理中':job.state==='unknown'?'結果不明':job.state==='cancelled'?'已取消':'未完成';

function Record({job,open,cancel}){
 const m=job.metrics;
 return <div className="src-note" role="status">
  <div className="src-bar"><strong>{describe(job)} · {job.message}</strong>
   {active(job.state)&&<button onClick={cancel}>取消提取</button>}
   {job.state==='completed'&&<button className="primary" onClick={()=>open(job.id)}>核對本次候選</button>}
  </div>
  <small>呼叫 {m.calls??0} 次 · {m.service_reused?'重用本機服務':'準備模型'} {seconds(m.load_ms)} · 推論 {seconds(m.inference_ms)} · 總計 {seconds(m.wall_ms)}
   {m.usage?.known?' · 輸入 '+m.usage.input_tokens+' ／ 輸出 '+m.usage.output_tokens+' Token':' · Token 未回報'}</small>
 </div>;
}

function Scene({api,base,spec,profile,job,setJob,fail,open,refresh,restore,sections}){
 const [offset,page]=useState(restore?.offset||0),[picks,select]=useState(restore?.located||[]);
 const selected=picks.map(o=>o.id);
 const [plan,show]=useState(null),[busy,wait]=useState(false);
 const route=base+'/reference/';
 const pageState=useResource(api,route+'page',{scope:spec,offset});
 const rows=pageState.value;
 const sig=JSON.stringify([spec,profile,selected]);
 const prepared=plan?.key===sig?plan:null;
 const previous=prepared?.previous;
 const rowBody={scope:spec,selected,profile};
 const disabled=busy||active(job?.state);
 async function preview(){
  wait(true);show(null);
  try{const data=await api(route+'preview',rowBody);show({...data,key:sig,request_key:crypto.randomUUID()});}
  catch(e){fail(e);}finally{wait(false);}
 }
 async function start(){
  if(previous?.state==='unknown'&&!confirm('上次已送出且結果不明，這會重新呼叫一次本機模型。仍要重試？'))return;
  wait(true);
  try{
   const result=await api(route+'start',{...rowBody,signature:prepared.signature,request_key:prepared.request_key,
    confirmed:true,retry:previous?.state==='unknown'?previous.id:undefined});
   setJob(result);show(null);refresh();
  }catch(e){fail(e);}finally{wait(false);}
 }
 if(!rows)return <Loading state={pageState}/>;
 return <>
  <div className="src-bar"><span className="src-badge">{directionName[rows.direction]} · {rows.languages.map(l=>langs[l]).join(' ↔ ')}</span>
   <small>已選 {selected.length} 組 · 每次最多 8 組，合計 3,600 字</small>
  </div>
  {rows.meta.some(m=>!m.trusted)&&<p className="src-warning">目前可建立候選。若要核准，請先在來源檔案確認信任，再以新修訂提取。</p>}
  <p>請勾選同一場景的連續段落。只會送出勾選的文字，略過的段落不會用來補足上下文。</p>
  <Batch key={JSON.stringify([spec,profile])} {...{api,route,spec,profile,disabled,fail,refresh,open,sections}}/>
  <div className="reference-scroll">
   {rows.items.map((row,i)=><label key={row.id} className="reference-row">
    <input type="checkbox" aria-label={'選取第 '+row.number+' 段'} checked={selected.includes(row.id)}
     disabled={disabled||selected.length>=8&&!selected.includes(row.id)}
     onChange={e=>{const next=picks.filter(o=>o.id!==row.id);
       if(e.target.checked)next.push({id:row.id,index:offset+i});
       select(next.sort((a,b)=>a.index-b.index));show(null);}}/>
    <small>¶ {row.number}{row.break_before?<b className="src-warning"> · 新場景</b>:row.possible_shift?<b className="src-warning"> · 可能轉場</b>:null}</small><span>{row.target.map((t,i)=><span key={i}>{t}</span>)}</span>
    {!!row.other.length&&<span>{row.other.map((t,i)=><span key={i}>{t}</span>)}</span>}
   </label>)}
  </div>
  <div className="src-bar">
   <Pages count={rows.total} size={30} offset={offset} change={page}/>
   <div className="src-presets"><button disabled={!selected.length||disabled} onClick={()=>{select([]);show(null);}}>清除選取</button>
    <button className="primary" disabled={!selected.length||disabled} onClick={preview}>預覽提取內容</button></div>
  </div>
  {prepared&&<div className="src-note">
   <h3>送出前核對</h3><p>本機 Qwen4 · {profile.base_url} · {selected.length} 組，共 {prepared.chars} 字 · 不外送</p>
   {prepared.warnings?.map((warning,i)=><p role="alert" className="src-warning" key={i}>{warning}</p>)}
   {JSON.parse(prepared.messages[1].content).map(x=><div key={x.row} className="src-rule">
     <p>{x.target.join('\n')}</p>{!!x.other.length&&<p>{x.other.join('\n')}</p>}
   </div>)}
   <details><summary>查看模型指示</summary><p>{prepared.messages[0].content}</p></details>
   {previous?.state==='completed'?<div className="src-bar"><span>同版本、同範圍已完成，不會重新呼叫。</span>
    <button onClick={()=>open(previous.id)}>查看已提取候選</button></div>:
    <button className="primary" disabled={disabled} onClick={start}>{previous?.state==='unknown'?'上次結果不明，確認重新送出':'交給本機 Qwen4 提取'}</button>}
  </div>}
 </>;
}

function Batch({api,route,spec,profile,disabled,fail,refresh,open,sections}){
 const [plan,show]=useState(null),[busy,setBusy]=useState(false),[message,say]=useState('');
 const [end,setEnd]=useState(spec.section);
 const choices=sections.slice(Math.max(0,sections.findIndex(s=>s.id===spec.section)));
 const stop=React.useRef(false),alive=React.useRef(true);
 React.useEffect(()=>{alive.current=true;return ()=>{alive.current=false;stop.current=true;};},[]);
 const load=async()=>{
  const scopes=spec.alignment?[spec]:choices.slice(0,1+choices.findIndex(s=>s.id===end)).map(s=>({...spec,section:s.id}));
  if(!scopes.length)throw Error('範圍已變更，請重新選擇章節');
  const data={total:0,groups:[],meta:[]};
  for(const scope of scopes){
   if(!alive.current)return;
   const section=await api(route+'batches',{scope,profile});
   data.total+=section.total;
   data.meta.push(...section.meta);
   data.groups.push(...section.groups.map(g=>({...g,scope,title:section.meta[0].chapter})));
  }
  if(alive.current)show(data);
  return data;
 };
 async function run(start){
  if(busy||disabled)return;
  stop.current=false;setBusy(true);say('');
  try{
   if(!start){await load();return;}
   const list=plan.groups.filter(g=>g.state==='ready');
   for(const [i,g] of list.entries()){
    if(stop.current)break;
    say('第 '+(i+1)+'／'+list.length+' 批 · 等待本機回執');
    let job=await api(route+'start',{scope:g.scope,profile,selected:g.selected,signature:g.signature,
      confirmed:true,request_key:crypto.randomUUID()});
    while(active(job.state)&&alive.current){
     await new Promise(resolve=>setTimeout(resolve,850));
     if(!alive.current)return;
     job=await api(route+'runs',{id:job.id});
    }
    if(!alive.current)return;
    if(job.state!=='completed'){stop.current=true;say(job.message);break;}
    say(stop.current?'已暫停，重新預覽即可接續':'已保存 '+(i+1)+'／'+list.length+' 批');
   }
   if(alive.current){refresh();await load();}
  }catch(e){if(alive.current){show(null);fail(e);}}
  finally{if(alive.current)setBusy(false);}
 }
 const counts=plan?.groups.reduce((m,g)=>{m[g.state]=(m[g.state]||0)+g.selected.length;return m;},{});
 return <details className="src-note">
  <summary>分批提取 · 預覽與接續</summary>
  <p>從目前章節開始，對照本只含本章已確認配對。這裡不使用下方手動勾選。只建立候選，不核准或改稿。離開此頁會在本批後停止。</p>
  {choices.length>1&&<Choice label="提取到哪一章" disabled={busy} value={end} change={v=>{setEnd(v);show(null);say('');}} items={choices.map(s=>({key:s.id,title:s.title}))}/>}
  <button disabled={disabled||busy} onClick={()=>run(false)}>檢查分批範圍</button>
  {plan&&<>
   <details><summary>來源與授權 · 只在本機提取</summary>{plan.meta.map((m,i)=><p key={i}>{m.volume} 卷 · {m.chapter} · {m.trusted?'已信任':'待核對'} · {m.cite?'允許引用':'未授權引用'} · {m.send?'允許外送':'不可外送'}</p>)}</details>
   <p>共 {plan.total} 組 · 已檢視 {counts.completed||0} · 待提取 {counts.ready||0} · 待查或處理中 {plan.total-(counts.completed||0)-(counts.ready||0)}</p>
   <div className="reference-scroll">{plan.groups.map((g,i)=><div className="src-bar" key={i}>
    <small>{g.title}</small>
    <span>第 {g.first}～{g.first+g.selected.length-1} 組 · {g.reason||({ready:g.chars+' 字，待提取',completed:'已保存',limit:'候選達上限，需檢查',unknown:'結果未知，不重送',failed:'失敗，請手動檢查',cancelled:'已取消，請手動檢查'}[g.state]||'處理中')}</span>
    {g.metrics?.candidates!=null&&<span>{g.metrics.candidates} 項候選 · {g.metrics.unsupported} 項待補證</span>}
    {['limit','completed'].includes(g.state)&&<button disabled={busy} onClick={()=>open(g.id)}>查看候選</button>}
   </div>)}</div>
   {busy?<button onClick={()=>{stop.current=true;say('本批保存後暫停');}}>本批後暫停</button>:
    <button disabled={disabled||!counts.ready} onClick={()=>run(true)}>用本機 Qwen4 提取待處理的 {counts.ready||0} 組</button>}
  </>}
  <p role="status">{message}</p>
 </details>;
}


export default function ReferenceExtract({api,base,data,open,initial,refresh,fail}){
 const singles=scopeOptions(data).filter(x=>x.area.read&&['original','reference'].includes(x.area.role));
 const plans=data.rules.filter(r=>r.kind==='pair'&&r.valid).flatMap(r=>(r.alignments||[]).filter(x=>x.confirmed>0).map(x=>{
  const find=(ref,key)=>[...singles,...workOptions(data)].find(y=>ref.book?ref.book===y.key:ref.source+ref.area===y.key)?.sections.find(s=>s.id===key)?.title;
  return {key:x.id,title:[directionName[r.direction],find(r.origin,x.left),find(r.target,x.right),x.confirmed+' 組已確認'].join(' · '),doc:x};
 }));
 const [key,choose]=useState(initial?.id||singles[0]?.key||plans[0]?.key||'');
 const [chapter,change]=useState(''),[profiles,setProfiles]=useState({reference:presetFor('reference')});
 const [restore,resume]=useState(null);
 const [job,setJob]=useState(null),[revision,reload]=useState(0);
 const endpoint=base+'/reference/runs',running=active(job?.state);
 const logs=useResource(api,endpoint,{},revision);
 const option=[...singles,...plans].find(x=>x.key===key);
 const sections=option?.sections?.filter(s=>s.blocks&&!s.placeholder&&!['publication','contents','illustration'].includes(s.role))||[];
 const selected=chapter||sections[0]?.id;
 const spec=option?.doc?{alignment:pin(option.doc)}:selected?{...option.ref,section:selected}:null;
 useEffect(()=>{
  const pending=logs.value?.items.find(r=>active(r.state));
  if(!job&&pending)setJob(pending);
 },[logs.value]);
 useEffect(()=>{
  if(!running)return;
  let live=true,timer;
  async function poll(){
   try{
    const r=await api(endpoint,{id:job.id});
    if(!live)return;
    setJob(r);
    if(!active(r.state)){reload(x=>x+1);refresh();return;}
   }catch(e){if(live)fail(e);}
   if(live)timer=setTimeout(poll,900);
  }
  timer=setTimeout(poll,400);
  return ()=>{live=false;clearTimeout(timer);};
 },[running,job?.id]);
 async function recover(row){
  try{
   const k=row.scope.alignment?.id||row.scope.source+row.scope.area;
   const location=await api(base+'/reference/page',{scope:row.scope,locate:row.selected});
   choose(k);change(row.scope.section||'');
   setProfiles({reference:{...presetFor('reference'),...row.profile,api_key:''}});
   resume({offset:location.offset,located:location.located,key:crypto.randomUUID()});
   setJob(row);
  }catch(e){fail(e);}
 }
 async function inherit(book){
  if(!book)return;
  try{
   const p=(await api('/books/'+book+'/session/setup')).data?.profiles?.reference;
   if(!p)throw Error('這份工作尚無提取設定。');
   setProfiles({reference:{...presetFor('reference'),...p,api_key:''}});
  }catch(e){fail(e);}
 }
 return <>
  <section className="src-panel">
   <h2>從對照本提取</h2>
   <p>只有中文可先整理人物和術語。加入日文後，再選已確認的對齊群組。提取只會建立候選。</p>
   <div className="src-fields src-bounds">
    <Choice label="提取來源" disabled={running} value={key} change={v=>{choose(v);change('');resume(null);}}
     items={[...singles.map(o=>({...o,title:'單語 · '+o.title})),...plans]} empty="選擇可讀來源或已對齊的章節"/>
    {sections.length>0&&<Choice label="提取章節" disabled={running} value={selected} change={v=>{change(v);resume(null);}} items={sections.map(s=>({key:s.id,title:s.title}))}/>}
   </div>
   {!singles.length&&!plans.length&&<p className="src-warning">請先到來源檔案允許本機讀取，或至配對範圍核對段落。</p>}
   <details>
    <summary>本機 Qwen4 · 提取設定與推理測試</summary>
    <fieldset disabled={running} className="src-shell">
     {data.works.length>0&&<Choice label="沿用工作設定" empty="選擇要讀取的工作" value="" change={inherit} items={workOptions(data)}/>}
     <ProfileEditor profiles={profiles} setProfiles={setProfiles} referenceOnly/>
    </fieldset>
   </details>
   {job&&<Record {...{job,open}} cancel={()=>api(endpoint,{id:job.id,cancel:true}).then(setJob).catch(fail)}/>}
   {spec&&<Scene key={JSON.stringify([spec,restore?.key])} restore={restore} {...{api,base,spec,sections,job,setJob,fail,open,refresh:()=>reload(v=>v+1)}} profile={profiles.reference}/>}
  </section>
  {!!logs.value?.items.length&&<section className="src-panel"><h3>最近提取紀錄</h3>
   {logs.value.items.map(r=><div key={r.id} className="src-work"><div>
    <strong>{new Date(r.created*1000).toLocaleString('zh-TW')} · {r.scope.alignment?'對照':'單語'} · {r.selected.length} 組</strong>
    <p>{describe(r)} · {r.message}</p></div>
    {r.state==='completed'?<button onClick={()=>open(r.id)}>查看候選</button>:
     !active(r.state)&&<button disabled={running} onClick={()=>recover(r)}>載入原範圍與設定</button>}
   </div>)}
  </section>}
 </>;
}
