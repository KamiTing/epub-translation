const crypto=require('node:crypto');
module.exports=function attachCloseGuard(window,ipcMain,dialog){
 let allowed=false,busy=false,pending=null;
 const receive=(event,result)=>{if(event.sender!==window.webContents||!pending||result?.id!==pending.id)return;const wait=pending;pending=null;clearTimeout(wait.timer);result.ok?wait.resolve():wait.reject(Error(String(result.error||'保存失敗').slice(0,1000)));};
 ipcMain.on('close-state-saved',receive);
 window.on('closed',()=>{ipcMain.removeListener('close-state-saved',receive);if(pending){clearTimeout(pending.timer);pending.reject(Error('視窗已關閉'));pending=null;}});
 window.on('close',async event=>{
  if(allowed)return;event.preventDefault();if(busy)return;busy=true;
  try{
   await new Promise((resolve,reject)=>{const id=crypto.randomUUID();pending={id,resolve,reject,timer:setTimeout(()=>{pending=null;reject(Error('保存逾時，請確認核心連線後重試。'));},10000)};window.webContents.send('save-before-close',id);});
   allowed=true;
  }catch(error){
   if(!window.isDestroyed()){
    const answer=await dialog.showMessageBox(window,{type:'warning',title:'尚未完成保存',message:'設定或工作狀態尚未保存完成。',detail:String(error.message),buttons:['留在程式','仍要關閉（可能遺失未保存變更）'],defaultId:0,cancelId:0,noLink:true});
    allowed=answer.response===1;
   }
  }finally{busy=false;if(allowed&&!window.isDestroyed())window.close();}
 });
 return {isAllowed:()=>allowed};
};
