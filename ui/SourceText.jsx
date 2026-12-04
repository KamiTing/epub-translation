import React from 'react';
const tags=new Set(['p','em','strong','b','i','u','s','small','sub','sup','ruby','rt','rp','rb','br','span']);
export default function SourceText({tree=[]}){
 const render=(nodes,prefix)=>nodes.map((node,i)=>typeof node==='string'?node:React.createElement(tags.has(node.tag)?node.tag:'span',{key:prefix+i,'data-source-part':node.part_id},render(node.children||[],prefix+i)));
 return <>{render(tree,'source')}</>;
}
