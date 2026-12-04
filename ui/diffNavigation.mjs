import {textDiff} from './textDiff.mjs';
export function diffNavigation(before,after){
 const groups=[];let a=0,b=0,current=null,index=0;
 for(const p of textDiff(before,after)){
  if(p.kind==='same'){groups.push({same:p.text});a+=p.text.length;b+=p.text.length;current=null;}
  else{if(!current){current={id:index++,before:'',after:'',beforeStart:a,afterStart:b};groups.push(current);}if(p.kind==='remove'){current.before+=p.text;a+=p.text.length;}else{current.after+=p.text;b+=p.text.length;}}
 }
 return {groups,hunks:groups.filter(g=>g.id!==undefined)};
}
