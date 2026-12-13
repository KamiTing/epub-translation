export const sourceRoles={reference:'中文對照本',original:'日文原稿',images:'圖片來源',body:'翻譯正文'};
export const langs={ja:'日文','zh-Hant':'繁中','zh-Hans':'簡中',mixed:'混合語言',und:'待核對'};
export const grants={read:'本機讀取',trusted:'信任來源',cite:'允許引用',send:'允許外送'};
export const isText=a=>a.role==='reference'||a.role==='original';
export const volumeName=a=>a.kind==='extra'?'短篇 '+a.volume:'第 '+a.volume+' 卷';
export const versionRef=r=>({source:r.source,revision:r.revision});
export const areaRef=(r,a)=>({...versionRef(r),area:a.id});
export const workRef=b=>({book:b.book,version:b.version});
export const span=(sections,a)=>{
 const first=sections.findIndex(s=>s.id===a.first),last=sections.findIndex(s=>s.id===a.last);
 return first>=0&&last>=first?sections.slice(first,last+1):[];
};
const keys=['role','language','volume','kind','first','last'];
export const resetGrants=a=>({...a,read:false,cite:false,send:false,trusted:false});
export const originalRange=(areas,a)=>areas.some(b=>keys.every(k=>a[k]===b[k]));
export function cleanRange(row){
 return Object.fromEntries([...keys,...Object.keys(grants)].map(k=>[k,row[k]]));
}
export function changeRange(row,patch){
 let next={...row,...patch};
 if(patch.role==='original')next.language='ja';
 if(patch.role==='reference'&&!['zh-Hant','zh-Hans'].includes(next.language))next.language='zh-Hant';
 if(!isText(next)||keys.some(k=>row[k]!==next[k]))next=resetGrants(next);
 return next;
}
export function rangeSummary(sections,areas){
 const seen=new Set(),used=new Set(),warnings=[];
 let pictures=0,readable=0,body=0;
 const rows=areas.map((a,i)=>{
  const part=span(sections,a),images=part.reduce((n,s)=>n+s.images,0);
  let problem='';
  if(!Number.isInteger(a.volume)||a.volume<1||a.volume>10000)problem='請指定有效卷次';
  else if(!part.length)problem='起訖章節的順序不正確';
  else if(a.role==='images'&&!images)problem='此範圍沒有圖檔';
  else if(a.role!=='images'&&!part.some(s=>s.blocks&&!s.placeholder&&!['contents','publication','illustration'].includes(s.role)))problem='這段範圍沒有可用的正文';
  else if(a.role==='original'&&a.language!=='ja')problem='日文原稿請選擇日文';
  else if((a.role==='reference'&&!['zh-Hant','zh-Hans'].includes(a.language))||(a.role==='body'&&a.language==='und'))problem='請核對語言';
  for(const s of part){
   const key=(a.role==='images'?'img':'text')+s.id;
   if(seen.has(key))problem='與其他範圍重疊';
   seen.add(key);used.add(s.id);
  }
  if(problem)warnings.push('範圍 '+(i+1)+' · '+problem);
  const missing=part.filter(s=>s.placeholder).length;
  if(a.role!=='images')pictures+=missing;
  if(a.role==='body')body++;
  if(isText(a)&&a.read)readable++;
  return {problem,images,missing,count:part.length};
 });
 return {rows,warnings,pictures,readable,body,used:used.size,unassigned:sections.filter(s=>!used.has(s.id))};
}

export function scopeOptions(data,{textOnly=false}={}){
 const choices=[];
 for(const s of data.sources.filter(s=>s.enabled)){
  for(const a of s.areas){
   if(a.role==='images'||(textOnly&&(!isText(a)||!a.read||!a.trusted)))continue;
   choices.push({key:s.source+a.id,title:[volumeName(a),sourceRoles[a.role],s.edition,s.filename,a.first_title].join(' · '),
    ref:areaRef(s,a),area:a,sections:span(s.sections,a),edition:s.edition});
  }
 }
 return choices;
}
export function workOptions(data){
 return data.works.filter(w=>w.sections.length).map(w=>({key:w.book,
  title:[volumeName(w),w.edition,w.title].join(' · '),ref:workRef(w),sections:w.sections}));
}
