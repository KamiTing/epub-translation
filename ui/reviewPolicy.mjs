export function reviewPolicy(value={}){
 const p={audit:true,recheck:true,adoption:'automatic',manual_scope:'changes_and_issues',review_mode:'human',max_repair_rounds:1,retry_unresolved:false,...value};
 if(!p.audit||!p.recheck||!p.sampling)delete p.sampling;
 if(p.review_mode==='machine'||!p.pause_at?.length)delete p.pause_at;
 return p;
}
export function confirmationScope(value){const p=reviewPolicy(value);return p.adoption==='automatic'?'issues':p.manual_scope==='all_units'?'all':'changes';}
export function chooseReviewMode(value,mode){return {...reviewPolicy(value),review_mode:mode,...(mode==='machine'?{adoption:'automatic',manual_scope:'changes_and_issues'}:{})};}
export function chooseConfirmationScope(value,scope){return {...reviewPolicy(value),review_mode:'human',adoption:scope==='issues'?'automatic':'manual',manual_scope:scope==='all'?'all_units':'changes_and_issues'};}
export function reviewPolicyLabel(value){const p=reviewPolicy(value);return p.review_mode==='machine'?'交由機器處理':`由我確認 · ${{issues:'只確認疑點',changes:'所有修改建議',all:'每一段'}[confirmationScope(p)]}`;}

export function requestExtra(policy,id,enabled){
 const p=reviewPolicy(policy);
 if(!p.sampling||!id)return p;
 const extra={...p.sampling.extra};
 if(enabled)extra[id]='使用者在翻譯工作區指定此段';else delete extra[id];
 return {...p,sampling:{...p.sampling,extra}};
}
