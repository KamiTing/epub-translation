import assert from 'node:assert/strict';
import {textDiff} from '../ui/textDiff.mjs';
for(const [a,b] of [['姊姊來了','妹妹來了'],['春🌙人','春🌟人'],['','新增'],['刪除',''],['相同','相同'],['甲乙丙丁','甲新乙丙另丁'],['甲'.repeat(1100),'乙'.repeat(1100)],['<img>','<script>']]){
 const parts=textDiff(a,b);
 assert.equal(parts.filter(p=>p.kind!=='add').map(p=>p.text).join(''),a);
 assert.equal(parts.filter(p=>p.kind!=='remove').map(p=>p.text).join(''),b);
}
console.log('Text diff: 8 reconstruction cases passed');
