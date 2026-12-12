import assert from 'node:assert/strict';
import {sessionClient} from '../ui/sessionStore.mjs';
let state={version:0,data:{}},release,started;
const entered=new Promise(r=>started=r),gate=new Promise(r=>release=r);let posts=0;
const api=async(path,body)=>{if(!body)return structuredClone(state);posts++;if(posts===1){started();await gate;}assert.equal(body.version,state.version);state={version:state.version+1,data:body.data};return structuredClone(state);};
const client=sessionClient(api,'/serial');await client.load();const a=client.save({text:'first'});await entered;const b=client.save({text:'second'}),c=client.save({text:'latest'});release();await Promise.all([a,b,c]);await client.flush();assert.equal(state.data.text,'latest');assert.equal(posts,2);
let fail=true,reads=0;state={version:1,data:{text:'saved'}};
const uncertain=async(path,body)=>{if(!body){reads++;return structuredClone(state);}state={version:state.version+1,data:body.data};if(fail){fail=false;throw Error('response lost after commit');}return structuredClone(state);};
const retry=sessionClient(uncertain,'/uncertain');await retry.load();await assert.rejects(retry.save({text:'new'}),/response lost/);await assert.rejects(retry.flush(),/response lost/);
await retry.save({text:'saved'});await retry.flush();assert.equal(state.data.text,'saved');assert.equal(reads,2);
let reject=true;const invalid=sessionClient(async(path,body)=>{if(!body)return {version:0,data:{text:'valid'}};if(reject)throw Error('validation failed');return {version:1,data:body.data};},'/validation');await invalid.load();await assert.rejects(invalid.save({text:'invalid'}));await invalid.save({text:'valid'});await invalid.flush();
console.log('Serialized saves, pending collapse, lost-response reconciliation and validation recovery passed');

let partial={version:0,data:{profiles:{translation:{model:'old'}},scope:'chapter',chapters:[0]}};
const patched=sessionClient(async(path,body)=>{if(!body)return structuredClone(partial);assert.equal(body.version,partial.version);partial={version:partial.version+1,data:body.data};return structuredClone(partial);},'/partial');
await patched.load();
await Promise.all([patched.patch({scope:'selected',chapters:[2,3]}),patched.patch({profiles:{translation:{model:'new'}}}),patched.patch({chapters:[4]})]);
assert.equal(partial.data.scope,'selected');assert.deepEqual(partial.data.chapters,[4]);assert.equal(partial.data.profiles.translation.model,'new');
console.log('Concurrent scope and profile patches preserve independent fields');
