import React,{useEffect,useId,useState} from 'react';

const fields=[
 ['input_budget_tokens','單次輸入預算','依字元上限自動計算'],
 ['output_reserve_tokens','預留輸出額度','4096'],
 ['context_window_tokens','模型上下文容量（自行指定）','未設定；不猜測模型容量'],
 ['max_total_input_tokens','每個模型任務累計輸入預算','依程式預設計算'],
];
const keys=[...fields.map(([key])=>key),'max_source_chars','max_integrity_rounds'];

export default function ContextBudgetSettings({value,onChange,initial=false}){
 const id=useId(),[preview,setPreview]=useState(null),[error,setError]=useState('');
 let localAdapter;
 if(initial&&value.backend==='chat'){
  if(['sakura','galtransl'].includes(value.output_mode))localAdapter=value.output_mode;
  else if(value.output_mode==='structured'){try{const url=new URL(value.base_url);if(url.protocol==='http:'&&['localhost','127.0.0.1','[::1]'].includes(url.hostname)&&url.port==='11434'&&url.pathname.replace(/\/$/,'')==='/v1')localAdapter='ollama_structured';}catch{}}
 }
 const serialized=JSON.stringify({...Object.fromEntries(keys.filter(key=>value[key]!==undefined).map(key=>[key,value[key]])),...(localAdapter?{local_adapter:localAdapter}:{})});
 useEffect(()=>{
  let active=true;setPreview(null);setError('');
  const timer=setTimeout(async()=>{
   try{const result=await window.epub.api('POST','/context/budget',JSON.parse(serialized));if(active)setPreview(result);}
   catch(e){if(active)setError(e.message);}
  },250);
  return()=>{active=false;clearTimeout(timer);};
 },[serialized]);
 function change(key,event){
  const next={...value};
  if(event.target.value==='')delete next[key];
  else {const number=event.target.valueAsNumber;if(!Number.isInteger(number))return;next[key]=number;}
  onChange(next);
 }
 return <fieldset aria-describedby={id+'-help'}>
  <legend>上下文預算</legend>
  <p id={id+'-help'} className="muted">留空會使用程式預設。預算目前採 UTF-8 位元組作保守估算；實際 Token 用量另依模型回報記錄。</p>
  {fields.map(([key,label,placeholder])=><label key={key} htmlFor={id+'-'+key}>{label}<input id={id+'-'+key} type="number" min="1" max="16000000" step="1" value={value[key]??''} placeholder={localAdapter&&key==='output_reserve_tokens'?String({sakura:2048,galtransl:4096,ollama_structured:1024}[localAdapter]):placeholder} onChange={event=>change(key,event)}/></label>)}
  <small>預留輸出額度用於安排輸入空間，本機轉接也會用於輸出上限。{initial?'累計輸入預算涵蓋同一次區塊初譯的所有片段與重試。':'累計輸入預算涵蓋同一窗口的補讀與重送；每個窗口獨立計算。'}</small>
  {error?<p role="alert">預算設定無效：{error}</p>:preview?<p role="status">有效輸入預算：{preview.effective_input_budget_tokens.toLocaleString()}；累計上限：{preview.max_total_input_tokens.toLocaleString()}。{preview.model_context_tokens===null?'模型容量未提供。':`${preview.local_adapter?'本機轉接實際設定容量':'自行指定容量'}：${preview.model_context_tokens.toLocaleString()}。`}</p>:<p role="status">正在計算有效預算…</p>}
 </fieldset>;
}
