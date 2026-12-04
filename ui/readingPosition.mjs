function textNodes(root){const walker=document.createTreeWalker(root,NodeFilter.SHOW_TEXT,{acceptNode:n=>n.parentElement.closest('rt,rp,small.reader-untranslated')?NodeFilter.FILTER_REJECT:NodeFilter.FILTER_ACCEPT});const rows=[];let n;while(n=walker.nextNode())rows.push(n);return rows;}
export function capturePosition(root,vertical,base){
 const box=root.getBoundingClientRect();let best=null,bestScore=Infinity;
 for(const node of textNodes(root)){
  const bounds=document.createRange();bounds.selectNodeContents(node);const nr=bounds.getBoundingClientRect();if(nr.bottom<=box.top||nr.top>=box.bottom||nr.right<=box.left||nr.left>=box.right)continue;
  let offset=0;for(const ch of node.textContent){const range=document.createRange();range.setStart(node,offset);range.setEnd(node,offset+ch.length);const r=range.getBoundingClientRect();
   if(r.width&&r.height&&r.bottom>box.top+4&&r.top<box.bottom&&r.right>box.left&&r.left<box.right){const score=vertical?Math.abs(box.right-r.right)*10000+Math.max(0,r.top-box.top):Math.abs(r.top-box.top)*10000+Math.max(0,r.left-box.left);if(score<bestScore){bestScore=score;best={node,offset};}break;}offset+=ch.length;
  }
 }
 if(!best)return null;const part=best.node.parentElement.closest('[data-reader-part]'),unit=best.node.parentElement.closest('[data-reader-unit]');if(!unit)return null;
 const container=part||unit,rows=textNodes(container);let count=best.offset;for(const n of rows){if(n===best.node)break;count+=n.textContent.length;}
 return {...base,positionVersion:2,anchor:unit.dataset.readerUnit,part:part?.dataset.readerPart||null,textOffsetUtf16:count,sourceHash:unit.dataset.sourceHash,selectedRevision:unit.dataset.selectedRevision};
}
export function restorePosition(root,pos,vertical){
 const unit=[...root.querySelectorAll('[data-reader-unit]')].find(e=>e.dataset.readerUnit===pos?.anchor);if(!unit)return false;
 const part=[...unit.querySelectorAll('[data-reader-part]')].find(e=>e.dataset.readerPart===pos.part)||unit;
 const stale=(pos.sourceHash&&pos.sourceHash!==unit.dataset.sourceHash)||(pos.view!=='source'&&pos.selectedRevision!==undefined&&pos.selectedRevision!==unit.dataset.selectedRevision);
 let offset=stale?0:Math.max(0,pos.textOffsetUtf16||0);for(const node of textNodes(part)){if(offset>=node.textContent.length){offset-=node.textContent.length;continue;}const range=document.createRange();range.setStart(node,offset);range.setEnd(node,Math.min(node.textContent.length,offset+1));const r=range.getBoundingClientRect(),box=root.getBoundingClientRect();if(vertical)root.scrollLeft+=r.right-box.right+12;else root.scrollTop+=r.top-box.top-12;return true;}
 part.scrollIntoView({block:'start',inline:'start'});return true;
}
