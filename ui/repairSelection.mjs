import {projectText,rawSelection} from './textProjection.mjs';

// A textarea counts UTF-16 code units and renders CRLF as one LF.
// Stored revisions keep both the original Unicode text and EPUB anchors.
export function repairView(unit){
 const raw=unit?.translation||'';
 const view=projectText(raw,unit||{});
 const text=view.text.replace(/\r\n?/g,'\n');
 const map=[];
 for(let n=0;n<view.text.length;n++){
  map.push(n);
  if(view.text[n]==='\r'&&view.text[n+1]==='\n')n++;
 }
 map.push(view.text.length);
 return {text,range(start,end){
  if(!Number.isInteger(start)||!Number.isInteger(end)||start<0||start>=end||end>text.length)return null;
  const quote=text.slice(start,end);
  if(!quote.trim()||/[\r\n]/.test(quote)||Array.from(quote).length>4000)return null;
  try{
   const {start:a,end:b}=rawSelection(view,map[start],map[end]);
   if(raw.slice(a,b)!==quote||/(\[\[|\]\])/.test(quote))return null;
   const start_cp=Array.from(raw.slice(0,a)).length;
   return {before:quote,start_cp,end_cp:start_cp+Array.from(quote).length,revision:unit.selected,unit_version:unit.version};
  }catch{return null;}
 }};
}

export function occurrences(text,quote){
 const hits=[];
 if(quote.trim()&&!/[\r\n]/.test(quote)&&Array.from(quote).length<=4000){
  for(let at=text.indexOf(quote);at!==-1;at=text.indexOf(quote,at+1))hits.push(at);
 }
 return hits;
}

export function surroundings(text,at,quote){
 const left=Array.from(text.slice(Math.max(0,at-56),at)).slice(-24).join('');
 const end=at+quote.length;
 const right=Array.from(text.slice(end,end+56)).slice(0,24).join('');
 return {left,right};
}

export function canRepair(profile){
 return !!profile?.model&&profile.backend!=='convert'&&!['plain','galtransl','sakura'].includes(profile.output_mode);
}
