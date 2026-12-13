import React,{useEffect,useState} from 'react';
import {scopeOptions,workOptions,span} from './sourceAssignments.mjs';
import {Sections} from './SourceEditor.jsx';

const subset=(item,start,end)=>({...item.ref,first:start||item.sections[0]?.id,last:end||item.sections.at(-1)?.id});
function Pick({label,items,current,choose}){
 return <label>{label}<select aria-label={label} value={current?.key||''} onChange={e=>choose(e.target.value)}>
   {items.map(o=><option key={o.key} value={o.key}>{o.title}</option>)}</select></label>;
}
function ChapterRange({item,label,range,set}){
 if(!item)return null;
 const {first,last}=subset(item,range.first,range.last);
 const count=span(item.sections,{first,last}).length;
 return <div className="src-fields src-bounds">
  <Sections label={label+'起始章'} sections={item.sections} value={first} onChange={v=>set({...range,first:v})}/>
  <Sections label={label+'結束章'} sections={item.sections} value={last} onChange={v=>set({...range,last:v})}/>
  <small>{count?count+' 節 · '+(count===item.sections.length?'完整範圍':'部分範圍'):'請調整起訖順序'}</small>
 </div>;
}
export function PairEditor({data,save,cancel,dirty}){
 const options=scopeOptions(data);
 const [l,setL]=useState(''),[r,setR]=useState(''),[a,setA]=useState({}),[b,setB]=useState({});
 const lefts=options.filter(o=>o.area.language==='zh-Hant');
 const left=lefts.find(o=>o.key===l)||lefts[0];
 const rights=[...workOptions(data),...options.filter(o=>o.key!==left?.key)];
 const right=rights.find(o=>o.key===r)||rights[0];
 const commit=()=>save('pair',{origin:subset(left,a.first,a.last),target:subset(right,b.first,b.last)});
 return <section className="src-panel" onChange={dirty}>
  <h2>指定配對範圍</h2><p>不指定時維持單語。兩邊都選完整範圍，才會登錄為完整配對範圍。這一步不會判斷段落是否相符，也不會產生譯例。</p>
  {!left||!right?<p className="src-warning">需要繁中對照本，以及另一份文字來源或翻譯工作。請先到來源檔案加入。</p>:<>
   <div className="src-range"><Pick label="繁中範圍" items={lefts} current={left} choose={v=>{setL(v);setA({});setR('');setB({});}}/>
    <ChapterRange item={left} label="繁中" range={a} set={setA}/></div>
   <div className="src-range"><Pick label="對應版本" items={rights} current={right} choose={v=>{setR(v);setB({});}}/>
    <ChapterRange item={right} label="對應" range={b} set={setB}/></div>
  </>}
  <div className="workshop-actions"><button disabled={!left||!right} className="primary" onClick={commit}>儲存配對範圍</button><button onClick={cancel}>取消</button></div>
 </section>;
}

