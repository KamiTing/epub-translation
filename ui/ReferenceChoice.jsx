import React,{useState} from 'react';

const labels={'zh-only':'中文參考','zh-zh':'簡繁對照','ja-zh':'日中譯例'};
const kinds={name:'人物',term:'用語',address:'稱呼',style:'文體',relation:'關係'};

export default function ReferenceChoice({info,session,api,onSaved}){
 const [pending,wait]=useState(false),[error,fail]=useState('');
 if(!info)return null;
 async function select(mode){
  wait(true);fail('');
  try{
   await api('/books/'+session.book+'/reference-mode',{revision:info.revision,mode});
   onSaved();
  }catch(e){fail(e.message);}
  finally{wait(false);}
 }
 return <section className="wp-refs">
  <label>本書的前卷參考
   <select aria-label="本書的前卷參考" disabled={pending||session.locked} value={info.mode} onChange={e=>select(e.target.value)}>
    <option value="off">不使用</option>
    <option value="terms">僅核准稱呼與用語</option>
    <option value="examples">含另行核准的引句</option>
   </select>
  </label>
  <small>{session.locked?'工作進行中，保留原設定。':'切換會立即儲存，適用於後續請求。已定案的譯文不變。'}</small>
  {error&&<p role="alert" className="wp-warning">{error}</p>}
  {info.mode==='examples'&&<>
   <h3>前卷引句 · {info.items.length} 筆</h3>
   {info.omissions?.map(reason=><p key={reason} className="muted">{reason}</p>)}
   {!info.items.length&&!info.omissions?.length&&<small>這個範圍沒有符合條件的核准引句。</small>}
   {info.items.length>0&&<small>{info.channel?'只供對照，實際帶入依分窗和預算決定。':'這個通道只用精簡對應。引句只供你在本機查閱。'}</small>}
   {info.items.map(({example:e,citations,binding,in_budget,revision})=><div key={binding} className="wp-evidence">
    <b>{labels[e.direction]} · {kinds[e.kind]}　{e.surface}</b>
    {e.source_quote&&<p lang={e.direction==='ja-zh'?'ja':'zh-Hans'}>{e.source_quote}</p>}
    <p>{e.target_quote}</p>
    {e.usage&&<p>{e.usage}</p>}
    {e.speaker&&<p>說話者　{e.speaker}</p>}
    {e.listener&&<p>對象　{e.listener}</p>}
    {citations.map((c,n)=><small key={n}>{c.edition} · {c.volume!=null?'第 '+c.volume+' 卷 · ':''}{c.chapter} · 第 {c.paragraph} 段 · 第 {c.cp[0]+1}～{c.cp[1]} 字 · 來源修訂 {c.revision}</small>)}
    <small>核准修訂 {revision} · {!info.channel?'僅本機查閱':in_budget?'預算內可參考':'預算不足，省略'}</small>
   </div>)}
  </>}
 </section>;
}
