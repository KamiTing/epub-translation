const {_electron}=require('playwright-core'),fs=require('fs'),path=require('path'),assert=require('assert/strict'),{spawnSync}=require('child_process');
const root=process.env.EPUB_APP_ROOT||path.resolve(__dirname,'..'),out=path.resolve(__dirname,'../..');
fs.mkdirSync(path.join(__dirname,'artifacts'),{recursive:true});
const data=fs.mkdtempSync(path.join(__dirname,'artifacts/pipeline-ui-'));
const seed=spawnSync(path.join(root,'.runtime/python/Scripts/python.exe'),[path.join(__dirname,'seed_pipeline_ui.py'),data],{windowsHide:true});assert.equal(seed.status,0,seed.stderr.toString());const info=JSON.parse(seed.stdout.toString());
(async()=>{let app;const errors=[];try{
 app=await _electron.launch({executablePath:path.join(root,'.runtime/electron/electron.exe'),args:[root],cwd:root,env:{...process.env,EPUB_DATA_DIR:data}});
 const p=await app.firstWindow();p.setDefaultTimeout(15000);p.on('pageerror',e=>errors.push(e.message));await p.setViewportSize({width:1366,height:900});await p.getByRole('heading',{name:'今天想處理哪一本書？'}).waitFor();
 // Fixture setup only: seed saved model preferences, never a live model endpoint.
 await p.evaluate(profiles=>{for(const [k,v] of Object.entries(profiles))localStorage.setItem('model-profile:'+k,JSON.stringify(v));},info.profiles);await p.reload();await p.getByRole('heading',{name:'今天想處理哪一本書？'}).waitFor();
 await p.getByRole('button',{name:'回到上次專案'}).click();await p.getByRole('button',{name:'查看／修改工作稿'}).click();await p.getByLabel('譯文編輯').waitFor();await p.getByRole('button',{name:'流程與接續'}).click();
 const panel=p.getByLabel('四階段自動翻譯',{exact:true});await panel.waitFor();
 await panel.getByRole('button',{name:'從保存進度續跑',exact:true}).waitFor();assert.match(await panel.innerText(),/已處理 1\/2 章/);
 await p.screenshot({path:path.join(out,'pipeline-paused-ui.png')});
 await panel.getByRole('button',{name:'從保存進度續跑',exact:true}).click();
 await panel.getByRole('status').filter({hasText:'全部章節通過'}).waitFor();assert.match(await panel.innerText(),/已處理 2\/2 章/);
 await panel.getByText('各階段時間與 Token',{exact:true}).click();assert.match(await panel.innerText(),/用量未知紀錄/);
 await panel.getByRole('button',{name:'查看審核紀錄'}).last().click();
 const dialog=p.getByRole('dialog',{name:'四階段審核紀錄'});await dialog.waitFor();assert.match(await dialog.innerText(),/模型檢查通過/);assert.match(await dialog.innerText(),/複查/);
 await p.screenshot({path:path.join(out,'pipeline-audit-ui.png')});
 await dialog.getByRole('button',{name:'開啟原文區塊'}).first().click();await dialog.waitFor({state:'hidden'});await p.getByLabel('譯文編輯').waitFor();
 assert.deepEqual(errors,[]);fs.writeFileSync(path.join(out,'pipeline-ui-validation.json'),JSON.stringify({passed:true,remote_model_calls:0,fixture:'two synthetic chapters; mock responses saved before launch',checks:['startup retains paused checkpoint','resume from UI completes remaining adoption','two chapters completed','timings and token table','audit and recheck evidence','open source closes dialog'],page_errors:errors,data},null,2));console.log('Pipeline GUI passed; no remote model calls');
 }finally{if(app)await app.close();}})().catch(e=>{console.error(e);process.exitCode=1;});
