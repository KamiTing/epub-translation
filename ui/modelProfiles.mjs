// The four settings share a UI, never a job or credential namespace.
const sessionKeys=new Map();
export const roles=['translation','understanding','audit','reference'];
export const titles={translation:'初譯',understanding:'長篇理解／複查',audit:'審核',reference:'參考譯本提取'};
export const presets={
 sakura:{backend:'chat',protocol:'llama_completion',model:'sakura-14b-v2-nvfp4-fp8attn-q8embd.gguf',base_url:'http://127.0.0.1:8080/v1',output_mode:'sakura',context_window_tokens:4096,output_reserve_tokens:2048,local_only:true},
 galtransl:{backend:'chat',protocol:'llama_completion',model:'galtransl',base_url:'http://127.0.0.1:18081/v1',output_mode:'galtransl',context_window_tokens:8192,output_reserve_tokens:4096,local_only:true},
 basalt:{backend:'chat',protocol:'basalt_chat',model:'qwen4-mtp:128k',base_url:'http://127.0.0.1:11441/v1',output_mode:'structured',context_window_tokens:32768,output_reserve_tokens:2048,local_only:true},
 codex:{backend:'codex',protocol:'codex_mcp',model:'',local_only:false},
 antigravity:{backend:'antigravity',protocol:'antigravity_acp',model:'gemini-4-neon',local_only:false},
 external:{backend:'external',protocol:'external_mcp',model:'antigravity',local_only:false},
 chat:{backend:'chat',protocol:'openai_chat',model:'',base_url:'http://127.0.0.1:1234/v1',output_mode:'structured',local_only:true},
 responses:{backend:'responses',protocol:'openai_responses',model:'',base_url:'http://127.0.0.1:1234/v1',output_mode:'structured',local_only:true},
 convert:{backend:'convert',protocol:'local_text',model:'',local_only:true}
};
export const presetsFor={translation:'sakura',understanding:'codex',audit:'antigravity',reference:'basalt'};
const common={backend:'codex',model:'',reasoning_effort:'auto',output_mode:'legacy',base_url:'',api_key:'',local_only:false};
const long={max_source_chars:80000,input_presentation:'markdown',instruction_role:'system',term_analysis:true};
const draft={draft_policy:'reuse',conversion_policy:'taiwan_phrases',task:'translate'};
function base(role){
 return {...common,...(role==='translation'?draft:role==='reference'?{}:long)};
}
export function tag(role,profile){
 const p={...profile,profile_role:role},mode=p.output_mode;
 if(p.protocol==='basalt_chat')p.service_kind='basalt';
 else if(p.protocol==='llama_completion')p.service_kind='llama_cpp';
 else if(p.protocol!=='openai_chat'||p.service_kind!=='llama_cpp')delete p.service_kind;
 p.prompt_template=p.backend==='convert'?'local_text':role==='reference'?'reference':role!=='translation'?'review':
   mode==='galtransl'?'galtransl':mode==='sakura'?'sakura_v2':'draft';
 p.output_contract=p.backend==='convert'?'text':mode==='structured'?'schema':mode==='legacy'?'json':'lines';
 if(role!=='understanding')delete p.recheck_effort;
 return p;
}
export function presetFor(role,key=presetsFor[role],prior={}){
 if(!presets[key]||role==='reference'&&key!=='basalt')throw Error('不支援的模型角色。');
 const p={...base(role),...presets[key]};
 if(role==='translation'){
  p.draft_policy=prior.draft_policy||'reuse';
  p.conversion_policy=prior.conversion_policy||'taiwan_phrases';
 }
 if(role==='reference'){
  // Independent of the 2,048-token non-thinking draft cap.
  delete p.context_window_tokens;delete p.output_reserve_tokens;
 }
 return tag(role,p);
}
export const translationDefaults=presetFor('translation');
export const understandingDefaults=presetFor('understanding');
export function presetKey(p){
 if(p.protocol==='basalt_chat')return 'basalt';
 if(p.service_kind==='llama_cpp'||p.protocol==='llama_completion'){
  if(['sakura','galtransl'].includes(p.output_mode))return p.output_mode;
  return ['sakura','galtransl'].find(key=>p.model===presets[key].model)||'llama';
 }
 return p.backend;
}
const allowed=new Set([...Object.keys(common),...Object.keys(draft),...Object.keys(long),'protocol','service_kind','profile_role','prompt_template','output_contract','recheck_effort',
 'context_window_tokens','input_budget_tokens','output_reserve_tokens','max_total_input_tokens','max_integrity_rounds']);
