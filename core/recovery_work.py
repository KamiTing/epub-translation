"""Reconcile an interrupted request without creating a new job or prompt."""
from model_routes import API_BACKENDS
import json
import time
import zlib

import dispatch_recovery as remote
import dispatch_state as state
import http_dispatch
import http_work
import input_integrity
import llama_draft
from store import Conflict


def _request(store,rid):
    row=store.db.execute('''SELECT r.*,j.config,j.state AS job_state,j.epoch AS current_epoch,
                j.book,c.reason,c.key_required FROM requests r JOIN jobs j ON r.job=j.id
                LEFT JOIN dispatch_context c ON c.request=r.id WHERE r.id=?''',(rid,)).fetchone()
    if not row:
        raise ValueError('找不到原始派送')
    return dict(row)


def _guard(store,row):
    if row['job_state'] in ('running','queued'):
        raise Conflict('工作仍在執行，請等候目前派送結束')
    if row['job_state']=='cancelled' or row['epoch']!=row['current_epoch'] or state.cancelled_parent(store,row['job']):
        raise Conflict('此工作已取消或已過期，不能寫回舊結果')
    if store.db.execute("""SELECT 1 FROM dispatch_decisions WHERE request=?""",(row['id'],)).fetchone():
        raise Conflict('已放棄的派送不能再次套用')


def _validate(store,row):
    _guard(store,row)
    snap=json.loads(row['snapshot'])
    scope=state.check(store,row['id'],snap)
    config=llama_draft.migrate_profile(json.loads(row['config']))
    if config.get('backend') not in API_BACKENDS:
        raise Conflict('此類工作不使用本機 HTTP 回覆')
    unit=store.unit(row['unit'])
    return unit,snap,config,scope


def _commit(store,submit,rid,text,**options):
    """Only reclaim unchanged repair reservations rolled back by crash cleanup."""
    with store.atomic_write():
        row=_request(store,rid)
        snap=json.loads(row['snapshot'])
        if snap.get('task')=='repair_review':
            for issue in snap['repair_spec']['issues']:
                store.db.execute("""UPDATE review_findings SET state='repairing'
                    WHERE id=? AND state='accepted' AND version=?""",(issue['id'],issue['version']))
        return submit(rid,text,_transaction=False,**options)


def _finish(store,row):
    db=store.db
    if not db.execute('SELECT receipt FROM requests WHERE id=?',(row['id'],)).fetchone()[0]:
        raise Conflict('未取得已保存回執')
    db.execute("""UPDATE jobs SET state=CASE WHEN done>=total THEN 'completed' ELSE 'interrupted' END,
        error=CASE WHEN done>=total THEN '已從保存結果復原' ELSE '已復原此段，其餘段落可從保存進度接續' END
        WHERE id=? AND epoch=? AND state NOT IN ('cancelled','completed')""",(row['job'],row['epoch']))
    db.execute("UPDATE dispatch_context SET reason=NULL WHERE request=?",(row['id'],))
    store.event('dispatch.recovered',dict(request=row['id'],job=row['job']))
    return dict(request=row['id'],state='recovered',reason='原結果已保存')


def _reject(store,rid,error):
    # Never include response text or exception pages in the history.
    if isinstance(error,Conflict):
        code,reason='changed','原文、選稿、派送權限或請求內容已變更，無法套用舊回覆'
    elif isinstance(error,input_integrity.InputBlocked):
        code,reason='integrity','輸入或輸出不完整，無法通過原始驗證'
    else:
        code,reason='invalid','已保存的回覆未通過原本的格式或內容驗證'
    with store.atomic_write():
        row=_request(store,rid)
        if row['receipt']:
            return dict(request=rid,state='recovered',reason='已有保存回執')
        if row['current_epoch']==row['epoch'] and row['job_state'] not in ('cancelled','running','queued'):
            store.db.execute('UPDATE dispatch_context SET reason=? WHERE request=?',(code,rid))
            if isinstance(error,input_integrity.InputBlocked) and error.code=='OUTPUT_TRUNCATED':
                state.truncated(store,rid)
                input_integrity.record(store,rid,'submit',error)
                return dict(request=rid,state='truncated',reason='已確認輸出截斷，可重新規劃較小範圍')
    return dict(request=rid,state=code,reason=reason+'。未重新派送。')


