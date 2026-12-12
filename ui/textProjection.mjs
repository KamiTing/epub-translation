// Visible text and storage offsets are deliberately separate. No markup is executed.
const tokenPattern=/\[\[[a-f0-9]{8}:\d+\]\]/g;
const tokens=text=>text.match(tokenPattern)||[];

export function projectText(raw,unit={}){
 const parts=[],boundaries=new Set(unit.boundaries||[]);let cursor=0,text='';
 function add(a,b,value,kind='text',token=null){parts.push({rawStart:a,rawEnd:b,start:text.length,end:text.length+value.length,value,kind,token});text+=value;}
 // Pair fallback parentheses before hiding them. Never hide the rest of a
 // paragraph merely because a legacy token is incomplete.
 const fallbackEnds=new Map();
 if(raw.includes('[[')&&unit.mapping){
  let open=null;
  for(const m of raw.matchAll(tokenPattern)){
   const value=unit.mapping[m[0]]||'';
   if(/^<(?:[\w.-]+:)?rp\b[^>]*>$/.test(value)&&!value.endsWith('/>'))open=m.index;
   else if(open!==null&&/^<\/(?:[\w.-]+:)?rp\s*>$/.test(value)){
    fallbackEnds.set(open,m.index+m[0].length);
    open=null;
   }else if(boundaries.has(m[0]))open=null;
  }
 }
 for(const match of raw.matchAll(tokenPattern)){
  if(match.index<cursor)continue;
  const token=match[0],markup=unit.mapping?.[token];if(markup===undefined)continue;
  let a=match.index,b=fallbackEnds.get(a)??(a+token.length),label='';
  if(boundaries.has(token)){
   if(a>cursor&&raw[a-1]==='\n'){a--;if(a>cursor&&raw[a-1]==='\r')a--;}
   if(raw.slice(b,b+2)==='\r\n')b+=2;else if(raw[b]==='\n')b++;
   label='\n\n';
  }else if(/^<(?:\w+:)?br\b/i.test(markup))label='\n';
  else if(/^<(?:\w+:)?img\b/i.test(markup))label='〔插圖〕';
  if(a>cursor)add(cursor,a,raw.slice(cursor,a));
  add(a,b,label,'marker',token);cursor=b;
 }
 if(cursor<raw.length)add(cursor,raw.length,raw.slice(cursor));
 return {raw,text,parts};
}

function rawPoint(projection,position,side){
 const choices=[];
 for(const p of projection.parts){
  if(p.kind==='text'&&position>=p.start&&position<=p.end)choices.push(p.rawStart+position-p.start);
  else if(p.kind==='marker'){
   if(position===p.start)choices.push(p.rawStart);
   if(position===p.end)choices.push(p.rawEnd);
   if(position>p.start&&position<p.end)throw Error('請保留原書段落之間的換行。');
  }
 }
 if(!choices.length&&position===0)return 0;
 if(!choices.length&&position===projection.text.length)return projection.raw.length;
 if(!choices.length)throw Error('文字位置已變更，請重新選取。');
 return side==='right'?Math.max(...choices):Math.min(...choices);
}

export function rawSelection(projection,start,end){
 const a=rawPoint(projection,start,'right'),b=start===end?a:rawPoint(projection,end,'left');
 return {start:a,end:Math.max(a,b)};
}

export function textSelection(projection,start,end){
 // A drag or triple click can include half of a paragraph separator. Select the prose.
 for(const p of projection.parts.filter(p=>p.kind==='marker'&&p.value)){
  if(start>p.start&&start<p.end)start=p.end;
  if(end>p.start&&end<p.end)end=p.start;
 }
 if(start>=end)return null;
 return {...rawSelection(projection,start,end),viewStart:start,viewEnd:end};
}

export function replaceVisible(raw,unit,start,end,insertion){
 const p=projectText(raw,unit),range=rawSelection(p,start,end);
 const markers=p.parts.filter(x=>x.kind==='marker'&&x.rawStart>=range.start&&x.rawEnd<=range.end);
 const visible=markers.filter(x=>x.value);let from=range.start,at=0,rendered='';
 // When replacing across an original paragraph or object, retain its visible separator.
 for(const m of visible){
  const index=insertion.indexOf(m.value,at);
  if(index<0)throw Error('請保留原書段落之間的換行與插圖位置。');
  const hidden=markers.filter(x=>!x.value&&x.rawStart>=from&&x.rawEnd<=m.rawStart).map(x=>raw.slice(x.rawStart,x.rawEnd)).join('');
  rendered+=insertion.slice(at,index)+hidden+raw.slice(m.rawStart,m.rawEnd);from=m.rawEnd;at=index+m.value.length;
 }
 rendered+=insertion.slice(at)+markers.filter(x=>!x.value&&x.rawStart>=from).map(x=>raw.slice(x.rawStart,x.rawEnd)).join('');
 const result=raw.slice(0,range.start)+rendered+raw.slice(range.end);
 if(JSON.stringify(tokens(result))!==JSON.stringify(tokens(raw)))throw Error('這次修改會改變原書格式，請只編輯文字。');
 if(projectText(result,unit).text!==p.text.slice(0,start)+insertion+p.text.slice(end))throw Error('無法保留原書格式，請縮小修改範圍。');
 return result;
}

export function updateVisible(raw,unit,next){
 const old=projectText(raw,unit).text;if(old===next)return raw;
 let start=0,tail=0;
 while(start<old.length&&start<next.length&&old[start]===next[start])start++;
 while(tail<old.length-start&&tail<next.length-start&&old[old.length-1-tail]===next[next.length-1-tail])tail++;
 return replaceVisible(raw,unit,start,old.length-tail,next.slice(start,next.length-tail));
}
