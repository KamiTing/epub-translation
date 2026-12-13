"""Shared durable analysis executor for manual review and automated pipelines."""
import json,time
import analysis_windows,chapter_review,stage_windows,input_integrity,dispatch_state
from store import dumps,uid


def execute(store,pid,bid,config,worker,controls,stopped,on_job=lambda jid:None,on_progress=lambda:None):
    def replan(job,ordinal):
        dispatch_state.require_job_ready(store,job)
        state=input_integrity.job_state(store,job)
        return any(i['code']=='OUTPUT_TRUNCATED' for i in state.get('input_issues',[])) and analysis_windows.split_failed(store,pid,ordinal)
    while True:
        if stopped():return False
        with store.lock,store.db:
            stage_windows.verify(store,pid)
            task=analysis_windows.next_task(store,pid,config)
            if task is None:break
            ordinal=task['ordinal']
            if task['job']:
                saved=store.db.execute('SELECT receipt FROM requests WHERE job=? AND receipt IS NOT NULL ORDER BY rowid DESC LIMIT 1',(task['job'],)).fetchone()
                if saved:
                    store.db.execute("UPDATE stage_tasks SET state='completed',result=? WHERE plan=? AND ordinal=?",(saved[0],pid,ordinal))
                    on_progress();continue
                dispatch_state.require_job_ready(store,task['job'])
                if replan(task['job'],ordinal):continue
            packet=json.loads(task['snapshot'])
            import receipt_scope
            receipt_scope.pin_lookups(store,None,packet,plan=pid)
            chapter_review.verify(store,packet)
            if not stage_windows.fits(packet,config):
                prior=store.db.execute("SELECT json_extract(data,'$.prior') FROM stage_window_plans WHERE id=?",(pid,)).fetchone()
                if prior and prior[0] and analysis_windows.split_failed(store,pid,ordinal):
                    continue
                raise input_integrity.InputBlocked('已保存長篇窗口超過目前預算，未重送模型')
            cfg=dict(config,_analysis_snapshot=packet,_stage_window={'plan':pid,'ordinal':ordinal,'kind':'synthesis' if packet.get('_analysis_plan') else 'analysis'})
            ids=list(chapter_review.units(packet)) or list(packet['_sources'])
            if not ids:raise ValueError('長篇窗口缺少來源')
            jid=uid();persist={k:v for k,v in cfg.items() if k not in ('api_key','_analysis_snapshot')}
            store.db.execute('INSERT INTO jobs(id,book,config,state,total,created) VALUES(?,?,?,?,?,?)',(jid,bid,dumps(persist),'queued',1,time.time()))
            store.db.execute("UPDATE stage_tasks SET state='running',job=? WHERE plan=? AND ordinal=?",(jid,pid,ordinal))
            import threading
            controls[jid]={'cancel':threading.Event(),'pause':threading.Event(),'finished':False}
            on_job(jid);on_progress();terms=store.terms(bid)
        started=time.time();worker(jid,[ids[0]],cfg,terms)
        with store.lock,store.db:
            store.db.execute('INSERT OR REPLACE INTO pipeline_stage_times VALUES(?,?,?,?)',(jid,started,time.time(),time.time()-started))
            saved=store.db.execute('SELECT receipt FROM requests WHERE job=? AND receipt IS NOT NULL ORDER BY rowid DESC LIMIT 1',(jid,)).fetchone()
            if not saved:
                if replan(jid,ordinal):continue
                job=store.db.execute('SELECT error FROM jobs WHERE id=?',(jid,)).fetchone()
                raise ValueError(job['error'] or '長篇窗口尚未保存結果')
            store.db.execute("UPDATE stage_tasks SET state='completed',result=? WHERE plan=? AND ordinal=?",(saved[0],pid,ordinal));on_progress()
    with store.lock,store.db:
        stage_windows.verify(store,pid)
        final=store.db.execute('SELECT result FROM stage_tasks WHERE plan=? ORDER BY ordinal DESC LIMIT 1',(pid,)).fetchone()
        result=json.loads(final[0])['review_id']
        store.db.execute('UPDATE analysis_plans SET result=? WHERE id=?',(result,pid))
        return result
