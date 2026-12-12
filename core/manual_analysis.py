"""Manual combined reviews retain candidates without adopting translations.

The parent job owns pause/resume; child jobs use the exact automated executor.
Only credentials live in RUNTIME, never in persisted configuration.
"""
import json,threading,time
import analysis_planning,analysis_windows,analysis_execution,book_pipeline,chapter_review
from store import Conflict,dumps,uid

RUNTIME={}

def setup(store):
    store.db.execute('CREATE TABLE IF NOT EXISTS manual_analysis(job TEXT PRIMARY KEY,plan TEXT,result TEXT)')

def recover(store):
    setup(store)
    with store.db:
        store.db.execute("UPDATE jobs SET state='paused',error='程式已重新啟動；保留完成窗口，確認連線後可續跑' WHERE id IN (SELECT job FROM manual_analysis WHERE result IS NULL) AND state='interrupted'")

def owns(store,jid):
    setup(store)
    return store.db.execute('SELECT plan,result FROM manual_analysis WHERE job=?',(jid,)).fetchone()

def progress(store,jid,pid):
    rows=store.rows('SELECT state FROM stage_tasks WHERE plan=?',(pid,))
    active=[r for r in rows if r['state']!='superseded']
    store.db.execute('UPDATE jobs SET done=?,total=? WHERE id=?',
        (sum(r['state']=='completed' for r in active),len(active),jid))

def launch(store,jid,config,worker,controls):
    runtime=RUNTIME.get(jid)
    if runtime and runtime['thread'].is_alive():raise Conflict('前一個窗口仍在收尾，請稍候再續跑')
    row=store.db.execute('SELECT book,config,state FROM jobs WHERE id=?',(jid,)).fetchone()
    saved=json.loads(row['config']);pid=owns(store,jid)['plan']
    if book_pipeline.safe_config(config)!=book_pipeline.safe_config(saved):raise Conflict('續跑必須使用原模型與原設定')
    if row['state'] in ('completed','cancelled'):raise Conflict('此工作已結束')
    if store.db.execute("SELECT 1 FROM jobs WHERE book=? AND id!=? AND state IN ('running','queued','paused')",(row['book'],jid)).fetchone():raise Conflict('這本書另有工作進行中')
    book_pipeline.block_manual(store,row['book'])
    stop=threading.Event();runtime={'stop':stop,'config':config}
    config=dict(config,task=chapter_review.TASK,_manual_parent=jid,language=saved['language'])
    def run():
        try:
            result=analysis_execution.execute(store,pid,row['book'],config,worker,controls,stop.is_set,
                on_progress=lambda:progress(store,jid,pid))
            with store.lock,store.db:
                if result:
                    store.db.execute('UPDATE manual_analysis SET result=? WHERE job=?',(result,jid))
                state=store.db.execute('SELECT state FROM jobs WHERE id=?',(jid,)).fetchone()[0]
                if state!='cancelled':store.db.execute('UPDATE jobs SET state=?,error=? WHERE id=?',
                    ('completed' if result else 'paused','候選已保存，尚未採用' if result else '已保存窗口，續跑只處理剩餘部分',jid))
        except Exception as e:
            with store.lock,store.db:
                store.db.execute("UPDATE jobs SET state='paused',error=? WHERE id=? AND state!='cancelled'",(str(e)[:600],jid))
        finally:
            runtime['config']={k:v for k,v in config.items() if k!='api_key'}
    runtime['thread']=threading.Thread(target=run,daemon=True);RUNTIME[jid]=runtime
    with store.db:store.db.execute("UPDATE jobs SET state='running',error=NULL WHERE id=?",(jid,))
    runtime['thread'].start()

def start(store,bid,body,worker,controls):
    setup(store);config=dict(body['config'])
    with store.lock,store.db:
        book_pipeline.block_manual(store,bid)
        if store.db.execute("SELECT 1 FROM jobs WHERE book=? AND state IN ('running','queued','paused')",(bid,)).fetchone():raise Conflict('這本書已有工作')
        snapshot=analysis_planning.prepare(store,bid,body.get('chapters'),config,lookup_limit=body.get('lookup_limit',60000))
        preview=analysis_planning.preview(snapshot,config)
        if body.get('preview_revision') and body['preview_revision']!=preview['preview_revision']:raise Conflict('範圍、稿件或人物資料已改變，請重新預覽')
        jid=uid();pid=analysis_windows.create(store,jid,-1,snapshot,config)
        saved=book_pipeline.safe_config(config)
        saved.update(task=chapter_review.TASK,language=snapshot['source_language'],chapters=[c['chapter'] for c in snapshot['draft_chapters']],manual_windows=True)
        store.db.execute("INSERT INTO jobs(id,book,config,state,total,created) VALUES(?,?,?,'queued',?,?)",(jid,bid,dumps(saved),preview['source_windows'],time.time()))
        store.db.execute('INSERT INTO manual_analysis VALUES(?,?,NULL)',(jid,pid))
        launch(store,jid,dict(config,language=snapshot['source_language']),worker,controls)
    return {'id':jid,**preview}

def action(store,jid,body,worker,controls):
    with store.lock,store.db:
        row=store.db.execute('SELECT config,state FROM jobs WHERE id=?',(jid,)).fetchone()
        if row['state'] in ('completed','cancelled'):raise Conflict('此工作已結束')
        runtime=RUNTIME.get(jid)
        if body['action']=='resume':
            config=json.loads(row['config'])
            # Only the credential may be refreshed; the persisted model is authoritative.
            supplied=body.get('config')
            if supplied is not None and book_pipeline.safe_config(supplied)!=book_pipeline.safe_config(config):raise Conflict('目前模型設定不同；請恢復此工作的原設定後續跑')
            config['api_key']=(supplied or {}).get('api_key') or (runtime or {}).get('config',{}).get('api_key','')
            launch(store,jid,config,worker,controls)
        elif body['action'] in ('pause','cancel'):
            if runtime:runtime['stop'].set()
            store.db.execute('UPDATE jobs SET state=?,error=? WHERE id=?',
                ('cancelled' if body['action']=='cancel' else 'paused','目前窗口完成後停止；已保存結果保留',jid))
        else:raise ValueError('未知動作')
    return {'ok':True}
