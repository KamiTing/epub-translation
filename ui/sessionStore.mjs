// One serialized writer per resource, shared across route mounts. No credentials.
const clients=new Map();
export function sessionClient(api,path){
 if(clients.has(path))return clients.get(path);
 let value=null,chain=Promise.resolve(),pending=null,lastError=null;
 const client={
  load:()=>{chain=chain.catch(()=>{}).then(async()=>{value=await api(path);lastError=null;return value;});return chain;},
  save:data=>{pending=JSON.parse(JSON.stringify(data));chain=chain.catch(()=>{}).then(async()=>{const next=pending;if(next===null)return value;pending=null;try{if(!value)value=await api(path);if(JSON.stringify(value.data)===JSON.stringify(next)){lastError=null;return value;}value=await api(path,{version:value.version,data:next});lastError=null;return value;}catch(e){lastError=e;value=null;throw e;}});return chain;},
  patch:data=>{const patch=JSON.parse(JSON.stringify(data));chain=chain.catch(()=>{}).then(async()=>{try{if(!value)value=await api(path);const next={...value.data,...patch};if(JSON.stringify(next)!==JSON.stringify(value.data))value=await api(path,{version:value.version,data:next});lastError=null;return value;}catch(e){lastError=e;value=null;throw e;}});return chain;},
  flush:async()=>{await chain;if(lastError)throw lastError;return value;},
  invalidate:()=>{value=null;},
  get:()=>value
 };
 clients.set(path,client);return client;
}
export async function flushSessions(){await Promise.all([...clients.values()].map(c=>c.flush()));}
