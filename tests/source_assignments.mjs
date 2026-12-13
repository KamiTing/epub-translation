import assert from 'node:assert/strict';
import {changeRange,cleanRange,originalRange,rangeSummary,resetGrants,scopeOptions,workOptions}
 from '../ui/sourceAssignments.mjs';

const sections=['冬','春','夏','秋'].map((title,i)=>({title,id:String(i),blocks:i===3?1:2,
 placeholder:i===3,images:i===2?1:0,role:'body'}));
const row={id:'area1',role:'reference',volume:1,kind:'main',language:'zh-Hant',
 first:'0',last:'2',read:true,trusted:true,cite:true,send:true};
const other={...row,id:'area2',first:'2',last:'3',volume:2};
for(const patch of [{volume:2},{kind:'extra'},{role:'body'},{language:'zh-Hans'},{first:'1'},{last:'1'}]){
 const next=changeRange(row,patch);
 assert.deepEqual(next,resetGrants(next));
 assert.equal(originalRange([row],next),false);
}
assert.equal(changeRange(row,{read:false}).send,true);
assert.equal(changeRange(row,{role:'original'}).language,'ja');
assert(!('id' in cleanRange(row)));
assert.match(rangeSummary(sections,[row,other]).warnings[0],/重疊/);
assert.match(rangeSummary(sections,[{...other,first:'3'}]).warnings[0],/正文/);
assert.match(rangeSummary(sections,[{...row,role:'images',last:'1'}]).warnings[0],/圖檔/);
assert.match(rangeSummary(sections,[{...row,first:'3'}]).warnings[0],/起訖/);
const images=changeRange(row,{role:'images'});
const summary=rangeSummary(sections,[row,images]);
assert.deepEqual(summary.warnings,[]);
assert.equal(summary.readable,1);
assert.equal(summary.unassigned[0].title,'秋');
const base={edition:'測試',source:'1',revision:1,filename:'假想原稿',sections,enabled:true};
const data={sources:[{...base,areas:[row,images,resetGrants(other)]},
 {...base,enabled:false,source:'2',areas:[row]}],works:[{book:'b',sections,kind:'main',volume:1}]};
assert.equal(scopeOptions(data).length,2);
assert.equal(scopeOptions(data,{textOnly:true}).length,1);
assert.equal(workOptions(data).length,1);
console.log('C01 source ranges, independent grants, image overlays and scope filters passed.');
