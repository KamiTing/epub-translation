import React,{useEffect,useRef,useState} from 'react';
import {sessionClient} from './sessionStore.mjs';

const names={ja:'日文翻譯','zh-Hans':'簡中轉繁','zh-Hant':'繁中整理',mixed:'混合語言',und:'語言不明'};
export const routeName=language=>names[language]||'待指定';

export function useChapterLanguages(api,bid,ready){
 const [data,setData]=useState(null),[overrides,setOverrides]=useState({}),[retry,setRetry]=useState(0);
 const [error,setError]=useState(''),revision=useRef(0);
 const setup=sessionClient(api,'/books/'+bid+'/session/setup');
 useEffect(()=>{
  if(!ready||!bid)return;
  let live=true;
  setData(null);setError('');revision.current++;
  Promise.all([api('/books/'+bid+'/chapter-languages'),setup.load()]).then(([rows,s])=>{
   if(!live)return;
   setOverrides(s.data.language_overrides||{});setData({bid,rows});
  }).catch(e=>{if(live)setError(e.message);});
  return ()=>{live=false;};
 },[bid,ready,retry]);
 function change(chapter,value){
  const next={...overrides},seq=++revision.current;
  if(value)next[chapter]=value;else delete next[chapter];
  setOverrides(next);setError('');
  setup.patch({language_overrides:next}).catch(e=>{if(seq===revision.current)setError('語言選擇未保存。'+e.message);});
 }
 return {rows:data?.bid===bid?data.rows:null,overrides,change,error,retry:()=>setRetry(n=>n+1)};
}

export function languageSummary(data,ids){
 const set=ids&&new Set(ids);
 const rows=(data.rows||[]).filter(r=>!set||set.has(r.chapter)).map(r=>({...r,choice:data.overrides[r.chapter]||
  (r.confidence==='high'?r.detected:'')}));
 const counts={},missing=rows.filter(r=>!r.choice);
 for(const r of rows)if(r.choice)counts[r.choice]=(counts[r.choice]||0)+1;
 const blocked=!!data.error||!rows.length||!!missing.length;
 const multiple=Object.keys(counts).length>1;
 return {rows,counts,blocked,multiple,missing,local:!blocked&&!counts.ja,
   label:Object.entries(counts).map(([k,n])=>routeName(k)+' '+n+' 章').join(' · ')};
}

export default function ChapterLanguage({languages,summary,chapters,draftOnly=false,busy=false}){
 const [showAll,setShowAll]=useState(false),[filter,setFilter]=useState(''),[limit,setLimit]=useState(20);
 const {rows,missing,label}=summary;
 if(languages.error)return <p role="alert">無法確認語言。{languages.error} <button onClick={languages.retry}>重新讀取</button></p>;
 if(!languages.rows)return <small>正在本機判斷章節語言…</small>;
 if(!rows.length)return null;
 const byId=new Map(chapters.map(c=>[c.id,c.title]));
 const title=r=>'第 '+(r.chapter+1)+' 章 · '+(byId.get(r.chapter)||'');
 const filtered=(missing.length&&!showAll?missing:rows).filter(r=>title(r).includes(filter));
 return <div className="language-check" aria-label="語言與處理方式">
  <div><strong>{label}</strong>{!!missing.length&&<span role="alert">還有 {missing.length} 章需指定語言</span>}
   <button aria-expanded={showAll} onClick={()=>{setShowAll(!showAll);setFilter('');setLimit(20);}}>{showAll?'收起語言設定':'逐章指定語言'}</button>
  </div>
  {!!summary.counts.ja&&!!(summary.counts['zh-Hans']||summary.counts['zh-Hant'])&&
    <small>只有日文章節使用模型。簡體與繁體章節只在本機處理。</small>}
  {draftOnly&&summary.multiple&&<p role="alert">「只翻譯」每次限一種語言。請分章處理，或切回「翻譯並校對」逐章分流。</p>}
  {(showAll||!!missing.length)&&<div className="language-options">
   {!!missing.length&&<p>有些章節混有其他語言、樣本不足或與書籍標示不符。請查看下方段落。選擇日文會將本章交給模型，未指定前不會外送。</p>}
   {showAll&&rows.length>10&&<input type="search" placeholder="搜尋章名或章次" aria-label="搜尋章名或章次" value={filter} onChange={e=>{setFilter(e.target.value);setLimit(20);}}/>}
   {filtered.slice(0,limit).map(r=><div className="language-option" key={r.chapter}>
    <label>{title(r)}
     <select aria-label={'第 '+(r.chapter+1)+' 章語言'} disabled={busy} value={languages.overrides[r.chapter]||''} onChange={e=>languages.change(r.chapter,e.target.value)}>
      <option value="">{r.confidence==='high'?'自動 · '+routeName(r.detected):'待指定 · '+routeName(r.detected)}</option>
      <option value="ja">日文 · 交給模型</option><option value="zh-Hans">簡中 · 本機轉繁</option><option value="zh-Hant">繁中 · 保留原文</option>
     </select>
    </label>
    {r.evidence?.length?r.evidence.map((hit,i)=><blockquote key={i}>
     <small>第 {hit.paragraph} 段{hit.offset>0?' · 第 '+(hit.offset+1)+' 字起':''} · {({ja:'日文','zh-Hans':'簡中','zh-Hant':'繁中',zh:'中文',mixed:'混合',und:'待判斷'})[hit.language]}</small>
     <div>{hit.text}</div>
    </blockquote>):r.samples.map((text,i)=><blockquote key={i}>{text}</blockquote>)}
   </div>)}
   {filtered.length>limit&&<button onClick={()=>setLimit(n=>n+20)}>顯示更多章節</button>}
  </div>}
 </div>;
}
