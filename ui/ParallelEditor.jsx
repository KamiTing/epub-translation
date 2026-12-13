import React,{useEffect,useRef,useState} from 'react';
import {both,exact,pin,revise,serialize} from './parallelGroups.mjs';
import {Choice,Loading,Pages,useResource} from './SourceShared.jsx';

const stateName={confirmed:'已確認',pending:'待核對',skipped:'略過'};
const disputed=g=>g.conflict&&g.state==='confirmed';
const size=12;
function Group({g,n,rows,edit,total}){
 const [to,set]=useState('');
 return <section className={'align-group '+(disputed(g)?'conflict':g.state)} aria-label={'第 '+(n+1)+' 組'}>
  <div className="src-bar"><strong>第 {n+1} 組 · {g.left.length} 對 {g.right.length}</strong>
   <small>{g.reason}　{disputed(g)?<b className="src-warning">重複配對，已暫停引用</b>:<b>{stateName[g.state]}</b>}</small>
  </div>
  <div className="align-text">{['left','right'].map(side=><div key={side}>
   {g[side].length?g[side].map(k=><p key={k}><small>¶ {rows[side].get(k).number}</small> {rows[side].get(k).text}</p>):<p className="src-warning">此側缺段</p>}
  </div>)}</div>
  <div className="src-presets">
   {g.state!=='confirmed'&&both(g)&&<button onClick={()=>edit(n,'confirmed')}>確認配對</button>}
   {g.state!=='pending'&&<button onClick={()=>edit(n,'pending')}>{g.state==='skipped'?'取消略過':'解除確認'}</button>}
   {g.state!=='skipped'&&<button onClick={()=>edit(n,'skipped')}>略過</button>}
   {n+1<total&&<button onClick={()=>edit(n,'merge')}>與下一組合併</button>}
   {Math.max(g.left.length,g.right.length)>1&&<button onClick={()=>edit(n,'split')}>拆成單段</button>}
   <details className="align-more"><summary>調整對應</summary>
    <div className="src-presets">
     {both(g)&&<button onClick={()=>edit(n,'separate')}>左右分開</button>}
     <label>與第 <input type="number" value={to} min={1} max={total} onChange={e=>set(e.target.value)}/> 組</label>
     <button disabled={!to} onClick={()=>{edit(n,'exchange',Number(to)-1);set('');}}>交換右欄</button>
    </div>
   </details>
  </div>
 </section>;
}

function Pairs({value,dirty,save,params,refresh,clean,extract}){
 const [groups,set]=useState(value.groups),[undo,history]=useState([]),[offset,page]=useState(0);
 const [filter,filterBy]=useState('all'),[error,warn]=useState(''),[query,search]=useState('');
 const head=useRef(null);
 const changed=groups!==value.groups;
 const timing=useRef({last:performance.now(),total:0});
 function activity(){
  const now=performance.now(),timer=timing.current;
  if(!document.hidden&&timer.last!=null&&now-timer.last<60000)timer.total+=now-timer.last;
  timer.last=document.hidden?null:now;
 }
 useEffect(()=>{
  const reset=()=>{timing.current.last=null;};
  document.addEventListener('visibilitychange',reset);window.addEventListener('blur',reset);
  return ()=>{document.removeEventListener('visibilitychange',reset);window.removeEventListener('blur',reset);};
 },[]);
 const rows={left:new Map(value.left.map(b=>[b.id,b])),right:new Map(value.right.map(b=>[b.id,b]))};
 function apply(next){history(h=>[...h.slice(-19),groups]);set(next);dirty();warn('');}
 function edit(n,action,to){
  try{apply(revise(groups,n,action,to));}catch(e){warn(e.message);}
 }
 const visible=groups.map((g,n)=>({g,n})).filter(({g})=>
   (filter==='all'||(disputed(g)?filter==='conflict':filter===g.state)||filter==='gaps'&&!both(g)||filter==='split'&&Math.max(g.left.length,g.right.length)>1)
   &&(!query||['left','right'].some(k=>g[k].some(id=>rows[k].get(id).text.includes(query)))));
 const shown=Math.min(offset,Math.max(0,Math.floor((visible.length-1)/size)*size));
 const conflicts=groups.filter(disputed).length;
 const confirmed=groups.filter(g=>g.state==='confirmed'&&!disputed(g)).length,missing=groups.filter(g=>!both(g)).length;
 const exacts=groups.filter(exact).length;
 async function commit(){
  const saved=await save('align',{...params,revision:value.revision,snapshot:value.snapshot,groups:serialize(groups),active_ms:Math.min(86400000,Math.round(timing.current.total))});
  if(saved){history([]);clean();refresh();}
 }
 return <div ref={head} onClickCapture={activity} onKeyDownCapture={activity} onWheelCapture={activity} className="src-panel">
  <div className="src-bar"><h3>核對段落</h3>
   <span>已確認 {confirmed} 組 · 待核對 {groups.filter(g=>g.state==='pending').length} 組 · 缺段 {missing} 組</span></div>
  {!!conflicts&&<div role="alert" className="src-warning">
   {conflicts} 組段落也在其他章節組合中確認。到「已儲存的章節組合」比對兩邊，在不保留的一邊按「解除確認」再儲存。衝突解除後，保留的配對會恢復引用。
   <button onClick={()=>{filterBy('conflict');search('');page(0);}}>只看重複配對</button>
  </div>}
  {value.active_ms>0&&<small title="只記錄本頁有互動的時間，離開視窗或兩次操作相隔一分鐘以上不計入。">已儲存的核對時間約 {(value.active_ms/1000).toFixed(1)} 秒</small>}
  <div className="src-fields">
   <Choice label="顯示群組" value={filter} items={Object.entries({all:'全部',...stateName,conflict:'重複配對',gaps:'單邊缺段',split:'拆合段'}).map(([key,title])=>({key,title}))}
    change={k=>{filterBy(k);page(0);}}/>
   <label>搜尋兩側原文<input type="search" value={query} onChange={e=>{search(e.target.value);page(0);}}/></label>
   {!!exacts&&<button onClick={()=>{if(confirm('將本節兩側簡繁、標點和空格正規化後唯一相符的 '+exacts+' 組標為已確認？仍須按儲存才會生效。'))
     apply(groups.map(g=>exact(g)?{...g,state:'confirmed'}:g));}}>確認全節唯一相符的 {exacts} 組</button>}
  </div>
  <div className="src-bar align-head"><b>左欄 · {value.left.length} 段</b><b>右欄 · {value.right.length} 段</b></div>
  {visible.slice(shown,shown+size).map(({g,n})=><Group key={n} {...{g,n,rows,edit}} total={groups.length}/>)}
  {!visible.length&&<p>{filter==='conflict'&&!conflicts&&changed&&value.groups.some(disputed)
    ?'本頁的重複配對已解除。按「儲存對齊」後生效。':'沒有符合的群組。'}</p>}
  <div className="src-sticky src-bar">
   <Pages count={visible.length} offset={shown} size={size} change={i=>{page(i);head.current?.scrollIntoView({block:'start'});}}/>
   <span>{error?<span className="src-warning" role="alert">{error}</span>:changed?'變更尚未儲存':value.revision?'已儲存 · 修訂 '+value.revision:'尚未儲存'}</span>
   <div className="src-presets">
    {changed&&<button onClick={()=>{set(value.groups);history([]);clean();warn('');}}>捨棄未儲存變更</button>}
    {!!undo.length&&<button onClick={()=>{set(undo.at(-1));history(undo.slice(0,-1));if(undo.at(-1)===value.groups)clean();}}>復原上一步</button>}
    {!!value.revision&&!!confirmed&&!changed&&<button onClick={()=>extract(pin(value))}>提取已確認段落</button>}
    <button className="primary" onClick={commit} disabled={!!conflicts||!!value.revision&&!changed}>儲存對齊</button>
   </div>
  </div>
 </div>;
}

