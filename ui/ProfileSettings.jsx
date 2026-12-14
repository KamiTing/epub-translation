import React,{useEffect,useRef,useState} from 'react';
import AntigravityLogin from './AntigravityLogin.jsx';
import ModelPicker from './ModelPicker.jsx';
import ReasoningPicker,{levelLabel} from './ReasoningPicker.jsx';
import ContextBudgetSettings from './ContextBudgetSettings.jsx';
import {changeModel,changeOutput,destination,presetFor,presetKey,presets,roles,tag,titles} from './modelProfiles.mjs';
import './modelSettings.css';

const api=(path,body)=>window.epub.api(body===undefined?'GET':'POST',path,body);
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const labels={llama:'自訂 llama.cpp',sakura:'Sakura 14B · NVFP4',galtransl:'GalTransl 4B · Q6',basalt:'Basalt · Qwen4',codex:'Codex',antigravity:'Antigravity · 自動派送',
 chat:'OpenAI 相容 Chat',responses:'OpenAI Responses',external:'外部 MCP · 手動領取',convert:'僅簡中轉繁'};
const options={
 translation:['sakura','galtransl','basalt','codex','antigravity','chat','responses','external','convert'],
 understanding:['codex','antigravity','chat','responses','external'],
 audit:['antigravity','codex','chat','responses','external'],reference:['basalt']
};
const summaries={
 translation:'日文使用所選模型。簡中在本機轉繁，繁中直接整理。',
 understanding:'建議選 Sol 或 Astra。複查共用模型，可另設思考程度。',
 audit:'獨立檢查譯文與關係。停用審核時不派送。',
 reference:'獨立於初譯。只在選擇段落並確認後，才會交給本機模型。'
};
const waitCancel=id=>api('/models/test/'+id+'/cancel',{}).catch(()=>{});
const seconds=ms=>ms==null?'未知':(ms/1000).toFixed(2)+' 秒';

function TestResult({result}){
 const stats=result?.metrics;
 if(!stats)return null;
 return <div className="model-test-result">
  {result.probes?.map(p=><small key={p.sent}>{p.sent==='off'?'關閉':'開啟'}要求 · {p.reasoning_visible?'有思考欄位內容':'未見思考內容'} · 服務回報強度 {p.reported||'未知'}</small>)}
  <small>排隊 {seconds(stats.queue_ms)} · 載入與核對 {seconds(stats.load_ms)} · 釋放 {seconds(stats.release_ms)} · 共 {seconds(stats.total_ms)}</small>
  <small>首次回應 {seconds(stats.first_byte_ms)} · 首個正文片段 {seconds(stats.first_token_ms)}{stats.first_token_ms==null?'（服務未回傳可計時的串流）':''}</small>
  {stats.verified_model&&<small>{stats.owner==='external'?'沿用外部服務，未停止':'工房啟動'} · {stats.verified_model}</small>}
 </div>;
}