def offline(store,rid,translate,submit):
    """A crash during replay rolls back to the same already-durable answers."""
    try:
        with store.atomic_write():
            row=_request(store,rid)
            if row['receipt']:
                return dict(request=rid,state='recovered',reason='已有保存回執')
            pending=state._open_attempts(store,rid)
            if not pending or any(a['state'] in ('started','expired') for a in pending):
                raise Conflict('尚有未確認的派送或回覆已過期')
            unit,snap,config,scope=_validate(store,row)
            store.db.execute("UPDATE jobs SET state='paused' WHERE id=?",(row['job'],))
            def commit(request,text,**kwargs):
                return _commit(store,submit,request,text,**kwargs)
            try:
                recovered=http_work.execute(store,rid,unit,snap,config,scope,translate,commit,mode='offline')
                if isinstance(recovered,dict) and recovered.get('state')=='partial':
                    return recovered
            except http_dispatch.NeedMore as missing:
                store.db.execute("UPDATE dispatch_context SET reason='partial',remaining_wire=? WHERE request=?",(missing.wire,rid))
                store.db.execute("UPDATE jobs SET state='interrupted',error='已沿用已保存回覆，還有未派送內容' WHERE id=?",(row['job'],))
                return dict(request=rid,state='partial',reason='已完成本機驗證，仍缺後續回覆。按「接續缺少的部分」才會再呼叫模型。')
            return _finish(store,row)
    except (ValueError,KeyError,TypeError,IndexError,zlib.error) as error:
        return _reject(store,rid,error)


def _codex_result(store,entry,client_factory):
    rid=entry['request']
    with store.lock:
        row=store.db.execute("""SELECT r.receipt,c.payload FROM requests r
            JOIN request_dispatches d ON d.request=r.id LEFT JOIN dispatch_codex c
            ON c.attempt=d.id AND c.expires>=? WHERE r.id=? AND d.id=?""",
            (time.time(),rid,entry['attempt'])).fetchone()
        if row and row['receipt']:return {'state':'saved'}
        if row and row['payload'] is not None:
            return {'state':'local','candidates':[row['payload']]}
    if not entry.get('thread_id') or not entry.get('turn_id'):
        return dict(state='unknown',reason='原派送未保存完整遠端識別，未重新派送。')
    try:
        with client_factory(entry) as client:
            return remote.inspect_codex(client,entry)
    except (OSError,ValueError,KeyError,TypeError,TimeoutError):
        return dict(state='unknown',reason='無法讀取原 Codex 回合。請確認原工作環境與登入帳號，未重新派送。')


def codex(store,entry,client_factory,submit):
    """Check the journal before history. Recheck the authority after any I/O."""
    rid=entry['request']
    result=_codex_result(store,entry,client_factory)
    with store.atomic_write():
        row=_request(store,rid)
        if row['receipt']:
            return dict(request=rid,state='recovered',reason='已有保存回執')
        if entry not in state.remote_attempts(store,row['job']):
            raise Conflict('派送已另行處置')
        store.db.execute('UPDATE dispatch_remote SET status=?,checked=? WHERE attempt=?',
                         (result['state'],time.time(),entry['attempt']))
        if row['job_state']=='cancelled' or row['epoch']!=row['current_epoch'] or state.cancelled_parent(store,row['job']):
            return dict(request=rid,state='cancelled',reason='已取消，只更新查詢狀態，未寫回譯稿')
        _guard(store,row)
        if result['state'] in ('terminal','local'):
            candidates=list(dict.fromkeys(result.get('candidates',[])))
            for text in reversed(candidates):
                if len(text.encode('utf-8'))>http_dispatch.LIMIT or http_dispatch.SECRET.search(text):
                    continue
                try:
                    with store.atomic_write():
                        import chapter_routes
                        import codex_home
                        snap=json.loads(row['snapshot'])
                        chapter_routes.guard_packet(store,row['book'],snap,row['unit'])
                        if entry['origin']!=codex_home.LEGACY:
                            state.check(store,rid,snap)
                        store.db.execute("UPDATE jobs SET state='paused' WHERE id=?",(row['job'],))
                        _commit(store,submit,rid,text)
                        return _finish(store,row)
                except (ValueError,KeyError,TypeError,IndexError):
                    continue
            return dict(request=rid,state='unknown',reason='沒有通過原始驗證的 MCP 提交。保留待確認，未重新派送。')
        return dict(request=rid,state=result['state'],reason=result.get('reason','原回合還沒有結果'))


def recover(store,jid,translate,submit,client_factory,archive,*,only=None):
    with store.atomic_write():
        state.expire(store)
        job=store.db.execute('SELECT * FROM jobs WHERE id=?',(jid,)).fetchone()
        if not job:
            raise ValueError('工作不存在')
        if job['state'] in ('running','queued'):
            raise Conflict('工作仍在執行，請等待目前派送結束')
        rows=state.unknown(store,jid)
        if job['state']=='cancelled' and not rows:
            raise Conflict('已取消工作沒有待查回的派送')
        lookup={m['request']:m for m in state.remote_attempts(store,jid)}
    results=[]
    for row in rows:
        rid=row['id']
        if only and only!=rid:
            continue
        with store.lock:
            attempts=state._open_attempts(store,rid)
            cancelled=job['state']=='cancelled' or state.cancelled_parent(store,jid)
        entry=lookup.get(rid)
        if entry and entry.get('provider')=='codex':
            result=codex(store,entry,client_factory,submit)
            if result['state']=='recovered':
                archive(entry['attempt'])
        elif cancelled:
            result=dict(request=rid,state='cancelled',reason='已取消，保留派送紀錄。舊結果不會寫回。')
        elif any(a['state']=='started' for a in attempts):
            result=dict(request=rid,state='unknown',reason='沒有可確認的本機結果或可讀取的原回合，未重新派送。')
        elif any(a['state']=='expired' for a in attempts):
            result=dict(request=rid,state='expired',reason='暫存回覆已過期，仍保留派送保護。')
        else:
            result=offline(store,rid,translate,submit)
        results.append(result)
    return {'results':results}


