// Independent mock reader for the actual wire format (not the Python renderer).
exports.snapshot=messages=>{
 const data=messages.find(m=>m.role==='user').content;
 if(!data.startsWith('資料頁 '))return JSON.parse(data.slice(data.lastIndexOf('\n')+1));
 const fragments=[];const lines=data.split('\n');
 for(let i=0;i<lines.length;i++){
  if(lines[i].startsWith('{"fragment":')){const p=JSON.parse(lines[i]);fragments.push({meta:p.fragment,text:p.text});}
  else if(lines[i].startsWith('{"block_id":')){
   const meta=JSON.parse(lines[i]);i++;while(lines[i]==='')i++;
   const fence=lines[i].replace(/text$/,'');const body=[];i++;
   while(i<lines.length&&lines[i]!==fence)body.push(lines[i++]);
   fragments.push({meta,text:body.join('\n')});
  }
 }
 const blocks=new Map();for(const f of fragments){if(!blocks.has(f.meta.block_id))blocks.set(f.meta.block_id,{meta:f.meta,text:''});blocks.get(f.meta.block_id).text+=f.text;}
 const result={};for(const {meta,text} of blocks.values()){
  let obj=result;const p=meta.path;for(let i=0;i<p.length-1;i++){obj[p[i]]??=typeof p[i+1]==='number'?[]:{};obj=obj[p[i]];}
  obj[p.at(-1)]=meta.encoding==='json'?JSON.parse(text):text;
 }
 return result;
};