export function ProfileCard({role,value,onChange}){
 const [models,setModels]=useState([]),[status,setStatus]=useState(''),[busy,setBusy]=useState(''),[result,setResult]=useState(null);
 const generation=useRef(0),ticket=useRef(''),id=presetKey(value);
 const reference=role==='reference',draft=role==='translation',long=role==='understanding';
 const subscription=['codex','antigravity'].includes(value.backend);
 const special=!!value.service_kind;
 const native=['ollama_chat','ollama_generate'].includes(value.protocol);
 const http=['chat','responses'].includes(value.backend);
 const canLaunch=special&&presets[id]?.model===value.model&&value.local_only&&
    presets[id].base_url===value.base_url?.replace(/\/+$/,'');
 function abort(){
  generation.current++;
  if(ticket.current)waitCancel(ticket.current);
  ticket.current='';
 }
 function stop(){
  abort();setBusy('');setStatus('已停止等待。已送出的本機請求會在結束後釋放資源。');
 }
 function change(patch){
  abort();setBusy('');setResult(null);setStatus('設定已變更，尚未驗證。');setModels([]);
  onChange(changeModel(role,value,patch));
 }
 function choose(key){
  abort();setBusy('');setModels([]);setResult(null);setStatus('');
  onChange(presetFor(role,key,value));
 }
 async function connect(login=false){
  const attempt=++generation.current;
  setBusy('catalog');setModels([]);setStatus('正在取得模型…');
  try{
   if(login){
    const r=await window.epub.login();
    if(attempt!==generation.current)return;
    if(!r.logged_in){
     setStatus('等待瀏覽器登入，完成後會重新取得模型。');
     const deadline=Date.now()+600000;
     let logged=false;
     while(Date.now()<deadline&&attempt===generation.current){
      await sleep(2000);
      if(attempt!==generation.current)return;
      if((await api('/codex/status')).logged_in){logged=true;break;}
     }
     if(!logged)throw Error('等待登入逾時，請重新登入。');
    }
   }
   if(attempt!==generation.current)return;
   const r=await api('/models',value);
   if(attempt!==generation.current)return;
   if(subscription&&!r.logged_in)throw Error(r.message||'尚未確認登入，請登入後重新取得模型。');
   const list=r.models||[];
   setModels(list);
   setStatus(value.model&&list.length&&!list.some(m=>m.id===value.model)?
    '清單不含已選模型。請重新選擇，工房不會切換至其他模型。':
    r.message||(subscription?'已取得 '+list.length+' 個可用模型。':'已取得模型清單，尚未測試輸出格式。'));
  }catch(e){if(attempt===generation.current)setStatus('無法確認連線。'+e.message);}
  finally{if(attempt===generation.current)setBusy('');}
 }
 useEffect(()=>{
  const initial=generation.current;
  const timer=subscription?setTimeout(()=>{if(initial===generation.current)connect();},280):null;
  return ()=>{clearTimeout(timer);abort();};
 },[value.backend,subscription?value.model:null]);
 async function test(){
  const attempt=++generation.current;
  setBusy('test');setResult(null);setStatus('等待本機資源…');
  try{
   const {id}=await api('/models/test',value);
   if(attempt!==generation.current){waitCancel(id);return;}
   ticket.current=id;
   while(attempt===generation.current){
    const state=await api('/models/test/'+id);
    if(attempt!==generation.current)return;
    setStatus(state.message);
    if(state.done){ticket.current='';setResult(state);return;}
    await sleep(400);
   }
  }catch(e){if(attempt===generation.current){if(ticket.current)waitCancel(ticket.current);ticket.current='';setStatus('測試失敗。'+e.message);}}
  finally{if(attempt===generation.current)setBusy('');}
 }
 const set=p=>onChange(tag(role,{...value,...p}));
 const apiMode=mode=>{
  abort();setBusy('');setResult(null);setStatus('輸出格式已變更，請重新測試。');
  onChange(changeOutput(role,value,mode));
 };
 return <article className="setup-card role-profile" data-role={role}>
  <div className="role-main">
   <div className="role-lead">
    <h2>{titles[role]}</h2>
    {reference?<strong>{labels.basalt}</strong>:<select aria-label={titles[role]+'服務'} value={id} onChange={e=>choose(e.target.value)}>
      {id==='llama'&&<option value="llama">{labels.llama}</option>}
      {options[role].map(k=><option key={k} value={k}>{labels[k]}</option>)}
    </select>}
   </div>
   <div className="role-selection">
    {special?<div className="role-id"><small>本機模型</small>{value.model}</div>:!['external','convert'].includes(value.backend)&&
     <ModelPicker key={value.backend} models={models} value={value.model} allowManual={value.backend!=='antigravity'}
       onChange={model=>{if(subscription)change({model});else onChange(changeModel(role,value,{model}));}}/>}
    <small className="model-destination">{destination(value)}</small>
   </div>
   <div className="role-reason">
    <ReasoningPicker value={value} models={models} busy={!!busy} verified={result?.efforts||[]} onChange={reasoning_effort=>set({reasoning_effort})}/>
    {long&&value.recheck_effort&&<small>複查另設為 {levelLabel(value.recheck_effort)}</small>}
    {value.backend==='external'&&<small>需在外部對話領取工作，工房等候最多 20 分鐘。</small>}
   </div>
  </div>
  {status&&(status.includes('無法')||status.includes('不含'))&&<small role="alert">{status}</small>}
  {long&&value.backend==='codex'&&!value.model&&<small>請選擇 Sol、Astra 或其他可用模型。</small>}
  {reference&&<div className="reference-preview"><b>測試範圍</b> · 僅本機 JSON · 讀取 0 卷 · 外送 0 段 · 引用 0 筆
   <small>本機測試只使用固定算式。到系列的「來源與對照」選擇人物與術語，再選取要分析的段落。</small></div>}
    {draft&&<label>初譯的繁中轉換<select value={value.conversion_policy} onChange={e=>set({conversion_policy:e.target.value})}>
     <option value="taiwan_phrases">OpenCC · 簡中書轉字形與用詞</option><option value="glyphs">OpenCC · 只轉字形</option>
     <option value="breeze">Breeze2 Q4 · 日文專用初譯、簡中書</option>
     <option value="breeze_mixed">Breeze2 Q4 · 也整理繁中來源的混合稿</option>
    </select></label>}
    {draft&&<small className="muted">{value.conversion_policy?.startsWith('breeze')?'本機逐章轉換 Sakura、GalTransl 的中間稿與簡中原稿。會切換模型，可能改變語意，請核對譯名。其他日文模型維持原流程。':'Sakura、GalTransl 一律使用 OpenCC 字形轉換。'}</small>}
  <details className="role-detail">
  <summary>{long?'進階設定與複查思考程度':special?'進階設定與本機測試':'連線與進階設定'}</summary>
   <p>{summaries[role]}</p>
  <div className="role-actions">
   {!['convert','external'].includes(value.backend)&&<>
    <button disabled={!!busy} onClick={()=>connect()}>{special?'查詢運行狀態':'重新取得模型'}</button>
    {special&&<button disabled={!!busy} onClick={test}>{canLaunch?'啟動並測試':'測試已啟動的服務'}</button>}
    {!!busy&&<button onClick={stop}>{busy==='test'?'取消測試':'停止等待'}</button>}
    {value.backend==='antigravity'&&<AntigravityLogin onComplete={()=>connect()}/>}
    {value.backend==='codex'&&<button disabled={!!busy} onClick={()=>connect(true)}>登入 Codex</button>}
   </>}
   <small role="status">{status.includes('無法')||status.includes('不含')?'':status||(special?'查詢不載入權重。測試只用內建樣本。':'')}</small>
  </div>
  <TestResult result={result}/>

   <div className="role-fields">
    {long&&subscription&&<div>
     <label className="checkbox"><input type="checkbox" checked={value.recheck_effort!==undefined}
      onChange={e=>{const next={...value};if(e.target.checked)next.recheck_effort=value.reasoning_effort||'auto';else delete next.recheck_effort;onChange(next);}}/>複查另設思考程度</label>
     {value.recheck_effort!==undefined&&<ReasoningPicker value={value} models={models} busy={!!busy} label="複查思考程度"
       selected={value.recheck_effort} onChange={recheck_effort=>set({recheck_effort})}/>}
    </div>}
    {http&&<label>服務網址<input aria-label={role+' API網址'} value={value.base_url} onChange={e=>change({base_url:e.target.value})}/></label>}
    {http&&!reference&&<>
     <label>API Key（只留本次記憶體）<input type="password" autoComplete="off" value={value.api_key||''} onChange={e=>change({api_key:e.target.value})}/></label>
     {special&&<label>本機模型 ID<input value={value.model} onChange={e=>change({model:e.target.value})}/></label>}
     <label>模型輸出格式<select value={value.output_mode} onChange={e=>apiMode(e.target.value)}>
      <option disabled={native} value="legacy">既有 JSON 提示詞</option><option value="structured">結構化 JSON</option>
      {draft&&<><option disabled={native} value="plain">純文字逐行驗證</option>{value.backend==='chat'&&value.service_kind!=='basalt'&&<><option value="galtransl">GalTransl 專用轉接</option><option value="sakura">Sakura v2 專用轉接</option></>}</>}
     </select></label>
     {native&&<small>原生 Chat 只支援結構化 JSON。要改用一般 JSON 或純文字，請先切換通訊協定。</small>}
     {draft&&value.backend==='chat'&&value.protocol!=='basalt_chat'&&['sakura','galtransl','structured'].includes(value.output_mode)&&
      <label>通訊協定<select value={value.protocol} onChange={e=>change({protocol:e.target.value,local_only:true})}>
       {value.output_mode==='structured'?<><option value="openai_chat">OpenAI Chat Completions</option><option value="ollama_chat">Ollama 原生 Chat</option></>:
        <><option value="llama_completion">llama.cpp Completion</option><option value="ollama_generate">Ollama 原生 Generate</option></>}
      </select></label>}
     {!special&&['openai_chat','openai_responses'].includes(value.protocol)&&<label className="checkbox"><input type="checkbox" checked={value.local_only} onChange={e=>change({local_only:e.target.checked})}/>僅本機端點</label>}
    </>}
    {draft&&value.backend!=='convert'&&<label>單獨執行的工作類型<select value={value.task} onChange={e=>set({task:e.target.value})}>
     <option value="translate">初譯／重新翻譯</option><option value="proofread">校對既有稿</option>
    </select></label>}
    {!draft&&!reference&&<>
     <label className="checkbox"><input type="checkbox" aria-label="分析詞語候選" checked={value.term_analysis??true} onChange={e=>set({term_analysis:e.target.checked})}/>整合初譯名詞與本機詞頻線索</label>
     <label>每個窗口的字元上限<input type="number" min="1000" max="400000" value={value.max_source_chars} onChange={e=>set({max_source_chars:Number(e.target.value)})}/></label>
     <label>模型閱讀格式<select value={value.input_presentation} onChange={e=>set({input_presentation:e.target.value})}><option value="markdown">Markdown</option><option value="json">JSON</option></select></label>
     {http&&<label>API 規則訊息<select value={value.instruction_role} onChange={e=>set({instruction_role:e.target.value})}><option value="system">獨立 system 規則</option><option value="compat">相容模式</option></select></label>}
    </>}
   </div>
   <p className="muted">{special&&(value.service_kind==='basalt'?'Basalt':'llama.cpp')+' · 本機排隊與模型核對 · '}協定 {value.protocol} · 模板 {value.prompt_template} · 輸出 {value.output_contract}</p>
   {!reference&&value.backend!=='convert'&&<ContextBudgetSettings value={value} onChange={onChange} initial={draft}/>}
  </details>
 </article>;
}

export function ProfileEditor({profiles,setProfiles,referenceOnly=false}){
 return <div className="setup-models model-role-rows">
  {(referenceOnly?['reference']:roles).map(role=><ProfileCard key={role} role={role} value={profiles[role]}
    onChange={value=>setProfiles(p=>({...p,[role]:value}))}/>)}
 </div>;
}
