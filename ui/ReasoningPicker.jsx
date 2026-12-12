import React from 'react';
const labels={none:'不啟用',minimal:'最低',low:'低',medium:'中',high:'高',xhigh:'很高',max:'最高',ultra:'極高'};
export default function ReasoningPicker({value,models,busy,onChange}){
 if(value.backend==='convert')return null;
 if(value.backend==='external')return <p className="muted">思考程度請在 Antigravity 設定，MCP 無法代為切換。</p>;
 if(!['codex','antigravity'].includes(value.backend))return <p className="muted">此 API 連線目前未提供可驗證的思考程度清單，保留既有推論設定。</p>;
 const model=models.find(m=>m.id===value.model);
 const options=[...new Set((model?.efforts||[]).map(e=>typeof e==='string'?e:e.reasoningEffort).filter(Boolean))];
 const selected=value.reasoning_effort||'auto',invalid=selected!=='auto'&&!options.includes(selected);
 return <label>思考程度<select aria-label="思考程度" value={selected} disabled={busy||!options.length} onChange={e=>onChange(e.target.value)}><option value="auto">自動（{model?.default_effort?`模型預設：${labels[model.default_effort]||model.default_effort}`:'依模型能力選擇'}）</option>{invalid&&<option value={selected} disabled>{selected}（尚未驗證或已不支援）</option>}{options.map(e=><option key={e} value={e}>{labels[e]||e} · {e}</option>)}</select><small>{options.length?'選項由目前模型回報；初譯、長篇理解／複查與審核可分別設定。':busy?'正在讀取模型能力…':'請取得模型清單並選擇模型；未回報能力時不猜測選項。'}</small></label>;
}