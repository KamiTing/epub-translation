import React,{useMemo} from 'react';
import {textDiff} from './textDiff.mjs';
export default function RevisionDiff({before,after,side}){
 const parts=useMemo(()=>textDiff(before,after),[before,after]);
 return <pre>{parts.filter(p=>p.kind!==(side==='before'?'add':'remove')).map((p,i)=>p.kind==='same'?p.text:side==='before'?<del key={i}>{p.text}</del>:<ins key={i}>{p.text}</ins>)}</pre>;
}