// Offsets shown to readers start at 1. The backend accepts half-open code point spans.
function Cursor({base,api,refData,source,label,onPick,initial,paragraphOnly}){
 const preview=!onPick;
 const [page,setPage]=useState(initial?40*Math.floor((initial.paragraph-1)/40):0);
 const [data,setData]=useState(null),[error,setError]=useState('');
 const [key,setKey]=useState(initial?.block||''),[from,setFrom]=useState(1+(initial?.cp?.[0]??initial?.offset??0));
 const [to,setTo]=useState(initial?.cp?.[1]||0),[focus,setFocus]=useState(null);
 const item=data?.items.find(b=>b.id===key);
 const needsText=item&&Array.from(item.excerpt).length<item.length;
 const text=needsText?(focus?.id===key?focus.text:null):item?.excerpt;
 const valid=!!item?.eligible&&text!=null&&Number.isInteger(from)&&from>=1&&from<=item.length&&
   (!source||(Number.isInteger(to)&&to>=from&&to<=item.length));
 useEffect(()=>{
  let live=true;
  setData(null);setError('');onPick?.(null);
  api(base+'/paragraphs',{...refData,offset:page}).then(r=>{if(live)setData(r);}).catch(e=>{if(live)setError(e.message);});
  return ()=>{live=false;};
 },[page]);
 useEffect(()=>{
  if(!needsText)return;
  let live=true;
  api(base+'/paragraphs',{...refData,offset:page,focus:key}).then(r=>{if(live)setFocus(r);})
   .catch(e=>{if(live)setError(e.message);});
  return ()=>{live=false;};
 },[key,page,needsText]);
 useEffect(()=>{onPick?.(valid?{...refData,block:item.id,...(source?{cp:[from-1,to]}:{offset:from-1})}:null);},[valid,from,to,key,item?.id]);
 function select(value){
  const picked=data.items.find(b=>b.id===value);
  setKey(value);setFrom(1);setTo(picked?.length||0);setFocus(null);onPick?.(null);
 }
 function turn(n){select('');setData(null);setPage(n);}
 const chars=text&&valid&&!preview&&!paragraphOnly?Array.from(text):null;
 const end=source?to:from;
 return <div className="src-cursor">
  {error?<p role="alert">{error}</p>:!data?<small>載入段落…</small>:!data.items.length?<p>這一章沒有可用的段落。</p>:<>
   <label>{label}段落<select aria-label={label+'段落'} value={key} onChange={e=>select(e.target.value)}>
    <option value="">{preview?'選擇要閱讀的段落':'選擇有原書位置的段落'}</option>{data.items.map(b=><option key={b.id} value={b.id} disabled={!preview&&!b.eligible}>
     {b.number} · {b.eligible?'':'缺少原書證據 · '}{Array.from(b.excerpt).slice(0,70).join('')}{b.length>70?'…':''}</option>)}</select></label>
   {data.total>40&&<div className="src-presets"><button disabled={!page} onClick={()=>turn(page-40)}>上 40 段</button>
    <small>{page+1}～{page+data.items.length}／{data.total}</small><button disabled={page+40>=data.total} onClick={()=>turn(page+40)}>下 40 段</button></div>}
   {item&&<><blockquote>{text==null?'載入完整段落…':chars?<>{chars.slice(0,from-1).join('')}<mark>{chars.slice(from-1,end).join('')}</mark>{chars.slice(end).join('')}</>:text}</blockquote>
    {!preview&&!paragraphOnly&&<div className="src-offsets"><label>{label}第幾字<input aria-label={label+'第幾字'} type="number" min={1} max={item.length} value={from||''} onChange={e=>setFrom(Number(e.target.value))}/></label>
     {source&&<label>至第幾字（含）<input aria-label="至第幾字（含）" type="number" min={from} max={item.length} value={to||''} onChange={e=>setTo(Number(e.target.value))}/></label>}
     <small>共 {item.length} 字{!valid&&text!=null&&' · 請核對範圍'}</small></div>}</>}
  </>}
 </div>;
}
export function Point({base,api,choice,label,source=false,onPick,initial,paragraphOnly=false}){
 const chapters=choice.sections.filter(c=>!source||c.blocks&&!c.placeholder&&!['publication','contents','illustration'].includes(c.role));
 const [section,setSection]=useState(initial?.section||chapters[0]?.id||'');
 if(!chapters.length)return <p>沒有可用的原文段落。</p>;
 return <>
  <Sections label={label+'章節'} sections={chapters} value={section} onChange={v=>{onPick?.(null);setSection(v);}}/>
  <Cursor key={section} api={api} base={base} refData={{...choice.ref,section}} source={source} label={label} onPick={onPick}
   initial={initial?.section===section?initial:null} paragraphOnly={paragraphOnly}/>
 </>;
}
const modes={mapping:'已核對的跨版本揭露位置',window:'人工核准的適用區間',term:'獨立核准的非劇情用語'};
export function DisclosureEditor({data,save,cancel,dirty,api,base,previous}){
 const origins=scopeOptions(data,{textOnly:true}),works=workOptions(data);
 const [left,setLeft]=useState(previous?previous.origin.source+previous.origin.area:'');
 const [right,setRight]=useState(previous?.target.book||''),[mode,setMode]=useState(previous?.mode||'mapping');
 const [origin,setOrigin]=useState(null),[target,setTarget]=useState(null),[until,setUntil]=useState(null);
 const [confirmed,setConfirmed]=useState(false);
 const a=origins.find(c=>c.key===left)||origins[0],b=works.find(c=>c.key===right)||works[0];
 function commit(){
  save('disclosure',{origin,target,until:mode==='window'?until:null,mode,confirmed,
    ...(previous?{id:previous.id,revision:previous.revision}:{})});
 }
 return <section className="src-panel" onChange={e=>{dirty();if(e.target.name!=='confirm-position')setConfirmed(false);}}>
  <h2>{previous?'調整揭露位置':'指定揭露位置'}</h2>
  {previous&&<p>儲存後會取代舊設定。已核對的原文與目標位置會帶入，請再次核對。</p>}<p>以讀者在目標版本看到的位置為準。不同版本的卷章序號不會自動互相比較。</p>
  {!a||!b?<p className="src-warning">請先準備翻譯正文，並在一份中文對照本或日文原稿勾選「本機讀取」與「信任來源」。</p>:<>
   <label>核准方式<select aria-label="核准方式" value={mode} onChange={e=>{setMode(e.target.value);setUntil(null);}}>
    {Object.entries(modes).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
   <div className="src-points"><section className="src-range">
    <h3>1　來源證據</h3>
    <Pick label="證據來源" items={previous?origins.filter(o=>o.ref.source===previous.origin.source):origins} current={a} choose={k=>{setLeft(k);setOrigin(null);}}/>
    <Point key={a.key} {...{base,api}} source choice={a} initial={previous&&a.key===previous.origin.source+previous.origin.area?previous.origin:null} label="證據" onPick={setOrigin}/>
    {!a.area.cite&&<p>尚未授權引用，可先記錄位置。</p>}
   </section><section className="src-range">
    <h3>2　目標讀者看到的位置</h3>
    <Pick label="目標工作" items={works} current={b} choose={k=>{setRight(k);setTarget(null);setUntil(null);}}/>
    <Point key={b.key} {...{base,api}} choice={b} initial={right===previous?.target.book?previous.target:null} label="可見起點" onPick={setTarget}/>
    {mode==='window'&&<><h4>到此位置之前（不含）</h4><Point key={'end-'+b.key} {...{base,api}} choice={b} initial={right===previous?.target.book?previous.until:null} label="適用終點" onPick={setUntil}/></>}
   </section></div>
   <label className="src-ack"><input type="checkbox" name="confirm-position" checked={confirmed} onChange={e=>setConfirmed(e.target.checked)}/>
    {mode==='term'?'我已核對這是非劇情用語，僅核准此用語的適用位置':'我已核對來源證據與目標讀者可見的位置'}</label>
  </>}
  <div className="workshop-actions"><button className="primary" disabled={!a||!b||!origin||!target||(mode==='window'&&!until)||!confirmed} onClick={commit}>儲存揭露設定</button>
   <button onClick={cancel}>取消</button></div>
 </section>;
}

const summary=ref=>ref.first_title?ref.first_title+(ref.first!==ref.last?' ～ '+ref.last_title:''):
 (ref.order?'第 '+(ref.order[0]+1)+' 章 · ':'')+'第 '+ref.paragraph+' 段 · '+
 (ref.cp?'第 '+(ref.cp[0]+1)+'～'+ref.cp[1]+' 字':'第 '+(ref.offset+1)+' 字');
function BoundaryPreview({data,base,api,rule}){
 const [at,pick]=useState(null),[remote,setRemote]=useState(false),[result,setResult]=useState('');
 const b=workOptions(data).find(w=>w.key===rule.target.book);
 useEffect(()=>{
  let live=true;setResult('');
  if(at)api(base+'/check',{id:rule.id,revision:rule.revision,remote,at,usage:rule.mode==='term'?'term':'plot'})
   .then(r=>{if(live)setResult((r.eligible?'符合 · ':'不符合 · ')+r.reason);}).catch(e=>{if(live)setResult(e.message);});
  return ()=>{live=false;};
 },[at,remote]);
 return b&&<div className="src-note">
  <Point {...{base,api}} choice={b} label="測試位置" onPick={pick}/>
  <label className="src-ack"><input type="checkbox" checked={remote} onChange={e=>setRemote(e.target.checked)}/>一併檢查外送權限（不送出資料）</label>
  {result&&<p role="status">{result}</p>}
 </div>;
}
export function RuleList({data,kind,open,save,base,api,align}){
 const rules=data.rules.filter(r=>r.kind===kind),pair=kind==='pair';
 const [checking,setChecking]=useState('');
 function title(ref){
  if(ref.book){
   const book=data.works.find(x=>x.book===ref.book);
   return book?[ref.edition||book.edition,book.title].join(' · '):'先前的工作';
  }
  const r=data.sources.find(x=>x.source===ref.source);
  return (r?.history.find(h=>h.revision===ref.revision)?.filename||'先前的來源')+' · 修訂 '+ref.revision;
 }
 const section=(ref)=>data.sources.find(x=>x.source===ref.source&&x.revision===ref.revision)?.sections.find(x=>x.id===ref.section)?.title;
 return <section className="src-panel">
  <div className="src-bar"><h2>{pair?'配對範圍':'揭露位置'}</h2>
   <button className="primary" onClick={()=>open(kind)}>{pair?'新增配對範圍':'新增揭露位置'}</button>
  </div>
  <p>{pair?'只有中文譯本時維持單語即可。這裡只記錄兩份版本有哪些章節可對照，實際段落仍待核對。':'設定讀者從哪一段起可以知道某件事，也可核准非劇情用語。缺少核准時不開放跨版本引用。'}</p>
  {!rules.length&&<p className="src-empty">{pair?'還沒有指定配對，所有來源維持單語。':'尚未指定揭露位置。'}</p>}
  {rules.map(r=><article className="src-range" key={r.id}>
   <div className="src-bar"><strong>{pair?(r.coverage==='partial'?'部分':'完整')+'範圍 · '+({'ja-zh':'日中','zh-zh':'中文間',unknown:'語言待核對'}[r.direction]):modes[r.mode]}</strong>
    <span className={!r.valid?'src-warning':'src-badge'}>{!r.valid?'版本或權限已變更，設定失效':pair?(r.confirmed?'已確認 '+r.confirmed+' 組 · 已儲存 '+r.documents+' 組章節':'待段落對齊'):r.moved_sections?.length?'已核准，另有 '+r.moved_sections.length+' 章移卷待重核':'已核准位置'}</span>
    {!!r.conflicts&&<span className="src-warning">{r.conflicts} 組重複配對，請按「核對段落」</span>}
   </div>
   <div className="src-rule"><div><small>來源</small><b>{title(r.origin)}</b><span>{section(r.origin)} {summary(r.origin)}</span></div>
    <div><small>{pair?'對應範圍':'目標可見起點'}</small><b>{title(r.target)}</b><span>{summary(r.target)}</span>
     {r.until&&<span>至 {summary(r.until)} 之前</span>}</div></div>
   <div className="src-presets">
    {pair&&r.valid&&<button className="primary" onClick={()=>align(r)}>核對段落</button>}
    {!pair&&r.valid&&!r.bound&&<button onClick={()=>open(kind,r)}>調整揭露位置</button>}
    {!pair&&r.valid&&<button aria-expanded={checking===r.id} onClick={()=>setChecking(checking===r.id?'':r.id)}>{checking===r.id?'收起檢查':'檢查可見範圍'}</button>}
    <button onClick={()=>{if(confirm('撤回後這份設定會立即失效，原稿與既有工作都會保留。'))save('withdraw',{id:r.id,revision:r.revision});}}>撤回設定</button>
   </div>
   {checking===r.id&&r.valid&&<BoundaryPreview {...{data,base,api}} rule={r}/>}
  </article>)}
 </section>;
}
