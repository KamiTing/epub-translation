import React from 'react';

export default function McpUsage({rows}){
 const unique=new Map(rows.filter(r=>r.request&&(r.mcp_delivery?.recorded||r.mcp_delivery?.blocked_calls)).map(r=>[r.request,r.mcp_delivery]));
 const http=rows.map(row=>row.data?.http_input).filter(Boolean);
 if(!unique.size&&!http.length)return null;
 const replies=http.filter(r=>r.state==='reply');
 const initial=replies.filter(r=>r.round===1);
 const later=replies.filter(r=>r.round>1);
 const kb=list=>(list.reduce((sum,r)=>sum+(r.body_bytes||0),0)/1024).toFixed(1);
 const blocked=[...unique.values()].reduce((sum,v)=>sum+(v.blocked_calls||0),0);
 const sum=key=>[...unique.values()].reduce((n,x)=>n+(x[key]||0),0);
 const tools=new Map();
 for(const record of unique.values())for(const row of record.tools){
  const total=tools.get(row.tool)||{calls:0,response_bytes:0,repeated_calls:0,repeated_bytes:0};
  for(const key of Object.keys(total))total[key]+=row[key];tools.set(row.tool,total);
 }
 const names={epub_get_assignment:'取得任務',epub_get_context:'取得背景',epub_get_review_text:'閱讀正文',epub_review_source:'補讀原文',epub_review_search:'搜尋原文',epub_review_memory:'補讀跨章記憶',epub_get_tool_page:'大型結果分頁',epub_get_job_status:'確認保存狀態'};
 return <details><summary>交付量與重複讀取</summary>
  {http.length>0&&<>
   <p>API 已收到回覆的首輪請求 {initial.length} 次，共 {kb(initial)} KB。後續請求 {later.length} 次，共 {kb(later)} KB。</p>
   <small>另有 {http.filter(r=>r.state==='rejected').length} 次遭拒或回覆無效、{http.filter(r=>r.state==='unknown').length} 次結果未知。大小按實際請求本文計算，費用與 Token 請看模型回報。</small>
  </>}
  {unique.size>0&&<>
  <p>MCP 共 {unique.size} 個工作請求。另有 {blocked} 次讀取因輸入檢查受阻，未計入成功交付。</p>
  <p>已確認寫出 {sum('confirmed_calls')} 次，{(sum('written_bytes')/1024).toFixed(1)} KiB，工具等待 {(sum('elapsed_ms')/1000).toFixed(2)} 秒。待回執 {sum('pending_calls')} 次，寫出失敗 {sum('failed_calls')} 次。</p>
  <p className="muted">資料本體 {(sum('data_bytes')/1024).toFixed(1)} KiB，工具參數 {(sum('argument_bytes')/1024).toFixed(1)} KiB，封裝預留 {(sum('reserved_bytes')/1024).toFixed(1)} KiB。補讀 {sum('lookup_calls')} 次。舊版估算 {sum('legacy_calls')} 次，僅核心估算 {sum('estimated_calls')} 次。表中有回執時採寫出量，其餘採預留估算。寫出只代表橋接程式已送出，無法證明模型完整讀取。工具次數、模型呼叫、Token 和費用分開計算。</p><table><thead><tr><th>工具</th><th>交付次數</th><th>回覆 KiB</th><th>重複次數</th><th>重複交付 KiB</th></tr></thead><tbody>{[...tools].map(([tool,total])=><tr key={tool}><td>{names[tool]||tool}</td><td>{total.calls}</td><td>{(total.response_bytes/1024).toFixed(1)}</td><td>{total.repeated_calls}</td><td>{(total.repeated_bytes/1024).toFixed(1)}</td></tr>)}</tbody></table></>}</details>;
}
