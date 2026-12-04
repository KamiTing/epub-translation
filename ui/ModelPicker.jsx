import React,{useState} from 'react';

// A select always exposes the entire catalog; a datalist filters by the current ID.
export default function ModelPicker({models,value,onChange}){
 const[manual,setManual]=useState(false);
 const unique=[...new Map(models.map(m=>[m.id,m])).values()];
 const custom=manual||!unique.length||!!value&&!unique.some(m=>m.id===value);
 return <div className="model-picker">
  {!!unique.length&&<label>模型<select aria-label="可用模型" value={custom?'custom':'model:'+value} onChange={e=>{if(e.target.value==='custom'){setManual(true);}else{setManual(false);onChange(e.target.value.slice(6));}}}>
   {!value&&!custom&&<option value="model:" disabled>請選擇模型</option>}
   {unique.map(m=><option key={m.id} value={'model:'+m.id} data-model-id={m.id}>{m.name&&m.name!==m.id?m.name+' · '+m.id:m.id}</option>)}
   <option value="custom">手動輸入模型 ID…</option>
  </select></label>}
  {custom&&<label>{unique.length?'手動模型 ID':'模型 ID'}<input aria-label="模型名稱" value={value} autoComplete="off" onChange={e=>onChange(e.target.value)} placeholder="輸入模型 ID，或先取得模型清單"/></label>}
  <small className="muted">{unique.length?`可用模型：${unique.length} 個`:'尚未取得清單，可按「重新取得模型」或手動輸入。'}</small>
 </div>;
}

// Kept in memory only. API credentials distinguish catalogs but are never persisted.
export function modelCatalogKey(config){
 return config.backend==='codex'?'codex':JSON.stringify([config.backend,config.base_url?.trim().replace(/\/+$/,''),config.api_key||'',!!config.local_only]);
}
