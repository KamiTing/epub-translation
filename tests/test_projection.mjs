import assert from 'node:assert/strict';
import {projectText,rawSelection,textSelection,replaceVisible,updateVisible} from '../ui/textProjection.mjs';
const b='[[abcd1234:0]]',o='[[abcd1234:1]]',r='[[abcd1234:2]]',c='[[abcd1234:3]]',br='[[abcd1234:4]]';
const unit={mapping:{[b]:'<br/>',[o]:'<ruby>',[r]:'<rt>もり</rt>',[c]:'</ruby>',[br]:'<br/>'},boundaries:[b]};
const raw='春人🌙。\n'+b+'\n'+o+'月影之森'+r+c+'在前方。';
const view=projectText(raw,unit).text;assert.equal(view,'春人🌙。\n\n月影之森在前方。');
let i=view.indexOf('月影');const range=rawSelection(projectText(raw,unit),i,i+4);assert.equal(raw.slice(range.start,range.end),'月影之森');
let edited=replaceVisible(raw,unit,i,i+4,'星月森林');assert.equal(projectText(edited,unit).text,view.replace('月影之森','星月森林'));assert.ok(edited.includes(o+'星月森林'+r+c));
assert.equal(updateVisible(raw,unit,view.replace('春人🌙','春斗✨')),raw.replace('春人🌙','春斗✨'));
assert.throws(()=>updateVisible(raw,unit,view.replace('\n\n','')));assert.throws(()=>updateVisible(raw,unit,view.replace('\n\n','\n')));
assert.equal(projectText(replaceVisible(raw,unit,0,view.length,'春斗。\n\n森林在彼方。'),unit).text,'春斗。\n\n森林在彼方。');
const mid=view.indexOf('在');edited=replaceVisible(raw,unit,mid,view.length,'位於東方。');assert.equal(projectText(edited,unit).text,view.slice(0,mid)+'位於東方。');
assert.equal(projectText('甲'+br+'乙',unit).text,'甲\n乙');assert.equal(projectText('這是[[unknown]]文字',unit).text,'這是[[unknown]]文字');
const undo=updateVisible(updateVisible(raw,unit,view+'追加'),unit,view);assert.equal(undo,raw);
assert.throws(()=>replaceVisible(raw,unit,0,1,'[[deadbeef:0]]'));
for(const target of ['月影之森','春人','在前方。']){const start=view.indexOf(target);const x=replaceVisible(raw,unit,start,start+target.length,'<img src=x onerror=alert(1)>');assert.ok(projectText(x,unit).text.includes('<img src=x onerror=alert(1)>'));assert.deepEqual(x.match(/\[\[[a-f0-9]{8}:\d+\]\]/g),raw.match(/\[\[[a-f0-9]{8}:\d+\]\]/g));}
const selected=textSelection(projectText(raw,unit),0,view.indexOf('\n')+1);assert.equal(raw.slice(selected.start,selected.end),'春人🌙。');

// Fallback parentheses are part of the original ruby, never editable prose.
{
 const [a,d,e,f]=[5,6,7,8].map(i=>'[[abcd1234:'+i+']]');
 const rubyUnit={mapping:{...unit.mapping,[a]:'<rp>',[d]:'</rp>',[e]:'<x:rp>',[f]:'</x:rp>'}};
 const note=a+'（'+d+r+e+'）'+f;
 const source='前'+o+'月影'+note+c+'後';
 assert.equal(projectText(source,rubyUnit).text,'前月影後');
 assert.equal(updateVisible(source,rubyUnit,'前星光後'),'前'+o+'星光'+note+c+'後');
 assert.equal(projectText('前'+a+'後',rubyUnit).text,'前後');
 assert.equal(projectText('前（普通括號）後',rubyUnit).text,'前（普通括號）後');
}
console.log(JSON.stringify({passed:true,checks:17,coverage:['paired ruby fallback','hidden paragraph and ruby markers','visible to stored selection offsets','Unicode edits','inline formatting preservation','boundary deletion rejection','cross paragraph replacement','plain text paste','undo','fabricated marker rejection']}));

import {repairView,occurrences,canRepair} from '../ui/repairSelection.mjs';
{
 const raw='𠮷🪷\r\n茂先生？'+o+'茂先生'+c+'說：「茂先生。」';
 const u={mapping:{[o]:'<em>',[c]:'</em>'},translation:raw,selected:'saved',version:42};
 const v=repairView(u);
 assert.equal(v.text,'𠮷🪷\n茂先生？茂先生說：「茂先生。」');
 const starts=occurrences(v.text,'茂先生');
 assert.equal(starts.length,3);
 const expected=Array.from(raw.split(o)[0]+o).length;
 assert.deepEqual(v.range(starts[1],starts[1]+3),{before:'茂先生',start_cp:expected,end_cp:expected+3,revision:'saved',unit_version:42});
 assert.equal(v.range(starts[0],starts[1]+3),null);
 assert.equal(v.range(0,starts[0]+3),null);
 assert.deepEqual(occurrences('人人人','人人'),[0,1]);
 assert(!canRepair({backend:'chat',model:'sakura',output_mode:'sakura'}));
 assert(canRepair({backend:'codex',model:'long'}));
}
