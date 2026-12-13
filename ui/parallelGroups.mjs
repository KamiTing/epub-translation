// Every edit preserves every original paragraph. Only the server issues group IDs.
export const pin=({id,revision})=>({id,revision});
export const serialize=groups=>groups.map(({left,right,state})=>({left,right,state}));
export const both=g=>g.left.length>0&&g.right.length>0;
export const exact=g=>g.reason==='雙側唯一原句'&&g.state==='pending'&&both(g);
const changed=(left,right)=>({left,right,state:'pending',reason:'手動調整，請核對'});
export function revise(groups,index,action,to){
 const next=[...groups],g=groups[index];
 if(!g)throw Error('找不到這組段落。');
 if(action==='confirmed'&&!both(g))throw Error('單邊缺段只能略過或重新配對。');
 if(['pending','confirmed','skipped'].includes(action)){
  next[index]={...g,state:action};
 }else if(action==='merge'){
  const other=groups[index+1];
  if(!other)throw Error('這是最後一組。');
  const left=g.left.concat(other.left),right=g.right.concat(other.right);
  if(Math.max(left.length,right.length)>40)throw Error('每側一次最多合併 40 段。');
  next.splice(index,2,changed(left,right));
 }else if(action==='split'||action==='separate'){
  const rows=action==='separate'?[changed(g.left,[]),changed([],g.right)]:
   Array.from({length:Math.max(g.left.length,g.right.length)},(_,i)=>changed(g.left.slice(i,i+1),g.right.slice(i,i+1)));
  next.splice(index,1,...rows.filter(row=>row.left.length+row.right.length));
 }else if(action==='exchange'){
  if(!Number.isInteger(to)||!groups[to]||to===index)throw Error('請選擇要交換右欄的另一組。');
  next[index]=changed(g.left,groups[to].right);
  next[to]=changed(groups[to].left,g.right);
  return next.filter(row=>row.left.length+row.right.length);
 }else throw Error('無效的調整方式。');
 return next;
}
