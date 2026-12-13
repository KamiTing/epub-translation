import React from 'react';

export default function ExportLinks({report,draft,finished=false,layout=false}) {
  const links=report?.unresolved_links||[], count=report?.preserved_notes||0;
  if(!links.length&&!count)return null;
  return <section aria-label="註腳與連結" className="callout" style={{overflowWrap:'anywhere'}}>
    {count>0&&<p>保留 {count} 則原書註腳。註腳沿用原文，可從正文連到附註。</p>}
    {!!links.length&&<><strong>{layout?(finished?'整理版已略過':'整理版將略過'):finished?'試閱草稿已略過':draft?'試閱草稿將略過':'完整閱讀版無法保留'} {links.length} 個連結</strong>
      {!finished&&<p>{draft||layout?'連結文字會保留，無法前往下列目標。':'請先修正來源或改用試閱草稿。'}</p>}
      <ul style={{maxHeight:'16rem',overflowY:'auto'}}>{links.map(({path,href,reason},i)=><li key={i}>{path} → {href}（{reason}）</li>)}</ul></>}
  </section>;
}
