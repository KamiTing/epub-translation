import React,{useState,useEffect,useRef} from 'react';
import {createPortal} from 'react-dom';
import './volume.css';

export function useVolumes(book,api,version){
 const [plan,set]=useState(null),[error,fail]=useState(''),seq=useRef(0);
 const id=book?.id;
 const load=()=>{
  if(!id)return;
  const n=++seq.current;
  api('/books/'+id+'/volumes').then(v=>{if(n===seq.current){set(v);fail('');}}).catch(e=>{if(n===seq.current)fail(e.message);});
 };
 useEffect(()=>{load();return ()=>{seq.current++;};},[id,book?.chapters,version]);
 return {plan:plan?.book===id?plan:null,error,reload:load,
  preview:body=>api('/books/'+id+'/volumes/preview',body),
  guidance:body=>api('/books/'+id+'/volumes/guidance',body),
  save:async body=>{
  const v=await api('/books/'+id+'/volumes',body);
  seq.current++;set(v);fail('');
 }};
}

export default function Volumes({state,chapters,current,go}){
 const [edit,open]=useState(null),[notes,note]=useState(false);
 const {plan,error}=state;
 if(error&&!plan)return <button onClick={state.reload}>重新讀取分卷</button>;
 if(!plan?.anchors.length||plan.anchors.length!==chapters.length)return null;
 const selected=plan.volumes.find(v=>v.chapters.includes(current));
 return <div className="volume-nav">
  {plan.volumes.length>1&&<select aria-label="跳到卷首" value={selected?.at||''} onChange={e=>go(plan.volumes.find(v=>v.at===e.target.value).chapters[0])}>
   <option disabled value="">選擇卷次</option>
   {plan.volumes.map(v=><option key={v.at} value={v.at}>{v.title} · {v.chapters.length} 章</option>)}
  </select>}
  <button onClick={()=>open(plan)}>{plan.suggestions.length?'分卷建議 · '+plan.suggestions.length:plan.stale?'分卷需確認':'管理分卷'}</button>
  <button onClick={()=>note(true)}>卷內設定</button>
  {notes&&<Guidance plan={plan} state={state} chapters={chapters} selected={selected} close={()=>note(false)}/>}
  {edit&&<Editor initial={edit} chapters={chapters} state={state} close={()=>open(null)}/>}
 </div>;
}

function Shell({title,busy,error,close,footer,children}){
 const ref=useRef(null);
 useEffect(()=>{const el=ref.current;el.showModal();return()=>el.close();},[]);
 return createPortal(<dialog className="volume-modal" ref={ref} aria-label={title}
  onCancel={e=>{e.preventDefault();if(!busy)close();}}>
  <header><h2>{title}</h2><button onClick={close} disabled={busy}>取消</button></header>
  <div className="volume-body">{children}</div>
  {error&&<p role="alert">{error}</p>}
  <footer>{footer}</footer>
 </dialog>,document.body);
}

