import React,{useEffect,useRef,useState} from 'react';
import {createPortal} from 'react-dom';
import './formatter.css';

const count=n=>n.toLocaleString('zh-TW');
const excluded=(group,settings)=>settings.clean_extras&&!settings.keep_groups?.includes(group.id);
const location=group=>{
 const lines=group.items.map(r=>r.line).filter(Boolean);
 return lines.length?'第 '+lines[0]+(lines.length>1?'–'+lines.at(-1):'')+' 行':group.path;
};
export function autoHidden(scan,settings,doc,node){
 return scan.formatter?.groups.find(g=>g.document===doc&&excluded(g,settings)&&
   (g.whole||(node!=null&&g.items.some(i=>i.node===node))));
}

function Comparison({info,settings,onChange,close}){
 const dialog=useRef(null);
 const [draft,setDraft]=useState(settings);
 const [spaces,mark]=useState(!!info.dense);
 const [selection,pick]=useState(0);
 const [tab,selectTab]=useState(info.groups.length?'text':'space');
 const restored=draft.keep_groups||[];
 const group=info.groups[selection];
 const kept=group&&!excluded(group,draft);
 const apply=update=>setDraft(old=>({...old,...update}));
 useEffect(()=>{
   const node=dialog.current;
   node.showModal();
   return ()=>node.close();
 },[]);
 const show=text=>spaces?text.replaceAll(' ','·').replaceAll('\t','⇥').replaceAll('\n','↵\n'):text;
 const alreadyHidden=group&&(draft.hidden_documents.includes(group.document)||
   draft.hidden_paragraphs?.[group.document]?.some(n=>group.items.some(i=>i.node===n)));
 return <dialog className="fmt-dialog" aria-label="清理前後對照" ref={dialog}
  onCancel={e=>{e.preventDefault();close();}} onKeyDown={e=>e.stopPropagation()}>
  <div className="fmt-header">
   <div><h2>清理前後對照</h2><p>原檔完整保留。這裡的變更會在建立專案或發布整理時生效。</p></div>
   <button aria-label="關閉清理對照" onClick={close}>×</button>
  </div>
  <nav className="fmt-tabs">
   {info.groups.length>0&&<button aria-pressed={tab==='text'} onClick={()=>selectTab('text')}>來源資訊 · {info.groups.length} 組</button>}
   {(info.padding>0||info.spacers>0)&&<button aria-pressed={tab==='space'} onClick={()=>selectTab('space')}>換行與縮排</button>}
  </nav>
  {tab==='text'&&group?<div className="fmt-pane">
   <label><input type="checkbox" checked={!!draft.clean_extras} onChange={e=>apply({clean_extras:e.target.checked})}/> 自動排除站台廣告和轉載名單</label>
   <div className="fmt-columns">
    <div className="fmt-items" aria-label="偵測到的來源資訊">
     {info.groups.map((g,i)=><button key={g.id} aria-pressed={i===selection} onClick={()=>pick(i)}>
      <b>{excluded(g,draft)?'排除':'保留'} · {g.label}</b><small>{location(g)}</small>
     </button>)}
    </div>
    <section className="fmt-decision">
     <div><small>{location(group)}</small><h3>{group.label}</h3></div>
     <div className="fmt-pair">
      <div><h4>清理前</h4><pre>{group.items.map(r=>r.text).join('\n')}</pre></div>
      <div><h4>整理後</h4>{kept?<pre>{group.items.map(r=>r.text).join('\n')}</pre>:
        <p>從工作正文及閱讀正文排除，仍可在這裡查看原始出處。</p>}</div>
     </div>
     {group.context?.length>0&&<section className="fmt-context">
      <h4>來源中緊接的文字</h4>
      {group.context.map(r=><p key={r.node}>{r.text}</p>)}
     </section>}
     {alreadyHidden&&<p>這組另有手動隱藏設定。若要完整恢復，請到章節取消手動隱藏。</p>}
     <button disabled={!draft.clean_extras} onClick={()=>apply({keep_groups:kept?restored.filter(id=>id!==group.id):[...restored,group.id]})}>
      {!draft.clean_extras?'已全部保留':kept?'重新排除這組':'保留這組'}
     </button>
    </section>
   </div>
  </div>:<div className="fmt-pane">
   <div className="workshop-actions">
    <label><input type="checkbox" checked={!!draft.clean_spacing} onChange={e=>apply({clean_spacing:e.target.checked})}/> 整理多餘換行與縮排</label>
    <label><input type="checkbox" checked={spaces} onChange={e=>mark(e.target.checked)}/> 顯示空白符號</label>
   </div>
   <p>{info.dense?'偵測到規律空行，移除每段後第一個空行。額外留白和場景符號保留。'+(info.indent?'同時移除固定的四格半形縮排。':''):'只清理段落兩端的網頁排版空白，保留句內空格、全形縮排及圖文標記。'}</p>
   {spaces&&<p>· 代表半形空格，⇥ 代表定位字元，↵ 代表換行。段落間仍會分行。</p>}
   <div className="fmt-examples">
    {info.samples.map((r,i)=><section key={i}>
     <small>{r.line?'第 '+r.line+' 行':r.path+' · 節點 '+r.node}</small>
     <div className="fmt-pair">
      <div><h4>清理前</h4><pre>{show(r.before)}</pre></div>
      <div><h4>整理後</h4><pre>{show(draft.clean_spacing?r.after:r.before)}</pre></div>
     </div>
    </section>)}
    {!info.samples.length&&<p>這份文件沒有可顯示的短段落，請到章節查看完整對照。</p>}
   </div>
  </div>}
  <footer>
   <small>自動排除 {info.groups.filter(g=>excluded(g,draft)).length} 組 · {draft.clean_spacing&&info.padding?'整理空白':'保留排版'}</small>
   <button onClick={()=>apply({clean_extras:true,clean_spacing:true,keep_groups:[]})}>恢復自動設定</button>
   <button onClick={close}>取消</button>
   <button className="primary" onClick={()=>{onChange(draft);close();}}>套用到預覽</button>
  </footer>
 </dialog>;
}

export function Formatter({scan,settings,onChange}){
 const [open,toggle]=useState(false);
 const info=scan.formatter;
 if(!info)return null;
 const groups=info.groups.filter(g=>excluded(g,settings));
 const padding=info.padding-groups.reduce((n,g)=>n+(g.padding||0),0);
 if(!info.groups.length&&!info.padding&&!info.spacers)
  return <p className="fmt-noop">已檢查排版與來源資訊，沒有符合自動清理規則的內容。</p>;
 return <section className="fmt-summary" aria-label="自動清理">
  <div><strong>自動清理</strong><p>
   {groups.length?'排除 '+groups.length+' 組來源資訊':'保留全部來源資訊'}
   {settings.clean_spacing&&padding>0?' · 整理 '+count(padding)+' 段排版':''}
   {settings.clean_spacing&&info.spacers>0?' · 減少 '+count(info.spacers)+' 個規律空行':''}
  </p>{info.limited>0&&<small>另有 {info.limited} 組超過自動處理上限，已保留。</small>}</div>
  <button onClick={()=>toggle(true)}>查看清理對照</button>
  {open&&createPortal(<Comparison info={info} settings={settings} onChange={onChange} close={()=>toggle(false)}/>,document.body)}
 </section>;
}
