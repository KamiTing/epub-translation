// Only isolated synthetic-data suites. Never include ui_integrated_live here.
const {spawn,spawnSync}=require('node:child_process'),path=require('node:path'),fs=require('node:fs');
const root=path.resolve(__dirname,'..');
const suites=['ui_pages','ui_workspace','ui_library','ui_import_navigation','ui_connection_errors','ui_large_navigation','ui_close_save','ui_legacy_state','ui_images','ui_reader_hierarchy','ui_edition_recovery','ui_issues','ui_offline_flow','ui_editing','ui_pipeline'];
const result={started:new Date().toISOString(),scope:'synthetic EPUBs and controlled local model stubs; no external model calls',suites:[]};
const report=path.join(root,'../hierarchy-integration-validation.json');
function save(){fs.writeFileSync(report,JSON.stringify(result,null,2));}
async function run(name){return new Promise(resolve=>{
 const start=Date.now(),p=spawn(process.execPath,[path.join(__dirname,name+'.cjs')],{cwd:root,windowsHide:true,env:process.env});let output='',expired=false;
 const timer=setTimeout(()=>{expired=true;if(process.platform==='win32')spawnSync('taskkill',['/PID',String(p.pid),'/T','/F'],{windowsHide:true});else p.kill('SIGKILL');},90000);
 p.stdout.on('data',b=>{output+=b;});p.stderr.on('data',b=>{output+=b;});
 p.on('error',e=>{output+=e.message;});p.on('close',code=>{clearTimeout(timer);resolve({name,passed:code===0&&!expired,exit_code:code,timed_out:expired,elapsed_ms:Date.now()-start,output:output.slice(-10000)});});
 });}
(async()=>{for(const name of suites){console.log('Running '+name);const row=await run(name);result.suites.push(row);save();console.log((row.passed?'PASS ':'FAIL ')+name+' '+row.elapsed_ms+'ms');if(!row.passed){console.error(row.output);break;}}result.passed=result.suites.length===suites.length&&result.suites.every(s=>s.passed);result.finished=new Date().toISOString();save();process.exitCode=result.passed?0:1;})();
