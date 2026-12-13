import assert from 'node:assert/strict';
import {both,exact,revise,serialize} from '../ui/parallelGroups.mjs';

const group=(left,right,state='pending')=>({left,right,state,reason:'雙側唯一原句',id:'server-only'});
const rows=[group(['a'],['A']),group(['b'],['B']),group(['c'],[]),group([],['D'])];
assert(exact(rows[0]));
assert(!exact(rows[2]));
assert(!both(rows[3]));
assert.throws(()=>revise(rows,2,'confirmed'));
assert.throws(()=>revise(rows,3,'merge'));
assert.throws(()=>revise(rows,1,'exchange',1));
const confirmed=revise(rows,0,'confirmed');
assert(!exact(confirmed[0]));
const merged=revise(confirmed,0,'merge');
assert.equal(merged[0].state,'pending');
assert.equal(merged.length,3);
assert.deepEqual(serialize(revise(merged,0,'split')),serialize(rows));
const separated=revise(confirmed,0,'separate');
assert(!both(separated[0])&&!both(separated[1]));
assert.deepEqual(serialize(revise(separated,0,'merge')),serialize(rows));
const swapped=revise(confirmed,0,'exchange',1);
assert.deepEqual(swapped.slice(0,2).map(g=>g.right),[['B'],['A']]);
assert.equal(confirmed[0].state,'confirmed');
assert.deepEqual(swapped.slice(0,2).map(g=>g.state),['pending','pending']);
assert.deepEqual(serialize(revise(rows,2,'exchange',3))[2],{left:['c'],right:['D'],state:'pending'});
assert.throws(()=>revise([group(Array(40).fill('A'),[]),rows[0]],0,'merge'));
for(const variant of [rows,confirmed,merged,separated,swapped]){
 assert.deepEqual(variant.flatMap(x=>x.left).sort(),['a','b','c']);
 assert.deepEqual(variant.flatMap(x=>x.right).sort(),['A','B','D']);
 assert.deepEqual(Object.keys(serialize(variant)[0]),['left','right','state']);
}
console.log('Parallel editor preserves both sides, resets changed comparisons and excludes server keys.');