function fromDisk(p){
 return Object.fromEntries(Object.entries(p).filter(([k])=>allowed.has(k)&&k!=='api_key'));
}
function legacyProtocol(role,p){
 if(p.backend!=='chat')return presets[p.backend]?.protocol||'';
 if(role==='understanding'||role==='audit')return 'openai_chat';
 let url;
 try{url=new URL(p.base_url);}catch{return '';}
 const native=['localhost','127.0.0.1','[::1]'].includes(url.hostname)&&url.protocol==='http:'&&url.port==='11434'&&url.pathname.replace(/\/+$/,'')==='/v1';
 if(['galtransl','sakura'].includes(p.output_mode))return native?'ollama_generate':'llama_completion';
 if(p.output_mode==='structured'&&native)return 'ollama_chat';
 if(p.model===presets.basalt.model&&p.local_only&&p.base_url.replace(/\/+$/,'')===presets.basalt.base_url)return 'basalt_chat';
 return 'openai_chat';
}
function identity(p){return JSON.stringify([p.backend,p.model,p.base_url,p.protocol,p.service_kind]);}
function restore(role,saved){
 if(!saved?.backend)return presetFor(role);
 let p={...base(role),...fromDisk(saved)};
 if(!p.protocol){
  // Match the existing, explicit pre-0.24 GalTransl Q6 migration only.
  if(p.backend==='chat'&&p.model==='epub-galtransl-test:q6'&&p.output_mode==='galtransl'&&
    /^http:\/\/(localhost|127\.0\.0\.1):11434\/v1\/?$/.test(p.base_url)){
   p={...p,base_url:presets.galtransl.base_url,model:presets.galtransl.model};
  }
  p.protocol=legacyProtocol(role,p);
  if(['ollama_generate','llama_completion','ollama_chat','basalt_chat'].includes(p.protocol))p.local_only=true;
 }
 p=tag(role,p);
 const stored=sessionKeys.get(role);
 if(stored?.identity===identity(p))p.api_key=stored.value;
 return p;
}
export function loadProfile(role,saved){
 if(saved)return restore(role,saved);
 try{
  const raw=localStorage.getItem('model-profile:'+role);
  if(!raw&&role==='audit'&&localStorage.getItem('model-profile:understanding'))
   return restore('audit',JSON.parse(localStorage.getItem('model-profile:understanding')));
  return restore(role,JSON.parse(raw||'null'));
 }catch{return presetFor(role);}
}
export function loadProfiles(saved={}){
 return Object.fromEntries(roles.map(role=>[role,loadProfile(role,saved?.[role]||(role==='audit'?saved?.understanding:null))]));
}
export function safeProfiles(profiles){
 return Object.fromEntries(Object.entries(profiles).map(([role,p])=>{
  if(p.base_url){
   const url=new URL(p.base_url);
   if(!['http:','https:'].includes(url.protocol)||url.username||url.password||url.hash||url.search)
    throw Error('服務網址不可包含憑證或查詢參數，請使用 API Key 欄位。');
  }
  if(role==='reference'&&(!p.local_only||p.protocol!=='basalt_chat'||p.api_key||
     !/^http:\/\/(127\.0\.0\.1|localhost|\[::1\]):\d+\/v1\/?$/.test(p.base_url)))throw Error('參考提取僅限本機 Basalt 服務。');
  if(!p.protocol)throw Error('無法辨識舊設定的通訊協定，請先確認連線。');
  return [role,fromDisk(p)];
 }));
}
export function saveProfile(role,profile){
 const safe=safeProfiles({[role]:profile})[role];
 localStorage.setItem('model-profile:'+role,JSON.stringify(safe));
 sessionKeys.set(role,{identity:identity(profile),value:profile.api_key||''});
}
export function saveProfiles(values){
 safeProfiles(values);
 for(const [role,p] of Object.entries(values))saveProfile(role,p);
}
// Changing a response format must not reset the connection, API key, model,
// inference options or the owner of a managed local service.
export function changeOutput(role,p,mode){
 const special=mode==='galtransl'||mode==='sakura';
 const native=p.protocol==='ollama_chat'||p.protocol==='ollama_generate';
 if(p.protocol==='basalt_chat'&&special)throw Error('Basalt 不支援日文專用模板。');
 if(native&&!special&&mode!=='structured')throw Error('請先明確切換至相容 Chat 協定。');
 const protocol=special?(native?'ollama_generate':'llama_completion'):
    p.protocol==='llama_completion'?'openai_chat':native?'ollama_chat':p.protocol;
 return tag(role,{...p,output_mode:mode,protocol,local_only:special||p.local_only});
}
export function changeModel(role,p,change){
 const next={...p,...change,reasoning_effort:'auto'};
 delete next.recheck_effort;
 if(change.base_url!==undefined||change.backend!==undefined||change.protocol!==undefined)next.api_key='';
 return tag(role,next);
}
export function destination(p){
 return ({antigravity:'Antigravity · 遠端 ACP',external:'外部 MCP · 手動領取',codex:'Codex · 遠端',convert:'本機離線'})[p.backend]||p.base_url||'尚未設定服務網址';
}
