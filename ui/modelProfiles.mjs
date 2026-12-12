const sessionKeys={};
export const translationDefaults={draft_policy:'reuse',backend:'codex',reasoning_effort:'auto',output_mode:'legacy',model:'',base_url:'http://127.0.0.1:1234/v1',api_key:'',local_only:false,conversion_policy:'taiwan_phrases',task:'translate'};
export const understandingDefaults={backend:'codex',reasoning_effort:'auto',output_mode:'legacy',model:'',base_url:'http://127.0.0.1:1234/v1',api_key:'',local_only:false,max_source_chars:80000,input_presentation:'markdown',instruction_role:'system',term_analysis:true};
export function loadProfile(role){
 const defaults=role!=='translation'?understandingDefaults:translationDefaults;
 if(role==='audit'&&!localStorage.getItem('model-profile:audit'))return {...loadProfile('understanding')};
 try{const saved=JSON.parse(localStorage.getItem('model-profile:'+role)||'{}');return {...defaults,...Object.fromEntries(Object.keys(defaults).filter(k=>k!=='api_key'&&k in saved).map(k=>[k,saved[k]])),api_key:sessionKeys[role]||''};}catch{return {...defaults};}
}
export function saveProfile(role,profile){
 if(profile.base_url){const url=new URL(profile.base_url);if(!['http:','https:'].includes(url.protocol)||url.username||url.password||url.hash||[...url.searchParams.keys()].some(k=>/key|token|auth|secret|password/i.test(k)))throw Error('服務網址不可包含憑證；請使用 API Key 欄位。');}

 sessionKeys[role]=profile.api_key||'';const {api_key,...safe}=profile;localStorage.setItem('model-profile:'+role,JSON.stringify(safe));
}
