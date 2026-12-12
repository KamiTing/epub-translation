import React,{useEffect,useRef,useState} from 'react';
import {BackButton} from './Reader.jsx';

export function TermForm({term,onChange,onSave,onReset,busy,dirty,onCancel}){
 return <div className="term-form">
  <div className="flex"><b>{term.id?'編輯詞條':'新增詞條'}</b><button disabled={busy} onClick={onReset}>清空</button></div>
  <select aria-label="詞條類型" value={term.kind} onChange={e=>onChange({...term,kind:e.target.value})}><option>人物</option><option>術語</option><option>記憶</option></select>
  <input aria-label="來源表記" placeholder="來源表記／記憶標題" value={term.source} onChange={e=>onChange({...term,source:e.target.value})}/>
  <input aria-label="核准譯名" placeholder="核准譯名／記憶內容" value={term.target} onChange={e=>onChange({...term,target:e.target.value})}/>
  <input aria-label="別名" placeholder="人物關聯／讀音線索，不會全部替換成本名" value={Array.isArray(term.aliases)?term.aliases.join(', '):term.aliases} onChange={e=>onChange({...term,aliases:e.target.value})}/>
  {term.kind==='人物'&&<details className="name-forms"><summary>全名、簡稱、小名與稱號（{(term.name_forms||[]).length} 組）</summary><p className="muted">同一人物保留不同稱呼。主要表記使用上方譯名；其他稱呼各自設定，不會全部改成正式姓名。</p>{(term.name_forms||[]).map((f,i)=><div className="name-form-row" key={i}><select aria-label={'稱呼類型 '+(i+1)} value={f.kind} onChange={e=>onChange({...term,name_forms:term.name_forms.map((x,j)=>j===i?{...x,kind:e.target.value}:x)})}>{['全名','簡稱','小名','稱號','敬稱','表記變體'].map(k=><option key={k}>{k}</option>)}</select><button disabled={busy} onClick={()=>onChange({...term,name_forms:term.name_forms.filter((_,j)=>j!==i)})}>移除此稱呼</button><input aria-label={'稱呼原文 '+(i+1)} placeholder="例如：ハルちゃん" value={f.source} onChange={e=>onChange({...term,name_forms:term.name_forms.map((x,j)=>j===i?{...x,source:e.target.value}:x)})}/><input aria-label={'稱呼譯法 '+(i+1)} placeholder="例如：小春" value={f.target} onChange={e=>onChange({...term,name_forms:term.name_forms.map((x,j)=>j===i?{...x,target:e.target.value}:x)})}/></div>)}<button disabled={busy||(term.name_forms||[]).length>=30} onClick={()=>onChange({...term,name_forms:[...(term.name_forms||[]),{source:'',target:'',kind:'簡稱'}]})}>新增稱呼對應</button></details>}
  <textarea aria-label="詞條備註" placeholder="人物口吻、稱謂／備註。記憶僅填可全書使用的設定。" value={term.note} onChange={e=>onChange({...term,note:e.target.value})}/>
  <div className="catalog-save-actions"><small className="catalog-save-state">{dirty?'尚未儲存':term.id?'已儲存 · 第 '+term.version+' 版':'新增此書的對應詞條'}</small>
  <button className="primary" disabled={busy||!dirty} onClick={onSave}>儲存詞庫</button>{onCancel&&<button disabled={busy||!dirty} onClick={onCancel}>取消修改</button>}</div>
 </div>;
}

