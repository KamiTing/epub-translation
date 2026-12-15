import React,{useState} from 'react';
import {Point} from './SourceRules.jsx';
import {Choice,Dialog,Loading,Pages,useResource} from './SourceShared.jsx';
import {workOptions,langs} from './sourceAssignments.mjs';
import {pin} from './parallelGroups.mjs';
import ReferenceExtract,{directionName} from './ReferenceExtract.jsx';

const categories={name:'人物',address:'稱呼',term:'術語',relation:'有方向的關係',style:'文體'};
const forms={full:'全名',short:'簡稱',nickname:'小名',honorific:'敬稱',title:'職銜',self:'自稱',other:'其他表記'};
const states={all:'全部',candidate:'待核對',approved:'已核准',rejected:'已駁回',withdrawn:'已撤回',inactive:'來源失效'};
const options=items=>Object.entries(items).map(([key,title])=>({key,title}));
const certainty={reported:'當事人陳述',fact:'明示事實',uncertain:'尚未證實'};
const present=t=>(t.original?t.original+' → ':'')+t.surface;
function Proof({p,chapter}){
 const from=p.mention[0]-p.cp[0],to=p.mention[1]-p.cp[0],chars=Array.from(p.quote);
 return <div className="ref-proof">
  <small>{langs[p.language]} · {p.edition} · {p.volume!=null?'第 '+p.volume+' 卷':'未分卷'}{chapter?' · '+chapter:''} · 第 {p.number} 段 · 第 {p.mention[0]+1}～{p.mention[1]} 字</small>
  <blockquote>{chars.slice(0,from).join('')}<mark>{chars.slice(from,to).join('')}</mark>{chars.slice(to).join('')}</blockquote>
 </div>;
}

