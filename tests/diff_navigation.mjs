import assert from 'node:assert/strict';
import {diffNavigation} from '../ui/diffNavigation.mjs';
for(const [a,b] of [['相同','相同'],['甲😀乙','甲😀新增乙'],['甲刪除乙','甲乙'],['A旧B旧C','A新B新C'],['a'.repeat(1500)+'舊','a'.repeat(1500)+'新']]){
 const {groups,hunks}=diffNavigation(a,b);assert.equal(groups.map(g=>g.same??g.before).join(''),a);assert.equal(groups.map(g=>g.same??g.after).join(''),b);for(const h of hunks){assert.equal(a.slice(h.beforeStart,h.beforeStart+h.before.length),h.before);assert.equal(b.slice(h.afterStart,h.afterStart+h.after.length),h.after);}
}
assert.equal(diffNavigation('a舊b舊c','a新b新c').hunks.length,2);console.log('Diff navigation: unchanged, insertion, deletion, Unicode, multiple and late differences passed');
