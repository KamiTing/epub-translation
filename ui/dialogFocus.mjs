// Keep keyboard users inside the top dialog, then return to its opening control.
export function installDialogFocus(doc=document){
 const selector='.overlay .modal',focusable='button,input,select,textarea,a[href],summary,[tabindex]';
 const visible=el=>el.isConnected&&!el.closest('[hidden]')&&el.getClientRects().length>0;
 const controls=el=>[...el.querySelectorAll(focusable)].filter(n=>visible(n)&&!n.disabled&&n.tabIndex>=0);
 let stack=[];
 function sync(){
  const dialogs=[...doc.querySelectorAll(selector)].filter(visible),previous=stack.at(-1);
  if(previous&&!dialogs.includes(previous.node)){
   const target=previous.trigger;
   if(target&&visible(target))target.focus({preventScroll:true});
  }
  stack=dialogs.map(node=>stack.find(s=>s.node===node)||{node,trigger:doc.activeElement});
  const top=stack.at(-1);if(!top)return;
  if(!top.node.hasAttribute('role'))top.node.setAttribute('role','dialog');
  if(top.node.getAttribute('aria-modal')!=='true')top.node.setAttribute('aria-modal','true');
  if(!top.node.hasAttribute('aria-label')&&!top.node.hasAttribute('aria-labelledby')){
   const title=top.node.querySelector('h1,h2,h3')?.textContent;if(title)top.node.setAttribute('aria-label',title);
  }
  if(!top.node.contains(doc.activeElement)){const first=controls(top.node)[0];if(first)first.focus({preventScroll:true});else{top.node.tabIndex=-1;top.node.focus({preventScroll:true});}}
 }
 function keydown(e){
  if(e.key!=='Tab'||e.isComposing)return;const top=stack.at(-1);if(!top)return;
  const list=controls(top.node),first=list[0],last=list.at(-1),current=doc.activeElement;
  if(!list.length){e.preventDefault();top.node.focus();}
  else if(e.shiftKey&&(current===first||!top.node.contains(current))){e.preventDefault();last.focus();}
  else if(!e.shiftKey&&(current===last||!top.node.contains(current))){e.preventDefault();first.focus();}
 }
 const observer=new MutationObserver(sync);observer.observe(doc.body,{childList:true,subtree:true,attributes:true,attributeFilter:['hidden','class','style']});
 doc.addEventListener('keydown',keydown,true);sync();
 return()=>{observer.disconnect();doc.removeEventListener('keydown',keydown,true);stack=[];};
}