function Candidate({detail:d,labels,commit,dirty,cancel,problem}){
 const [item,setItem]=useState(d.item),[ctx,setContext]=useState(d.context);
 const [entity,choose]=useState(d.entity||''),[label,setLabel]=useState('');
 const [confirmed,verify]=useState(false),[editing,edit]=useState(!!d.issue);
 const hasEntity=['name','address','term'].includes(item.kind),paired=d.languages.length===2;
 const persons=labels.filter(x=>x.kind==='person').map(x=>({key:x.id,title:x.label}));
 const who=id=>!id?'未指定':persons.find(o=>o.key===id)?.title||'身分已失效';
 const candidates=labels.filter(x=>x.kind===(item.kind==='term'?'term':'person'));
 const flags=d.flags||[],candidate=d.state==='candidate',approved=d.state==='approved';
 function change(values){setItem(t=>({...t,...values}));verify(false);dirty();}
 function field(k,title,multi=false){
  const props={'aria-label':title,value:item[k],onChange:e=>change({[k]:e.target.value})};
  return <label className="src-choice">{title}{multi?<textarea rows={3} {...props}/>:<input {...props}/>}</label>;
 }
 function decide(decision){
  const extra=['edit','approve'].includes(decision)?{item,entity:entity||undefined,label,context:ctx,confirmed}:{};
  commit('decide',{claim:d.claim,decision,...extra});
 }
 return <>
  <div className="src-bar"><span className="src-badge">{directionName[d.direction]} · {states[d.state]} · 修訂 {d.claim.revision}</span>
   <span>{categories[d.item.kind]} · {forms[d.item.form]}</span></div>
  <h2>{present(d.item)}</h2>
  {!!d.proof.length&&<div className={paired?'src-points':''}>{d.proof.map((p,i)=><Proof key={i} p={p} chapter={d.meta[i].chapter}/>)}</div>}
  {d.item.kind==='relation'&&<p>主張　{[d.item.subject,d.item.predicate,d.item.object].join(' → ')}</p>}
  {d.item.kind==='relation'&&<div className="src-note">
   <p>主體身分　{who(d.context.subject_entity)}　客體身分　{who(d.context.object_entity)}</p>
   <p>{certainty[d.context.status]||'尚未判定'} · 觀點 {d.context.perspective||'未知'} · 成立時期 {d.context.period||'未知'} · 知情者 {d.context.known_by||'未知'}</p>
  </div>}
  <p>說話者　{d.item.speaker||'未知'}　　對象　{d.item.listener||'未知'}　　讀音　{d.item.reading||'未記載'}</p>
  <p><small>候選說明，需另核對</small>　{d.item.note||'無'}</p>
  {d.issue&&<p role="alert" className="src-warning">{d.issue}。請訂正引句或駁回。</p>}
  <details open={!!d.issue||undefined}><summary>查看本次完整原段 · {d.rows.length} 組</summary>
   {d.rows.map((r,i)=><div key={r.id} className="src-rule"><p>{i+1} · {r.target.join('\n')}</p><p>{r.other.join('\n')}</p></div>)}
  </details>
  {flags.map(t=><p className="src-warning" key={t}>{t}</p>)}
  {!!d.comparison.length&&<section className="src-note"><h3>同名或不同譯法</h3>
   {d.comparison.map(other=><div key={other.id}><strong>{present(other.item)} · {states[other.state]} · {labels.find(x=>x.id===other.entity)?.label||'身分待確認'}</strong>
    <div className="src-rule">{other.proof.map((p,i)=><Proof p={p} key={i}/>)}</div>
   </div>)}
  </section>}
  <details><summary>核准與修改紀錄</summary>
   {d.history.map(h=><p key={h.revision}>修訂 {h.revision} · {h.actor==='human'?'人工':'本機模型'} · {states[h.state]} · {present(h.item)}　{h.item.note}</p>)}
  </details>
  {editing&&<section className="src-range">
   <h3>修正表記與證據</h3>
   <div className="src-fields">
    <Choice label="出處列" value={item.row} change={row=>change({row})} items={d.rows.map((r,i)=>({key:String(i+1),title:(i+1)+' · 第 '+r.number+' 段'}))}/>
    <Choice label="候選類型" value={item.kind} change={kind=>{setContext({});change({kind,subject:'',predicate:'',object:''});}} items={options(categories)}/>
    <Choice label="稱呼形式" value={item.form} change={form=>change({form})} items={options(forms)}/>
   </div>
   <div className={paired?'src-points':''}><div>{field('surface','實際表記')}{field('quote','原段引句',true)}</div>
    {paired&&<div>{field('original',d.direction==='ja-zh'?'日文表記':'另一側表記')}{field('original_quote','另一側引句',true)}</div>}</div>
   <div className="src-fields">
    {field('speaker','說話者')}{field('listener','對象')}{d.languages.includes('ja')&&field('reading','明示讀音')}
    {item.kind==='relation'&&<>{field('subject','主體')}{field('predicate','關係詞')}{field('object','客體')}</>}
   </div>
   {field('note','說明',true)}
   <p>儲存後會保留舊版本，這項資料會回到待核對。既有引用需重新指定。</p>
  </section>}
  {(candidate||editing)&&item.kind==='relation'&&<div className="src-fields" onChange={dirty}>
   {[['subject_entity','主體身分'],['object_entity','客體身分']].map(([k,title])=>
    <Choice key={k} label={title} value={ctx[k]||''} empty="留待確認" items={persons}
     change={id=>{setContext({...ctx,[k]:id});verify(false);}}/>)}
   <Choice label="主張狀態" value={ctx.status||'reported'} items={options(certainty)}
    change={status=>{setContext({...ctx,status});verify(false);}}/>
   {options({perspective:'觀點',period:'成立時期',known_by:'知情者'}).map(({key,title})=><label key={key}>{title}
    <input value={ctx[key]||''} onChange={e=>setContext({...ctx,[key]:e.target.value})}/></label>)}
  </div>}
  {candidate&&!editing&&hasEntity&&<div className="src-fields" onChange={dirty}>
   <Choice label="歸屬身分" value={entity} change={choose} empty="請指定身分" items={[{key:'new',title:'另建身分'},...candidates.map(x=>({key:x.id,title:x.label}))]}/>
   {entity==='new'&&<label>辨識名稱<input aria-label="辨識名稱" placeholder={item.surface} value={label} onChange={e=>setLabel(e.target.value)}/></label>}
   <small>同人不同稱呼請選同一身分。同名異人請另建並加上說明。</small>
  </div>}
  {candidate&&!editing&&flags.length>0&&<label className="src-ack"><input type="checkbox" checked={confirmed} onChange={e=>verify(e.target.checked)}/>我已核對原句及上述疑點，未知資訊保留空白</label>}
  <footer className="src-presets">
   {problem&&<p className="src-warning" role="alert">{problem}</p>}
   {editing?<button className="primary" onClick={()=>decide('edit')}>儲存修正，重新核對</button>:
    <>{candidate&&<button className="primary" disabled={hasEntity&&!entity||!!flags.length&&!confirmed||d.meta.some(m=>!m.trusted)}
      onClick={()=>decide('approve')}>核准此項</button>}
     <button onClick={()=>edit(true)}>修正內容</button></>}
   {candidate&&<button onClick={()=>decide('reject')}>駁回候選</button>}
   {approved&&<button onClick={()=>{if(confirm('撤回此項核准及相依引用？不更動已保存的譯文。'))decide('withdraw');}}>撤回核准</button>}
   <button onClick={cancel}>關閉</button>
  </footer>
 </>;
}