export default function CatalogEditor({uiState={},onState,docked=false,visible=true,book,terms,term,onChange,onChoose,onSave,onReset,onClose,busy,dirty,onLocate,onImpact,savedTerm,onDismissSaved,onCancel,onReturnReading}){
 const[query,setQuery]=useState(uiState.query||''),[kind,setKind]=useState(uiState.kind||'');const dialog=useRef();const close=useRef(onClose);close.current=onClose;
 useEffect(()=>{if(docked)return;const previous=document.activeElement;const node=dialog.current;node.querySelector(term.id?'[aria-label="核准譯名"]':'[aria-label="搜尋名詞對應表"]')?.focus();
  function key(e){if(e.key==='Escape'){e.preventDefault();close.current();}if(e.key==='Tab'){const controls=[...node.querySelectorAll('button:not(:disabled),input,select,textarea')];const first=controls[0],last=controls.at(-1);if(e.shiftKey&&document.activeElement===first){e.preventDefault();last?.focus();}else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first?.focus();}}}
  node.addEventListener('keydown',key);return()=>{node.removeEventListener('keydown',key);if(previous?.isConnected)previous.focus();};
 },[]);
 useEffect(()=>{onState?.({query,kind});},[query,kind]);
 const matching=terms.filter(t=>(!kind||t.kind===kind)&&(t.source+' '+t.target+' '+t.aliases.join(' ')+' '+(t.name_forms||[]).map(f=>f.source+' '+f.target).join(' ')+' '+t.note).toLocaleLowerCase().includes(query.toLocaleLowerCase()));
 return <div className={docked?"docked-tool":"overlay"}><section ref={dialog} className="modal catalog-modal" role={docked?"region":"dialog"} aria-modal={docked?undefined:true} aria-labelledby="catalog-title">
  <div className="catalog-heading"><BackButton onClick={onClose} disabled={busy}/><div><div className="eyebrow">{book.title} · 人物／術語／記憶</div><h2 id="catalog-title">名詞對應表</h2></div></div>
  {savedTerm&&!dirty&&<aside className="catalog-after-save" role="status"><b>已儲存「{savedTerm.source}」，既有譯文尚未變更</b><div className="flex"><button disabled={busy} onClick={onDismissSaved}>僅供後續使用</button>{savedTerm.kind!=='記憶'&&<button className="primary" disabled={busy} onClick={()=>onImpact(savedTerm)}>檢查既有譯文</button>}</div></aside>}
  {onReturnReading&&<button disabled={busy||dirty} onClick={onReturnReading}>返回原閱讀位置</button>}<p>這份對應表供翻譯與閱讀共用。儲存後用於之後的工作；既有譯稿可另做批次修改。</p>
  <div className="catalog-layout"><div className="catalog-browser"><div className="catalog-filters"><input aria-label="搜尋名詞對應表" value={query} placeholder="搜尋原文、譯名、別名或備註" onChange={e=>setQuery(e.target.value)}/><select aria-label="篩選詞條類型" value={kind} onChange={e=>setKind(e.target.value)}><option value="">全部類型</option><option>人物</option><option>術語</option><option>記憶</option></select></div>
   <div className="catalog-table"><table><thead><tr><th>類型</th><th>來源表記</th><th>核准譯名／記憶內容</th><th><span className="sr-only">編輯</span></th></tr></thead><tbody>{matching.map(t=><tr key={t.id} className={term.id===t.id?'selected':''}><td>{t.kind}</td><td>{t.source}<small>{t.aliases.join(' · ')}</small></td><td>{t.target}</td><td><button aria-label={'編輯 '+t.source} disabled={busy} onClick={()=>{if(onChoose(t))dialog.current.querySelector('[aria-label="核准譯名"]')?.focus();}}>編輯</button>{onLocate&&<button disabled={busy} aria-label={'查找出現位置 '+t.source} onClick={()=>onLocate(t)}>查找</button>}{onImpact&&t.kind!=='記憶'&&<button disabled={busy||dirty} onClick={()=>onImpact(t)}>預覽譯名影響</button>}</td></tr>)}</tbody></table>{!matching.length&&<p className="muted">沒有符合的詞條，可在編輯欄新增。</p>}</div>
   <small className="muted">{matching.length} 個詞條</small>
  </div><div className="catalog-detail"><TermForm onCancel={onCancel} term={term} onChange={onChange} onSave={onSave} onReset={onReset} busy={busy} dirty={dirty}/><p className="muted">未儲存的詞條修改會保留，重新開啟此視窗可繼續編輯。</p></div></div>
 </section></div>;
}
