const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
const hash=data=>crypto.createHash('sha256').update(data).digest('hex');
function canonical(file){return (fs.existsSync(file)?fs.realpathSync(file):path.join(fs.realpathSync(path.dirname(file)),path.basename(file))).toLowerCase();}
function saveCopy(file,result,{exclusive=false,extension='epub'}={}){
 if(path.extname(file).toLowerCase()!=='.'+extension)throw Error('請另存為 .'+extension+' 檔案');
 const target=canonical(file),root=canonical(result.protected_root),relative=path.relative(root,target);
 if(!relative||(!relative.startsWith('..'+path.sep)&&relative!=='..'&&!path.isAbsolute(relative)))throw Error('請選擇書庫管理目錄以外的位置，不能覆寫工作資料或閱讀成品');
 if(fs.existsSync(file)&&hash(fs.readFileSync(file))===result.source_sha256)throw Error('不能覆寫原始 '+extension.toUpperCase()+'，請另存新檔');
 const bytes=Buffer.from(result.data,'base64');if(hash(bytes)!==result.sha256)throw Error('成品副本校驗失敗');
 const temporary=file+'.tmp-'+crypto.randomUUID();try{const fd=fs.openSync(temporary,'wx');try{fs.writeFileSync(fd,bytes);fs.fsyncSync(fd);}finally{fs.closeSync(fd);}
 if(exclusive){try{fs.linkSync(temporary,file);}catch(error){if(error.code==='EEXIST')throw Error('請另存新檔，這個檔名已經存在');throw error;}}else fs.renameSync(temporary,file);
 }finally{if(fs.existsSync(temporary))fs.unlinkSync(temporary);}
 return {path:file,sha256:result.sha256};
}
module.exports={saveCopy};
