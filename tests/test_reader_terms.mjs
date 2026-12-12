import assert from 'node:assert/strict';
import {termIndex,readerPlainText,readerContentsRows} from '../ui/readerTerms.mjs';
const luna={id:'a',kind:'人物',source:'ルナ',target:'露娜',aliases:['ルナちゃん'],name_forms:[{source:'ルル',target:'露露'}]};
const forest={id:'b',kind:'地名',source:'霧月の森',target:'霧月之森',aliases:[]};
const index=termIndex([luna,forest]);
assert.deepEqual('露娜與露露走進霧月之森，露露說。'.match(index.pattern),['露娜','露露','霧月之森','露露']);
assert.equal(index.lookup.get('ルナちゃん').id,'a');
assert.equal(index.lookup.get('圖書館'),undefined);
const ambiguous=termIndex([luna,{...forest,aliases:['露露']}]);
assert.equal(ambiguous.lookup.has('露露'),false);
assert.equal(ambiguous.lookup.get('露娜').id,'a');
const special=termIndex([{id:'c',kind:'術語',source:'[A]+(鍵)',target:'星鑰',aliases:[]}]);
assert.deepEqual('帶上[A]+(鍵)和星鑰'.match(special.pattern),['[A]+(鍵)','星鑰']);
assert.equal(readerPlainText(['甲',{tag:'ruby',children:['乙',{tag:'rt',children:['おつ']}]}]),'甲乙');
assert.equal(termIndex([{id:'d',kind:'記憶',source:'回憶',target:'回憶'}]).pattern,null);
console.log('Reader catalogue matching: aliases, repeated forms, ambiguity, regex literals and ruby text passed.');

assert.deepEqual(readerContentsRows({id:"unit",source:[{tag:"p",part_id:"p1",children:["第一段"]},{tag:"p",part_id:"p2",children:["第二段"]}]}),[{anchor:"unit",part:"p1",text:"第一段"},{anchor:"unit",part:"p2",text:"第二段"}]);
assert.deepEqual(readerContentsRows({id:"heading",source:["章名"]}),[{anchor:"heading",part:null,text:"章名"}]);