def prepare_continuation(store,book,rid,body):
    if body.get('send_missing') is not True:
        raise ValueError('請先確認接續尚未完成的部分，這會使用模型額度')
    with store.atomic_write():
        state.expire(store)
        record=next((r for r in state.list_pending(store,book) if r['request']==rid),None)
        if (not record or record['state']!='partial' or record['job']!=body.get('job')
                or record['epoch']!=body.get('epoch') or record['cancelled']
                or [a['id'] for a in record['attempts']]!=body.get('attempts')):
            raise Conflict('請重新檢查原派送，僅能接續已完成離線驗證的工作')
        row=_request(store,rid)
        if store.db.execute("""SELECT 1 FROM jobs WHERE book=? AND id!=? AND state IN ('queued','running')""",
                            (book,row['job'])).fetchone():
            raise Conflict('同書已有進行中的工作，請等待結束')
        unit,snap,config,scope=_validate(store,row)
        state.require_scope_ready(store,book,snap,unit['id'],exclude=rid)
        if row['key_required']:
            key=body.get('api_key')
            if not isinstance(key,str) or not key or body.get('base_url')!=config.get('base_url'):
                raise Conflict('請先在相同服務網址的原模型設定輸入金鑰，金鑰不會保存')
            config['api_key']=key
        store.db.execute("UPDATE jobs SET state='running',error='接續尚未完成的部分' WHERE id=?",(row['job'],))
        store.db.execute("UPDATE dispatch_context SET reason=NULL WHERE request=?",(rid,))
        store.event('dispatch.continue',dict(job=row['job'],request=rid,actor='desktop_user'))
        return row,unit,snap,config,scope


def continue_missing(store,work,translate,submit,control,root):
    row,unit,snap,config,scope=work
    rid=row['id']
    try:
        import local_services,model_reports,model_routes
        model_routes.validate_job(config)
        def commit(request,text,**kwargs):
            with store.atomic_write():
                receipt=_commit(store,submit,request,text,**kwargs)
                _finish(store,row)
                return receipt
        with model_reports.observe(config,store=store,rid=rid) as metrics, \
                local_services.pool.hold(root,config,control['cancel'],metrics):
            http_work.execute(store,rid,unit,snap,config,scope,translate,commit,mode='continue',
                              cancel=control['cancel'],pause=control['pause'])
    except Exception as error:
        with store.atomic_write():
            if isinstance(error,input_integrity.InputBlocked):
                input_integrity.record(store,rid,'submit',error)
                if error.code=='OUTPUT_TRUNCATED':
                    state.truncated(store,rid)
            store.db.execute("""UPDATE jobs SET state='failed',error='接續未完成，請檢查派送紀錄'
                       WHERE id=? AND epoch=? AND state NOT IN ('cancelled','completed')""",(row['job'],row['epoch']))
    finally:
        control['finished']=True


def history(store,book):
    with store.atomic_write():
        state.expire(store)
        pending=state.list_pending(store,book)
        # Include previous decisions even after cancellation or when a job
        # no longer appears in the last 30 jobs on the home screen.
        recent=store.rows("""SELECT r.id AS report_id,d.state,d.created,a.outcome,a.number,dec.reason AS decision,
                   dec.actor,dec.created AS decided,u.chapter,u.ordinal,
                   json_extract(j.config,'$.model') AS model,json_extract(j.config,'$.backend') AS backend,
                   coalesce(json_extract(j.config,'$._pipeline_stage'),json_extract(j.config,'$.task'),'translate') AS stage,
                   r.receipt IS NOT NULL AS saved
                FROM request_dispatches d JOIN requests r ON d.request=r.id JOIN jobs j ON r.job=j.id
                LEFT JOIN dispatch_answers a ON a.attempt=d.id LEFT JOIN units u ON u.id=r.unit
                LEFT JOIN dispatch_decisions dec ON dec.request=r.id
                WHERE j.book=? AND (d.state IN ('abandoned','rejected','truncated') OR r.receipt IS NOT NULL)
                ORDER BY coalesce(dec.created,d.updated) DESC,d.rowid DESC LIMIT 20""",(book,))
        import model_reports
        for item in recent:item['inference']=model_reports.read(store,item.pop('report_id'))
        for item in pending:item['inference']=model_reports.read(store,item['request'])
        return dict(pending=pending,history=recent,effort_alerts=list(model_reports.alerts(store,book)))