function Chapters({rule,index,selection,choose,api,base,allow,refresh,...props}){
 const left=selection.left||index.left[0]?.id,right=selection.right||'';
 const options=index.proposals.find(p=>p.section===left)?.options||[];
 const params={pair:pin(rule),left,right};
 const doc=useResource(api,base+'/alignment',right&&left?params:null,index.saved.map(g=>g.revision).join());
 function change(next){if(allow())choose(next);}
 const items=a=>a.map(x=>({key:x.id,title:x.title}));
 return <>
  <section className="src-panel">
   <div className="src-fields src-bounds">
    <Choice label="左欄章節" items={items(index.left)} value={left} change={v=>change({left:v})}/>
    <Choice label="右欄章節" empty="手動指定，或選下方建議" items={items(index.right)} value={right} change={v=>change({left,right:v})}/>
   </div>
   <div className="src-presets"><small>右欄建議</small>
    {options.map(o=><button key={o.section} onClick={()=>change({left,right:o.section})}>
     {index.right.find(r=>r.id===o.section)?.title} · {o.reason}</button>)}
    {!options.length&&<small>查無合適章名，請手動指定。</small>}
   </div>
   {index.saved.length>0&&<details open={index.saved.some(c=>c.conflicts>0)||undefined}><summary>已儲存的章節組合 · {index.saved.length}</summary>
    {index.saved.map(c=><p key={c.id}><button onClick={()=>change({left:c.left,right:c.right})}>
     {index.left.find(i=>i.id===c.left)?.title} ↔ {index.right.find(i=>i.id===c.right)?.title}　{c.confirmed} 組已確認 · {c.pending} 組待核對{!!c.conflicts&&<b className="src-warning"> · {c.conflicts} 組重複配對</b>}</button></p>)}
   </details>}
  </section>
  {!!right&&(doc.value?<Pairs key={doc.value.id+doc.value.revision+':'+index.saved.map(g=>g.revision).join()} {...{params,refresh,...props}} value={doc.value}/>:<Loading state={doc}/>)}
 </>;
}
export default function ParallelEditor({rule,api,base,back,...props}){
 const [version,reload]=useState(0),[selection,choose]=useState({});
 const state=useResource(api,base+'/alignment',{pair:pin(rule)},version);
 return <>
  <div className="src-bar"><h2>段落對齊</h2><button onClick={back}>回配對範圍</button></div>
  <p>先選兩邊的章節，再確認可比對的段落。只有已確認且儲存的群組能用於提取。章次、卷號和相似度僅供查找。</p>
  {state.value?<Chapters index={state.value} {...{rule,api,base,selection,choose,...props}} refresh={()=>reload(v=>v+1)}/>:<Loading state={state}/>}
 </>;
}