function UseEvidence({api,base,data,claim,commit,dirty,problem}){
 const works=workOptions(data);
 const [key,choose]=useState(''),[at,pick]=useState(null),[until,end]=useState(null);
 const restricted=!!(claim?.item.speaker||claim?.item.listener);
 const quoteOnly=['style','relation'].includes(claim?.item.kind);
 const [quote,setQuote]=useState(quoteOnly);
 const [mode,change]=useState(restricted?'window':'mapping'),[remote,toggle]=useState(false),[ok,confirmUse]=useState(false);
 const [language,setLanguage]=useState('ja');
 const book=works.find(o=>o.key===key);
 const test=useResource(api,base+'/reference/lookup',!claim&&at?{at,remote,language}:null);
 const modes=restricted?{window:'限指定起訖區間'}:{mapping:'從這一段開始',window:'限指定起訖區間',...(claim?.item.kind==='term'?{term:'非劇情用語'}:{})};
 return <>
  {claim&&<><h3>{present(claim.item)}</h3><p>核准只代表證據已核對。請指定可使用這項資料的工作和讀者已知的範圍。</p></>}
  {restricted&&<p className="src-warning">這項稱呼限定說話者或對象，請只指定適用的對話範圍，終點所在的字不包括在內。</p>}
  <p>一個初譯區塊必須完整落在可見區間內。工作內的人名與術語設定優先。已定案的譯文不會重跑。</p>
  <div className="src-fields">
   <Choice label="引用工作" empty="請選擇已建立的工作" items={works} value={key} change={v=>{choose(v);pick(null);end(null);confirmUse(false);}}/>
   {claim?<Choice label="適用範圍" value={mode} items={options(modes)} change={v=>{change(v);end(null);confirmUse(false);}}/>:
    <Choice label="預覽原文語言" items={options({ja:'日文', 'zh-Hans':'簡中'})} value={language} change={setLanguage}/>}
  </div>
  {book&&<div className={mode==='window'?'src-points':''} key={book.key}>
   <div><Point {...{api,base}} choice={book} label={claim?'可見起點':'核對位置'} onPick={v=>{pick(v);confirmUse(false);}}/></div>
   {mode==='window'&&<div><Point {...{api,base}} choice={book} label="終點之前" onPick={v=>{end(v);confirmUse(false);}}/></div>}
  </div>}
  {claim?<footer>
   {mode!=='term'&&<div className="src-note">
    <label className="src-ack"><input type="checkbox" checked={quote} disabled={quoteOnly}
     onChange={e=>{setQuote(e.target.checked);confirmUse(false);dirty();}}/>允許引用已核對的原句</label>
    <p>{quoteOnly?'文體與關係只供查證，關係只交給長篇理解。':'未勾選時只用精簡對應。'}只有已確認的雙語配對才有雙側引句。Sakura、GalTransl 及本機簡轉繁只用精簡對應。</p>
   </div>}
   <label className="src-ack"><input type="checkbox" disabled={!at} checked={ok} onChange={e=>{dirty();confirmUse(e.target.checked);}}/>核准在指定位置使用，外送仍須另有授權</label>
   {problem&&<p role="alert" className="src-warning">{problem}</p>}
   <button className="primary" disabled={!at||!ok||mode==='window'&&!until}
    onClick={()=>commit('bind',{claim:pin(claim),mode,target:at,until,confirmed:true,include_example:mode!=='term'&&quote})}>儲存引用範圍</button>
  </footer>:<>
   <label className="src-ack"><input type="checkbox" checked={remote} onChange={e=>toggle(e.target.checked)}/>模擬遠端派送，只檢查授權</label>
   {at&&(test.value?<div className="src-note" role="status">
    <b>本區塊可引用 {test.value.items.length} 筆精簡對應</b>
    <p>以下依目前位置和授權試算。Sakura 只接收精簡對應，純文字初譯不附前卷引句。</p>
    {test.value.items.map(x=><p key={x.claim}>{x.term.source} → {x.term.target}</p>)}
    {!!test.value.near?.length&&<details><summary>相近表記 · 僅供人工比對，未套用</summary>
     {test.value.near.map((h,i)=><p key={i}>此處「{h.current}」與第 {h.volume} 卷「{h.previous} → {h.target}」相差一字。請核對是否為相同對象。</p>)}
    </details>}
    <details><summary>支援譯例的初譯通道 · {test.value.draft_examples?.items.length??0} 則</summary>
     {test.value.draft_examples?.items.map(r=><p key={r.binding}>第 {r.citations[0].volume} 卷 · 第 {r.citations[0].paragraph} 段　{r.example.target_quote}</p>)}
     {test.value.draft_examples?.omissions?.map(reason=><p key={reason}>{reason}</p>)}
    </details>
    <p>審核與複查不直接插入前卷譯例。請另核對受驗稿和適用規則。</p>
    {!!test.value.examples?.items.length&&<><b>長篇理解可參考的前卷引句</b>
     {test.value.examples.items.map(r=><p key={r.binding}>第 {r.citations[0].volume} 卷 · 第 {r.citations[0].paragraph} 段　{r.example.target_quote}</p>)}</>}
    {!test.value.items.length&&!test.value.examples?.items.length&&<p>沒有命中。請檢查原文表記、語言、授權、工作對應表及整個區塊的起訖位置。</p>}
   </div>:<Loading state={test}/>)}
  </>}
 </>;
}

