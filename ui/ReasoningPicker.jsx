import React from 'react';
const labels={none:'不啟用',minimal:'最低',low:'低',medium:'中',high:'高',xhigh:'很高',max:'最高',ultra:'極高',persistent:'持續',off:'關閉',on:'開啟',auto:'自動'};
export const levelLabel=value=>labels[value]||value||'未知';
export default function ReasoningPicker({value,models,busy,onChange,label='思考程度',selected=value.reasoning_effort||'auto',verified=[]}){
 if(value.backend==='convert')return null;
 if(value.backend==='external')return <span>由外部模型控制</span>;
 if(value.protocol==='llama_completion'||value.protocol==='ollama_generate')return <span>專用翻譯模板</span>;
 const reference=value.profile_role==='reference';
 if(!reference&&!['codex','antigravity'].includes(value.backend))
  return <span>{value.protocol==='basalt_chat'||value.protocol==='ollama_chat'?'初譯要求關閉思考':'服務預設'}</span>;
 const model=models.find(m=>m.id===value.model);
 const options=reference?verified:[...new Set((model?.efforts||[]).map(e=>typeof e==='string'?e:e.reasoningEffort).filter(Boolean))];
 const invalid=selected!=='auto'&&!options.includes(selected);
 if(!options.length&&!invalid)return <span className="muted">{busy?'正在查詢…':reference?'服務預設':'自動 · 尚無可驗證選項'}</span>;
 return <label className="effort-field">{label}
  <select aria-label={label} value={selected} disabled={busy} onChange={e=>onChange(e.target.value)}>
   <option value="auto">{model?.default_effort?'自動（預設'+levelLabel(model.default_effort)+'）':reference?'服務預設':'自動'}</option>
   {invalid&&<option value={selected} disabled>{levelLabel(selected)}（未驗證）</option>}
   {options.map(e=><option key={e} value={e}>{levelLabel(e)} · {e}</option>)}
  </select>
  {invalid&&!busy&&<small role="alert">尚未確認原選項，派送前會重新核對。</small>}
 </label>;
}
