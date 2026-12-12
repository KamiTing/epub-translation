import React,{useState,useEffect} from 'react';

const steps=[['translate','初譯','小段模型先翻譯'],['check','全章核對','長篇模型理解與回查'],['review','人工校閱與匯出','手動修改、閱讀與匯出']];
export const statusLabel=state=>({queued:'排隊中',running:'處理中',paused:'已暫停',completed:'已完成',failed:'未完成',cancelled:'已取消',interrupted:'已中斷'}[state]||state);
export function WorkflowSteps({step,onChange}){
 return <nav className="workflow-steps" aria-label="翻譯工作流程">{steps.map(([id,title,detail],i)=><button key={id} aria-label={'步驟 '+(i+1)+'：'+title} aria-current={(step===id||step==='prepare'&&id==='translate')?'step':undefined} onClick={()=>onChange(id)}><span className="step-number">{i+1}</span><span><b>{title}</b><small>{detail}</small></span></button>)}</nav>;
}
export function Preparation({translation,understanding,context,onSettings,onUnderstand,onTerms,onNext}){
 return <section className="workflow-panel prepare-panel"><div className="eyebrow">選好模型，先產生初稿</div><h2>先翻譯，再核對整章</h2><p className="muted">先用小段模型逐區塊初譯，再讓長篇模型核對人物關係與重要詞語；最後只修有問題的區塊。</p>
  <div className="model-cards"><article><span className="eyebrow">小段翻譯</span><h3>{translation.backend==='convert'?'本機簡繁轉換':translation.model||'尚未選擇模型'}</h3><p>逐區塊翻譯、校對與選段重寫</p><button onClick={()=>onSettings('translation')}>設定小段模型</button></article><article><span className="eyebrow">長篇理解</span><h3>{understanding.model||'尚未選擇模型'}</h3><p>初稿完成後，核對整章或多章並回查原文</p><button onClick={()=>onSettings('understanding')}>設定長篇模型</button></article></div>
  <p className="muted">已有 {context.terms} 個核准人物／術語可供初譯使用。新辨識的稱呼先保留為暫定，核對後再加入詞庫。</p>
  <div className="workflow-actions"><button className="primary" onClick={onNext}>前往初譯 →</button></div>
 </section>;
}
export function TranslationPanel({languages,api,book,chapter,config,context,scope,onScope,onlyMissing,onOnlyMissing,busy,ongoing,active,chapterTitle,onStart,onSettings,onReview,onCheck,progress,job,chapters}){
 const [counts,setCounts]=useState(null),[previewError,setPreviewError]=useState('');
 useEffect(()=>{let live=true;setCounts(null);setPreviewError('');api(`/books/${book.id}/translation-preview`,{scope,chapter,unit:active?.id,draft_policy:onlyMissing?'reuse':'retranslate'}).then(r=>{if(live)setCounts(r);}).catch(e=>{if(live)setPreviewError(e.message);});return()=>{live=false;};},[book.id,scope,chapter,active?.id,active?.version,onlyMissing,job?.done,job?.state]);
 return <section className="workflow-panel translate-panel"><div className="eyebrow">選好範圍，就能開始</div><h2>{languages?.local?'在本機整理本次範圍':config.backend==='convert'?'將內容轉成臺灣繁體中文':'開始翻譯這本書'}</h2>
  <div className="translation-model"><div><small>{languages?.local?'處理方式':'小段翻譯模型'}</small><b>{languages?.local?languages.label:config.backend==='convert'?'本機簡繁轉換':config.model||'尚未選擇模型'}</b></div><button onClick={onSettings}>更換模型</button></div>
  <label className="field-label" htmlFor="translation-scope">這次要處理多少內容？</label><select id="translation-scope" aria-label="處理範圍" value={scope} onChange={e=>onScope(e.target.value)}><option value="chapter">目前章節 · {chapterTitle||'請從左側選擇'}</option><option value="book">整本書</option><option value="selected" disabled={!active}>目前區塊{active?' · '+(active.ordinal+1):'（先選取區塊）'}</option></select>
  <label>已有譯稿怎麼處理？<select aria-label="只翻譯的初稿處理方式" value={onlyMissing?'reuse':'retranslate'} onChange={e=>onOnlyMissing(e.target.value==='reuse')}><option value="reuse">沿用已有初稿</option><option value="retranslate">全部重新翻譯</option></select></label><p>人工鎖定稿與未保存編輯保留；新初稿成為目前版本，舊版本可在版本紀錄查看。</p>
  <p className="muted">{context.active?'將讀取相應章節的核准大綱與相關詞庫。':'尚未啟用大綱，使用原文前後文與核准詞庫。'} 已有的人工譯稿會保留，新結果存為候選。</p>
  {counts&&config.task!=='proofread'&&<p role="status">沿用 {counts.reuse} 段 · 新翻譯 {counts.translate} 段 · 保留人工稿／編輯 {counts.protected} 段</p>}{previewError&&<p role="alert">{previewError}</p>}
  <div className="workflow-actions"><button className="primary" disabled={languages?.blocked||languages?.multiple||busy||ongoing||(config.task!=='proofread'&&(!counts||!counts.translate))||scope==='selected'&&!active||!languages?.local&&config.backend!=='convert'&&!config.model} onClick={onStart}>{ongoing?'正在處理…':languages?.local?'開始本機整理':config.backend==='convert'?'開始轉換':config.task==='proofread'?'開始校對':'開始翻譯'}</button><button onClick={onCheck}>改為長篇核對</button><button onClick={onReview}>收起選項，返回正文</button></div>
  {job&&<section className="translation-job" aria-label="最近初譯工作"><b>{job.scope==='chapter'?chapters.find(c=>c.id===job.chapter)?.title||'章節工作':job.scope==='selected'?'單一區塊工作':job.scope==='book'?'全書工作':'最近翻譯工作'} · {statusLabel(job.state)}</b><p>本次已保存 {job.done} / {job.total} 區塊 · 尚未完成 {Math.max(0,job.total-job.done)} 區塊</p><progress max={Math.max(1,job.total)} value={job.done}/>{['failed','cancelled','interrupted'].includes(job.state)&&<><p role="alert">{job.error||'工作中斷，已保存內容保留。'}</p><p>已保存的初稿仍保留。確認上方處理範圍並選擇「沿用已有初稿」，再開始即可續翻。</p></>}</section>}
  <div className="translation-completion"><div><span>{scope==='book'?'全書':scope==='selected'?'目前區塊':chapterTitle||'本章'} · 已有初稿</span><b>{progress.done} / {progress.total} 區塊</b></div><progress max={Math.max(1,progress.total)} value={progress.done}/><small>已有初稿不代表已核對。完成一章後，進入全章核對再確認修正。</small></div>
 </section>;
}
