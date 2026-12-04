export function partRanges(unit,projection){
 const boundaries=new Set(unit.boundaries||[]),marks=projection.parts.filter(p=>boundaries.has(p.token));let start=0;
 return (unit.parts||[unit]).map((part,i)=>{const end=marks[i]?.start??projection.text.length;const row={id:part.id,start,end};start=marks[i]?.end??end;return row;});
}
export function measureParts(textarea,text,ranges){
 const mirror=document.createElement('div'),style=getComputedStyle(textarea);
 for(const key of ['font','fontSize','fontFamily','fontWeight','lineHeight','letterSpacing','padding','border','boxSizing','wordBreak','overflowWrap'])mirror.style[key]=style[key];
 Object.assign(mirror.style,{position:'fixed',left:'-10000px',top:'0',width:textarea.clientWidth+'px',whiteSpace:'pre-wrap',visibility:'hidden'});
 let end=0;const spans=[];for(const r of ranges){mirror.append(document.createTextNode(text.slice(end,r.start)));const span=document.createElement('span');span.textContent=text.slice(r.start,r.end)||'\u200b';mirror.append(span);spans.push(span);end=r.end;}
 mirror.append(document.createTextNode(text.slice(end)));document.body.append(mirror);const top=mirror.getBoundingClientRect().top;
 const result=spans.map((span,i)=>({...ranges[i],top:span.getBoundingClientRect().top-top,bottom:span.getBoundingClientRect().bottom-top}));mirror.remove();return result;
}
