import assert from 'node:assert/strict';
import {loadProfiles,loadProfile,presetFor,safeProfiles,saveProfiles,changeOutput} from '../ui/modelProfiles.mjs';
import {resumeProfiles} from '../ui/workRequestState.mjs';

const disk=new Map();
globalThis.localStorage={getItem:k=>disk.get(k)??null,setItem:(k,v)=>disk.set(k,v)};
const old={backend:'chat',model:'qwen4-mtp:128k',base_url:'http://127.0.0.1:11441/v1',local_only:true};
const review={backend:'chat',model:'custom-long',base_url:'http://127.0.0.1:11434/v1',local_only:true,output_mode:'structured'};
const snapshots=[];
for(const output_mode of ['legacy','plain','structured']){
 const original={translation:{...old,output_mode},understanding:review,audit:review};
 const current=loadProfiles(original);
 assert.deepEqual(resumeProfiles(original,current),original);
 assert.equal(current.understanding.protocol,'openai_chat');
 assert.equal(current.audit.protocol,'openai_chat');
 assert.equal(current.translation.service_kind,'basalt');
 current.translation.conversion_policy='glyphs';
 saveProfiles(current);
 const reopened=safeProfiles(loadProfiles());
 assert.equal(reopened.translation.output_mode,output_mode);
 assert.equal(reopened.translation.protocol,'basalt_chat');
 snapshots.push(reopened);
}
let p={...presetFor('translation','basalt'),api_key:'ephemeral'};
for(const mode of ['plain','structured','legacy']){
 p=changeOutput('translation',p,mode);
 assert.equal(p.service_kind,'basalt');
 assert.equal(p.protocol,'basalt_chat');
 assert.equal(p.api_key,'ephemeral');
 assert.equal(p.model,old.model);
 const s=safeProfiles({...loadProfiles(),translation:p});
 assert(!JSON.stringify(s).includes('ephemeral'));
 snapshots.push(s);
}
assert.throws(()=>changeOutput('translation',p,'sakura'));
const custom=changeOutput('translation',{...p,base_url:'http://127.0.0.1:17401/v1'},'plain');
assert.equal(custom.base_url,'http://127.0.0.1:17401/v1');
assert.equal(custom.protocol,'basalt_chat');
snapshots.push(safeProfiles({...loadProfiles(),translation:custom}));
const llama=changeOutput('translation',presetFor('translation','sakura'),'plain');
assert.equal(llama.service_kind,'llama_cpp');
assert.equal(llama.protocol,'openai_chat');
assert.equal(changeOutput('translation',llama,'sakura').protocol,'llama_completion');
assert.equal(loadProfile('translation',review).protocol,'ollama_chat');
console.log(process.argv.includes('--emit')?JSON.stringify(snapshots):'Legacy profiles, service identity and output switches PASS');
