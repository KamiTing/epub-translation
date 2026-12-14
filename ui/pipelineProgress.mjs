const names={translate:'初譯',understand:'長篇理解',audit:'審核',recheck:'複查',resolve:'自動處理疑點',apply:'等待套用校對稿',done:'處理結束'};
export function selectionLabel(s){
 return `複查 ${s.required}/${s.total} 段（必查 ${s.mandatory}、抽查 ${s.sampled}、擴查 ${s.expanded}） · 未列入 ${s.skipped} 段`;
}
export function outcomeText(chapter){
 const p=chapter.progress;
 if(!p)return '';
 const parts=[`已套用 ${p.applied} 段`,`沿用 ${p.reused} 段${p.human_reused?`（人工確認／處置 ${p.human_reused} 段）`:""}`,`未通過 ${p.not_passed} 段`];
 if(p.personal_remaining)parts.push('待親閱 '+p.personal_remaining+' 段');
 if(p.products?.dependent)parts.push(p.products.dependent+' 段譯法待判');
 if(p.selection)parts.push(selectionLabel(p.selection));
 if(p.selection?.recheck_due)parts.push(`先前沿用稿待補查 ${p.selection.recheck_due} 段`);
 if(p.selection?.protected_notices)parts.push(`保留人工定案 ${p.selection.protected_notices} 段`);
 if(p.skipped_rechecks&&!p.selection)parts.push(`沿用僅經首查 ${p.skipped_rechecks} 段`);
 if(p.skipped_rechecks>p.selection?.skipped)parts.push(`另沿用僅經首查 ${p.skipped_rechecks-p.selection.skipped} 段`);
 if(p.awaiting_confirmation)parts.push(`待人工確認 ${p.awaiting_confirmation} 段（已保護）`);
 if(p.unchanged_passed)parts.push(`本次通過、不需修改 ${p.unchanged_passed} 段`);
 if(p.protected)parts.push(`人工稿／編輯保留 ${p.protected} 段`);
 if(p.pending_units>p.not_passed)parts.push(`譯稿待處理共 ${p.pending_units} 段`);
 if(p.products?.memory==='resolving')parts.push('記憶判定中');
 else if(p.pending_relationships)parts.push(`${p.review_mode==='machine'?'保留關係疑點':'關係待確認'} ${p.pending_relationships} 項`);
 if(p.machine_warnings)parts.push(`機器保留疑點 ${p.machine_warnings} 段（不阻擋接續）`);
 return parts.join(' · ');
}
export function pipelineProgress(chapter){
 if(!chapter)return '依保存進度接續';
 if(chapter.result?.local_language)return (chapter.result.local_language==='zh-Hant'?'繁中整理':'本機轉繁')+(chapter.state==='completed'?'完成':'仍有待處理項目')+' · 未呼叫模型'+(chapter.progress?.awaiting_confirmation?` · 待人工確認 ${chapter.progress.awaiting_confirmation} 段（已保護）`:'');
 const name=names[chapter.stage]||chapter.stage;
 if(chapter.stage==='apply'&&chapter.progress?.review_mode==='human'&&chapter.progress?.adoption==='manual')return `整理人工確認項目 · ${outcomeText(chapter)}`;
 if(chapter.stage==='apply')return chapter.progress?`等待套用校對稿 ${chapter.progress.waiting_apply} 段 · ${outcomeText(chapter)}`:name;
 if(chapter.stage==='done'&&chapter.state==='completed_with_warnings')return `自動處理完成，尚有疑點 · ${outcomeText(chapter)}`;
 if(chapter.stage==='done'&&chapter.state==='completed'&&chapter.progress?.skipped_rechecks){
  return `依抽查設定完成，${chapter.progress.skipped_rechecks} 段僅經首查 · ${outcomeText(chapter)}`;
 }
 if(chapter.stage==='done')return `${chapter.state==='completed'?(chapter.progress?.human_reused?'本章已完成，含人工處置':chapter.progress?.check_count===0?'依設定完成，未經模型檢查':'本章所選模型檢查通過'):'本章仍待處理'}${chapter.progress?' · '+outcomeText(chapter):''}`;
 const disputes=chapter.progress?.graph_resolution;
 if(disputes){
  const p=chapter.progress?.products;
  const prefix=p?'正文 '+p.ready+'/'+p.total+' 段可用 · ':'';
  if(disputes.complete)return prefix+'人物與關係判定已保存 · 待確認 '+disputes.held+' 項';
  const parts=Object.entries(disputes.counts).map(([stage,n])=>(stage==='audit'?'審核':'複查')+' '+n+'/'+disputes.total+' 項');
  return prefix+'人物與關係 · '+parts.join(' · ')+' · 已保存 '+disputes.batches+' 批'+(disputes.held?' · 保留 '+disputes.held+' 項':'');
 }
 const scope=chapter.review_scope;
 const windows=chapter.progress?.windows;
 if(windows?.selection)return `${selectionLabel(windows.selection)} · 已判定 ${windows.check_completed}/${windows.check_total} 項 · 未完成 ${windows.check_remaining} 項`;
 if(windows?.check_total!=null)return `${name} · 已判定 ${windows.check_completed}/${windows.check_total} 項${windows.check_remaining?` · 尚有 ${windows.check_remaining} 項未完成`:' · 正在整合本階段判定'}${windows.replanned?` · ${windows.replanned} 個輸出窗口已重新分小`:''}`;
 if(windows?.total>1)return `${name} · 已保存 ${windows.completed}/${windows.total} 個窗口${windows.remaining?` · 尚有 ${windows.remaining} 個未完成`:' · 正在整合本階段判定'}`;
 if(!scope||!['understand','audit','recheck','apply'].includes(chapter.stage))return name;
 return `${scope.reused?'局部':''}${name} · 處理 ${scope.processing} 段、沿用 ${scope.reused} 段${chapter.progress?.not_passed?' · 目前未通過 '+chapter.progress.not_passed+' 段':''}`;
}
