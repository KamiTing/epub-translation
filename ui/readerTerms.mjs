// Only the approved catalogue is passed here; ambiguous forms stay ordinary text.
export function termIndex(terms=[]){
 const entries=new Map();
 for(const term of terms){
  if(term.kind==='記憶')continue;
  const aliases=Array.isArray(term.aliases)?term.aliases:[];
  const forms=Array.isArray(term.name_forms)?term.name_forms:[];
  for(const word of new Set([term.source,term.target,...aliases,...forms.flatMap(f=>[f.source,f.target])].filter(w=>typeof w==='string'&&w.trim()))){
   if(!entries.has(word))entries.set(word,term);
   else if(entries.get(word)?.id!==term.id)entries.set(word,null);
  }
 }
 const usable=[...entries].filter(([,t])=>t).sort((a,b)=>b[0].length-a[0].length);
 return {lookup:new Map(usable),pattern:usable.length?new RegExp('('+usable.map(([w])=>w.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')).join('|')+')','g'):null};
}
export function readerPlainText(tree=[]){return tree.map(node=>typeof node==='string'?node:['rt','rp'].includes(node.tag)?'':readerPlainText(node.children||[])).join('');}
export function readerContentsRows(unit){
 const tree=unit.translation||unit.source||[];
 const parts=[];
 function visit(nodes){for(const n of nodes){if(typeof n==='string')continue;if(n.part_id)parts.push({anchor:unit.id,part:n.part_id,text:readerPlainText(n.children||[])});else visit(n.children||[]);}}
 visit(tree);
 return parts.length?parts:[{anchor:unit.id,part:null,text:readerPlainText(tree)}];
}