function Guidance({plan,state,chapters,selected,close}){
 const [records,set]=useState(null),[id,pick]=useState(selected?.id||plan.volumes[0].id);
 const [error,fail]=useState(''),[busy,wait]=useState(false);
 useEffect(()=>{
  let live=true;state.guidance().then(v=>{if(live)set(v);}).catch(e=>{if(live)fail(e.message);});
  return()=>{live=false;};
 },[]);
 const volume=plan.volumes.find(v=>v.id===id);
 const data=records?.items.find(item=>item.volume===id);
 function change(values){set(old=>({...old,items:old.items.map(v=>v.volume===id?{...v,...values}:v)}));}
 const valid=volume?.chapters.some(n=>plan.anchors[n]===data?.start);
 async function save(){
  wait(true);fail('');
  try{
   await state.guidance({volume:id,layout:records.revision,revision:data.revision,start:data.start,text:data.text,remote:data.remote});
   state.reload();close();
  }catch(e){fail(e.message);wait(false);}
 }
 return <Shell title="卷內設定" busy={busy} close={close} error={error} footer={
  <button className="primary" disabled={!valid||busy} onClick={save}>儲存本卷設定</button>}>
  <p>只提供給本卷指定章節的模型。系列共用的譯名與稱呼請到「來源與對照」核准。避免填寫後面才揭露的情節。</p>
  <label>卷次<select value={id} onChange={e=>pick(e.target.value)} disabled={busy}>{plan.volumes.map(v=><option key={v.id} value={v.id}>{v.title}</option>)}</select></label>
  {data&&volume&&<>
   <label>從哪一章生效<select value={valid?data.start:''} onChange={e=>change({start:e.target.value})}>
    {!valid&&<option disabled value="">請重新選擇起點</option>}
    {volume.chapters.map(n=><option key={n} value={plan.anchors[n]}>{n+1}　{chapters[n]?.title}</option>)}
   </select></label>
   <label>翻譯指引<textarea value={data.text} maxLength={800} rows={5} onChange={e=>change({text:e.target.value})}
    placeholder="例如本卷宮廷場景使用較正式的敬語。留空儲存可停用。"/></label>
   <label className="checkbox"><input type="checkbox" checked={data.remote} onChange={e=>change({remote:e.target.checked})}/>允許傳給 Codex、Antigravity 或其他遠端模型</label>
   <p>目前生效 {data.applies.length} 章。儲存後套用到{data.text.trim()&&valid?'本卷從指定章起的 '+(volume.chapters.length-volume.chapters.findIndex(n=>plan.anchors[n]===data.start))+' 章':' 0 章'}。移入的章節需再次儲存才會套用。人工定案不變。</p>
  </>}
 </Shell>;
}

