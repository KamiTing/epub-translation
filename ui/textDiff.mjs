export function textDiff(before,after){
 const a=Array.from(before),b=Array.from(after);let start=0,end=0;
 while(start<a.length&&start<b.length&&a[start]===b[start])start++;
 while(end<a.length-start&&end<b.length-start&&a[a.length-1-end]===b[b.length-1-end])end++;
 const x=a.slice(start,a.length-end),y=b.slice(start,b.length-end),parts=[];
 const add=(kind,text)=>{if(!text)return;if(parts.at(-1)?.kind===kind)parts.at(-1).text+=text;else parts.push({kind,text});};
 add('same',a.slice(0,start).join(''));
 if(x.length*y.length>1000000){add('remove',x.join(''));add('add',y.join(''));}
 else{const rows=Array.from({length:x.length+1},()=>new Uint32Array(y.length+1));
 for(let i=x.length-1;i>=0;i--)for(let j=y.length-1;j>=0;j--)rows[i][j]=x[i]===y[j]?1+rows[i+1][j+1]:Math.max(rows[i+1][j],rows[i][j+1]);
 let i=0,j=0;while(i<x.length||j<y.length){if(i<x.length&&j<y.length&&x[i]===y[j]){add('same',x[i++]);j++;}else if(j<y.length&&(i===x.length||rows[i][j+1]>=rows[i+1][j]))add('add',y[j++]);else add('remove',x[i++]);}}
 add('same',end?a.slice(a.length-end).join(''):'');return parts;
}
