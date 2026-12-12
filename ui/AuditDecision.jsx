import React from 'react';
import RevisionDiff from './RevisionDiff.jsx';
const labels={canonical_source:'原文名稱',source:'原文表記',target:'建議譯名',description:'說明',kind:'種類',relation:'關係',predicate:'關係',reason:'理由'};
export default function AuditDecision({decision:d,stage,onOpen}){
 const c=d.comparison||{},unit=c.kind==='unit';
 const title=unit?c.title:({entities:'人物／專名候選',aliases:'別名候選',relations:'關係候選'})[c.kind]||'審核項目';
 return <article className="review-finding audit-decision"><h3>{title} · {({approved:'模型檢查通過',rejected:'未通過',uncertain:'仍有疑點'})[d.verdict]}</h3>
 {!c.available?<p className="callout">缺少當次審核快照，無法還原修改前後；不以目前稿件代替。</p>:unit?<>
 {c.changed?<><p>{stage==='audit'?'長篇模型提出的修改':'本次複查實際檢查的版本'}，以下標出刪除與新增的文字。{d.verdict!=='approved'?'這份內容未獲通過，不代表已採用。':'檢查通過不等於已採用；仍以章節採用結果為準。'}</p><div className="audit-text-pair"><section><h4>修改前 · 當時初稿</h4><RevisionDiff before={c.before} after={c.after} side="before"/></section><section><h4>{stage==='audit'?'建議修改後':'送交複查的譯文'}</h4><RevisionDiff before={c.before} after={c.after} side="after"/></section></div></>:<><p><b>本次未修改初稿</b> · 本次檢查的是原有譯文。{d.verdict!=='approved'?'模型指出問題，但未提供替換稿。':''}</p><h4>當時送審譯文</h4><pre>{c.after}</pre></>}
 <details><summary>查看完整原文</summary><pre>{c.source}</pre></details>
 </>:<><p>本項審查人物、別名或關係候選，沒有正文替換稿。</p><dl>{Object.entries(c.value||{}).filter(([k,v])=>labels[k]&&typeof v==='string').map(([k,v])=><React.Fragment key={k}><dt>{labels[k]}</dt><dd>{v}</dd></React.Fragment>)}</dl></>}
 {d.fragment_decisions?.length>0&&<details><summary>查看分片判定（{d.fragment_decisions.filter(p=>p.verdict==='approved').length}／{d.fragment_decisions.length} 片通過）</summary>
 <ol>{d.fragment_decisions.map(p=><li key={p.id}><b>{{approved:'通過',uncertain:'仍有疑點',rejected:'未通過'}[p.verdict]}</b><p>{p.reason}</p><blockquote>{p.evidence.quote}</blockquote></li>)}</ol></details>}
 <h4>判斷理由</h4><p>{d.reason}</p><h4>引用原文</h4><blockquote>{d.evidence.quote}</blockquote><button onClick={onOpen}>開啟目前區塊</button></article>;
}