function Editor({initial,chapters,state,close}){
 const {anchors,web,volumes,suggestions}=initial;
 const [rows,set]=useState(()=>volumes.map(({at,id,title,chapters})=>({id,title,chapters,automatic:!initial.custom&&['全卷','未分卷'].includes(title)})));
 const [busy,wait]=useState(false),[error,fail]=useState(''),[preview,show]=useState(null);
 const [cut,choose]=useState(''),[moving,move]=useState(''),[destination,to]=useState('');
 const name=i=>(i+1)+' · '+chapters[i]?.title;
 const owner=idx=>rows.findIndex(r=>r.chapters.includes(idx));
 const available=anchors.filter((_,n)=>rows.some(row=>row.chapters.indexOf(n)>0));
 const pending=suggestions.filter(s=>available.includes(s.at));
 function update(next){
  set(next);move('');to('');choose('');fail('');show(null);
 }
 function split(at){
  const n=anchors.indexOf(at),i=owner(n);
  if(!available.includes(at)||i<0)return;
  const row=rows[i],next=[...rows];
  next.splice(i,1,{...row,chapters:row.chapters.filter(c=>c<n)},
   {title:'',automatic:true,chapters:row.chapters.filter(c=>c>=n)});
  update(next.map((r,j)=>r.automatic?{...r,title:'第'+(j+1)+'卷'}:r));
 }
 function merge(i){
  const next=[...rows];
  next.splice(i-1,2,{...rows[i-1],chapters:[...rows[i-1].chapters,...rows[i].chapters].sort((a,b)=>a-b)});
  update(next);
 }
 function transfer(){
  const n=Number(moving),from=owner(n);
  if(moving===''||destination===''||from===Number(destination)||rows[from].chapters.length<=1)return;
  update(rows.map((v,i)=>i===from?{...v,chapters:v.chapters.filter(c=>c!==n)}:
   i===Number(destination)?{...v,chapters:[...v.chapters,n].sort((a,b)=>a-b)}:v));
 }
 async function inspect(changes){
  wait(true);fail('');
  const body={revision:initial.revision,...changes};
  try{const plan=await state.preview(body);show({body,plan});}
  catch(e){fail(e.message);state.reload();}
  finally{wait(false);}
 }
 async function apply(){
  wait(true);fail('');
  try{await state.save({...preview.body,preview_revision:preview.plan.preview_revision});close();}
  catch(e){fail(e.message);state.reload();wait(false);}
 }
 const footer=preview?<><button disabled={busy} onClick={()=>show(null)}>繼續編輯</button>
  <button className="primary" disabled={busy} onClick={apply}>儲存分卷</button></>:<>
   {initial.can_undo&&<button disabled={busy} onClick={()=>inspect({restore:true})}>還原上次變更</button>}
   {(initial.custom||initial.stale)&&<button disabled={busy} onClick={()=>inspect({starts:null})}>恢復來源分卷</button>}
   <button className="primary" disabled={busy||rows.some(r=>!r.title.trim())} onClick={()=>inspect({
    volumes:rows.map(({id,title,chapters})=>({id,title:title.trim(),chapters}))})}>預覽影響</button>
  </>;
 return <Shell title="分卷預覽" footer={footer} busy={busy} error={error} close={close}>
  {preview?<div className="volume-impact" role="status">
    <h3>{preview.body.restore?'還原上次分卷':'儲存後的目錄'}</h3>
    {preview.plan.volumes.map(v=><p key={v.id}><b>{v.title}</b> · {v.chapters.length} 章</p>)}
    <h3>移動 {preview.plan.changes.length} 章</h3>
    {preview.plan.changes.map(c=><p key={c.chapter}>{name(c.chapter)}　{c.before} → {c.after}</p>)}
    <p>需重查 {preview.plan.rules} 項授權範圍、{preview.plan.bindings} 筆引用及 {preview.plan.notes} 章的卷內設定。</p>
    <p>保留原文順序、譯稿、歷史與人工定案。儲存不會啟動翻譯，移卷後請在「來源與對照」核對受影響的位置。</p>
   </div>:<>
   <p>調整工作區的章節歸屬。翻譯、閱讀與劇情揭露仍以原書順序為準，移入的章節不會自動取得卷內設定。</p>
   {initial.stale&&<p role="alert">原書章節已改變，暫時依來源顯示。請重新確認分卷。</p>}
   {web&&<section><h3>長篇理解 · {initial.signals}／{chapters.length} 章有可用判斷</h3>
    <p>前章收尾且下章另起主線才建議分卷，缺少證據時不會額外呼叫模型。</p>
    {!pending.length&&<p>{suggestions.length?'建議已加入預覽。':'目前沒有符合條件的分界。'}</p>}
    {pending.map(s=><article key={s.at}><strong>從 {name(anchors.indexOf(s.at))} 開始新卷</strong>
      <details><summary>查看前後章摘要（含劇情）</summary><p>前章收尾　{s.closing}</p><p>下章開場　{s.opening}</p></details>
      <button onClick={()=>split(s.at)}>加入預覽</button></article>)}
   </section>}
   <h3>卷次與範圍 · 共 {rows.length} 卷</h3>
   {rows.map((r,i)=><article key={r.id||'new'+r.chapters[0]}>
     <div className="volume-line"><input aria-label={'卷名 '+(i+1)} maxLength={160} value={r.title}
      onChange={e=>set(rows.map(v=>v===r?{...r,title:e.target.value,automatic:false}:v))}/>
      <span>{r.chapters.length} 章</span>{i>0&&<button onClick={()=>merge(i)}>併入前卷</button>}</div>
     <details><summary>{name(r.chapters[0])}{r.chapters.length>1?' … '+name(r.chapters.at(-1)):''}</summary>
      {r.chapters.map(n=><p key={n}>{name(n)}</p>)}</details>
   </article>)}
   {!!available.length&&<div className="volume-line"><select aria-label="新卷起始章節" value={cut} onChange={e=>choose(e.target.value)}>
    <option value="">選擇新卷起始章節</option>
    {available.map(at=><option key={at} value={at}>{name(anchors.indexOf(at))}</option>)}
   </select><button disabled={!cut} onClick={()=>split(cut)}>從這章分卷</button></div>}
   {rows.length>1&&<><h3>跨卷移章</h3><div className="volume-line">
    <select aria-label="要移動的章節" value={moving} onChange={e=>{move(e.target.value);to('');}}>
     <option value="">選擇章節</option>
     {chapters.map(c=><option key={c.id} value={c.id} disabled={rows[owner(c.id)]?.chapters.length<=1}>{name(c.id)}</option>)}
    </select>
    <select aria-label="移到哪一卷" value={destination} disabled={moving===''} onChange={e=>to(e.target.value)}>
     <option value="">移入卷次</option>{rows.map((v,i)=><option key={i} disabled={i===owner(Number(moving))} value={i}>{v.title}</option>)}
    </select>
    <button disabled={destination===''||moving===''} onClick={transfer}>移動章節</button>
   </div><p>只剩一章的卷，請用「併入前卷」。</p></>}
  </>}
 </Shell>;
}
