// One serialized writer per resource, shared across route mounts. No credentials.
const clients=new Map();
export function sessionClient(api,path){
 if(clients.has(path))return clients.get(path);
 let value=null,chain=Promise.resolve(),pending=null,lastError=null,promotion=null;
 const isDraft=path.endsWith('/draft');
 const client={
  load:()=>{chain=chain.catch(()=>{}).then(async()=>{value=await api(path);lastError=null;promotion=null;return value;});return chain;},
  save:data=>{
   const next=JSON.parse(JSON.stringify(data));
   if(pending){pending.data=next;return pending.ticket;}
   const batch={data:next};
   pending=batch;
   chain=chain.catch(()=>{}).then(async()=>{
    if(pending===batch)pending=null;
    const payload=batch.data;
    try{
     if(!value)value=await api(path);
     if(promotion&&payload.version===promotion.from)payload.version=promotion.to;
     if(!value.recovery&&JSON.stringify(value.data)===JSON.stringify(payload)){lastError=null;return value;}
     value=await api(path,{version:value.version,data:payload,...(value.recovery?{recovery:value.recovery}:{})});
     lastError=null;
     return value;
    }catch(e){
     lastError=e;
     // A failed write must not silently acquire another editor's newer generation.
     if(!isDraft)value=null;
     throw e;
    }
   });
   batch.ticket=chain;
   return chain;
  },
  // Fix the boundary now. A keystroke arriving after the click must queue
  // behind this commit and inherit only the version this editor just saved.
  commitSelection:(base,action)=>{
   pending=null;
   const result=chain.catch(()=>{}).then(async()=>{
    if(lastError)throw lastError;
    if(!value)value=await api(path);
    const previous=value;
    const saved=await action(previous);
    value=saved.draft;
    if(!value||value.base!==base+1){value=null;throw Error('存稿版本需重新確認，請重新開啟段落。');}
    promotion={from:base,to:value.base};
    return saved;
   });
   // Selection errors are handled at the editor. They must not poison close/flush.
   chain=result.then(r=>r.draft,()=>value);
   return result;
  },
  patch:data=>{const patch=JSON.parse(JSON.stringify(data));chain=chain.catch(()=>{}).then(async()=>{try{if(!value)value=await api(path);const next={...value.data,...patch};if(JSON.stringify(next)!==JSON.stringify(value.data))value=await api(path,{version:value.version,data:next});lastError=null;return value;}catch(e){lastError=e;value=null;throw e;}});return chain;},
  flush:async()=>{await chain;if(lastError)throw lastError;return value;},
  invalidate:()=>{value=null;promotion=null;lastError=null;},
  get:()=>value
 };
 clients.set(path,client);return client;
}
export async function flushSessions(){await Promise.all([...clients.values()].map(c=>c.flush()));}