export default function SeriesMemory({api,base,data,save,initial,refresh,fail,dirty,allow,clean,problem}){
 const [view,switchTo]=useState(initial?'extract':'items'),[state,filter]=useState('candidate');
 const [query,type]=useState(''),[run,restrict]=useState(''),[offset,page]=useState(0);
 const [revision,reload]=useState(0),[checked,tick]=useState([]),[dialog,modal]=useState(null);
 const [entity,identify]=useState('');
 const results=useResource(api,base+'/reference/items',view==='items'?{state,query,run,offset,entity}:null,revision);
 const selection=useResource(api,base+'/reference/detail',dialog?.kind==='detail'?pin(dialog.claim):null);
 const found=results.value;
 function open(id){restrict(id);page(0);tick([]);type('');identify('');filter('all');switchTo('items');}
 function cancel(){if(allow()){modal(null);clean();}}
 function clear(){page(0);tick([]);}
 async function commit(action,body){
  const result=await save(action,body);
  if(result){clean();modal(null);tick([]);if(found?.items.length===1&&offset)page(offset-30);reload(v=>v+1);}
 }
 return <>
  <section className="src-panel">
   <div className="src-bar"><h2>系列人物與術語</h2><div className="src-presets">
    {view==='extract'?<button onClick={()=>open('')}>返回系列對應表</button>:<>
     <button onClick={()=>modal({kind:'test'})}>預覽實際引用</button>
     <button className="primary" onClick={()=>switchTo('extract')}>從對照本提取</button>
    </>}
   </div></div>
   {view==='items'&&<>
    <p>先核對原句與身分，再決定從哪裡開始引用。另行允許後，文體與關係可作唯讀參考。</p>
    <div className="src-fields">
     <Choice label="審查狀態" items={options(states)} value={state} change={v=>{filter(v);clear();}}/>
     <label>搜尋表記、說明或引句<input type="search" value={query} onChange={e=>{type(e.target.value);clear();}}/></label>
     <Choice label="同人稱呼" empty="所有身分" value={entity} items={(found?.identities||[]).map(o=>({key:o.id,title:o.label}))}
      change={v=>{identify(v);filter('approved');restrict('');clear();}}/>
     {run&&<button onClick={()=>open('')}>取消本次提取篩選</button>}
    </div>
    {!found?<Loading state={results}/>:<>
     <div className="src-bar"><small>本系列待核對 {found.counts.candidate} 項 · 已核准 {found.counts.approved} 項 · 來源失效 {found.counts.inactive} 項</small>
      {!!checked.length&&<button onClick={()=>{if(confirm('核准所選的 '+checked.length+' 個人名，並為每一筆各建一個身分？'))commit('decide',{batch:checked});}}>核准勾選的 {checked.length} 項</button>}
     </div>
     {!found.items.length&&<p className="src-empty">{found.counts.approved?'目前篩選沒有項目。可切換至「已核准」查看身分與引用。':'尚無符合項目。可先從已授權的對照本選取一段提取。'}</p>}
     {found.items.map(r=><article className="memory-item" key={r.id}>
      <div className="src-bar">
       <div className="src-presets">
        {r.state==='candidate'&&!r.entity&&!r.issue&&!r.flags?.length&&r.item.kind==='name'&&
         <input type="checkbox" aria-label={'勾選 '+r.item.surface} checked={checked.some(c=>c.id===r.id)}
           onChange={e=>tick(e.target.checked?[...checked,pin(r)]:checked.filter(c=>c.id!==r.id))}/>}
        <strong>{r.item.kind==='relation'?[r.item.subject,r.item.predicate,r.item.object].join(' → '):r.item.surface?present(r.item):'歷史紀錄'}</strong>
        <small>{categories[r.item.kind]} {forms[r.item.form]}　{states[r.state]}</small>
        {r.label&&<span className="src-badge">{r.label}</span>}
       </div>
       {r.state!=='inactive'&&<div className="src-presets">
        <button onClick={()=>modal({kind:'detail',claim:r})}>核對原句與身分</button>
        {r.state==='approved'&&r.citable&&
         <button onClick={()=>modal({kind:'bind',claim:r})}>指定引用位置</button>}
       </div>}
      </div>
      {r.item.quote&&<p>{r.item.quote}</p>}
      {(r.issue||r.flags?.length>0)&&<small className="src-warning">{r.issue||r.flags.join(' · ')}</small>}
      {r.state==='approved'&&<small>{r.citable?'已指定 '+r.bindings.length+' 處引用範圍':'僅供查閱 · '+r.restriction}</small>}
      {r.bindings.map(b=><div key={b.id} className="src-presets">
       <small>{data.works.find(w=>w.book===b.book)?.title} · {b.description} · {b.include_example?'含核准引句':'僅精簡對應'}</small>
       <button onClick={()=>{if(confirm('撤回這個引用範圍？已保存的譯文不變。'))commit('unbind',pin(b));}}>撤回引用</button></div>)}
     </article>)}
     <Pages count={found.total} offset={offset} size={30} change={i=>{page(i);tick([]);}}/>
    </>}
   </>}
  </section>
  {view==='extract'&&<ReferenceExtract {...{api,base,data,open,initial,refresh,fail}}/>}
  {dialog&&<Dialog title={{detail:'核對原句與身分',test:'預覽實際引用',bind:'指定引用位置'}[dialog.kind]} close={cancel}>
   {dialog.kind==='detail'?(selection.value?<Candidate detail={selection.value} labels={found?.identities||[]} {...{commit,dirty,cancel,problem}}/>:<Loading state={selection}/>):
    <UseEvidence claim={dialog.claim} {...{api,base,data,commit,dirty,problem}}/>}
  </Dialog>}
 </>;
}
