import assert from 'node:assert/strict';
import {sessionClient} from '../ui/sessionStore.mjs';

let current={data:null,version:0,base:0},posts=[];
const api=async(p,body)=>{
 if(!body)return structuredClone(current);
 assert.equal(body.version,current.version);
 posts.push([body.data.text,body.data.version,body.version]);
 current={data:body.data,version:current.version+1,base:current.base};
 return structuredClone(current);
};
const c=sessionClient(api,'/units/u/draft');
await c.load();
const a=c.save({text:'按下保存',version:0});
let ready,release;
const gate=new Promise(r=>release=r);
const entered=new Promise(r=>ready=r);
const selection=c.commitSelection(0,async state=>{
 assert.equal(state.data.text,'按下保存');
 ready();await gate;
 current={version:2,data:null,base:1};return {draft:current};
});
await entered;
const b=c.save({text:'繼續',version:0});
const d=c.save({text:'繼續輸入',version:0});
release();
await Promise.all([a,b,d,selection]);
assert.deepEqual(posts,[['按下保存',0,0],['繼續輸入',1,2]]);
await assert.rejects(c.commitSelection(1,()=>Promise.reject(Error('conflict'))));
await c.save({text:'仍在編輯',version:1});
assert.equal(current.data.version,1);
assert.equal(current.data.text,'仍在編輯');
console.log('draft generation, in-flight save and delayed edits passed');
