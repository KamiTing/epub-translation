import React,{useEffect,useState} from 'react';
import {repairView,occurrences,surroundings} from './repairSelection.mjs';

export function RepairPositions({view,quote,hits,chosen,onPick}){
 const [page,setPage]=useState(0);
 useEffect(()=>setPage(Math.max(0, Math.floor(hits.indexOf(chosen)/5))),[quote,chosen]);
 const current=page*5<hits.length?page:0;
 return <div className="repair-hits" role="group" aria-label="選擇修正位置">
  <strong>{chosen==null?'請選擇要修正的那一處':'只修改第 '+(hits.indexOf(chosen)+1)+' 處'} · 共 {hits.length} 處</strong>
  {hits.slice(current*5,current*5+5).map((pos,i)=>{
   const {left,right}=surroundings(view.text,pos,quote);
   return <button key={pos} aria-pressed={pos===chosen} type="button"
     disabled={!view.range(pos,pos+quote.length)} onClick={()=>onPick(pos)}>
    <span>第 {current*5+i+1} 處</span><span>{left}<mark>{quote}</mark>{right}</span>
   </button>;
  })}
  {hits.length>5&&<div className="flex"><button disabled={!current} onClick={()=>setPage(current-1)}>上五處</button><button disabled={(current+1)*5>=hits.length} onClick={()=>setPage(current+1)}>下五處</button></div>}
 </div>;
}

export function FindingPosition({finding,api,onConfirm,disabled}){
 const [unit,setUnit]=useState(null),[at,setAt]=useState(null),[error,setError]=useState('');
 const quote=finding.data.before;
 const view=repairView(unit);
 const hits=occurrences(view.text,quote);
 const range=at==null?null:view.range(at,at+quote.length);
 return <div>
  {unit?<><RepairPositions view={view} quote={quote} hits={hits} chosen={at} onPick={setAt}/>
   {!hits.length&&<p>原句無法對應目前選稿，請開啟區塊重新框選。</p>}
   <button disabled={disabled||!range} onClick={()=>onConfirm(range)}>確認這一處</button>
  </>:<button disabled={disabled} onClick={async()=>{
    try{setUnit(await api('/units/'+finding.unit));}catch(e){setError(e.message);}
  }}>原句重複，選擇修正位置</button>}
  {error&&<p role="alert">{error}</p>}
 </div>;
}
