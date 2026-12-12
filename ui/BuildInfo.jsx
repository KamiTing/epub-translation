import React,{useState} from 'react';

export default function BuildInfo(){
  const [build,setBuild]=useState(null),[error,setError]=useState('');
  async function load(event){
    if(!event.currentTarget.open||build)return;
    try{const result=await window.epub.api('GET','/health');setBuild(result.build);setError(result.build?'':'目前核心未提供建置資訊。');}
    catch(e){setError(e.message);}
  }
  return <details onToggle={load}><summary>關於譯本工房</summary>{error?<p role="alert">{error}</p>:build?<><p>版本 {build.version}</p><p>建置識別 <code>{build.build_id}</code></p></>:<p>讀取版本中…</p>}</details>;
}
