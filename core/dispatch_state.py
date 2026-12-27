"""Durable transport state, independent of validation, billing and job status."""
import json
import time
from store import Conflict, dumps, uid
from review_context import digest

# A durable answer still prevents a new prompt until validated and receipted.
OPEN = "('started','stored','checkpoint','expired','invalid','partial')"
CONTRACT = 'dispatch.v1'
RETENTION = 7*86400


class DeliveryUnknown(ValueError):
    pass


def setup(store):
    db=store.db
    import model_reports
    model_reports.setup(db)
    db.execute('CREATE TABLE IF NOT EXISTS request_dispatches(id TEXT PRIMARY KEY,request TEXT,state TEXT,created REAL,updated REAL)')
    db.execute('CREATE INDEX IF NOT EXISTS dispatch_by_request ON request_dispatches(request,state)')
    db.execute('CREATE INDEX IF NOT EXISTS dispatch_by_state ON request_dispatches(state,request)')
    db.execute('CREATE TABLE IF NOT EXISTS dispatch_remote(attempt TEXT PRIMARY KEY,provider TEXT,thread_id TEXT,turn_id TEXT,status TEXT,checked REAL)')
    # Keep the six-column legacy transport table compatible with older installations.
    db.execute('''CREATE TABLE IF NOT EXISTS dispatch_codex(
        attempt TEXT PRIMARY KEY REFERENCES dispatch_remote(attempt),origin TEXT NOT NULL,
        principal TEXT NOT NULL,payload TEXT,expires REAL)''')
    db.execute('''CREATE TABLE IF NOT EXISTS dispatch_context(
         request TEXT PRIMARY KEY,contract TEXT NOT NULL,basis TEXT NOT NULL,scope TEXT NOT NULL,
         created REAL NOT NULL,reason TEXT,key_required INTEGER NOT NULL DEFAULT 0,
         local_inputs TEXT,remaining_wire TEXT)''')
    db.execute('''CREATE TABLE IF NOT EXISTS dispatch_answers(
         attempt TEXT PRIMARY KEY,request TEXT NOT NULL,number INTEGER NOT NULL,wire TEXT NOT NULL,
         fragment TEXT NOT NULL,route TEXT NOT NULL,outcome TEXT,answer BLOB,expires REAL NOT NULL,
         UNIQUE(request,number))''')
    db.execute('''CREATE TABLE IF NOT EXISTS dispatch_access(
         request TEXT,number INTEGER,operation TEXT,result BLOB,PRIMARY KEY(request,number))''')
    db.execute('''CREATE TABLE IF NOT EXISTS dispatch_decisions(
         request TEXT PRIMARY KEY,job TEXT,epoch INTEGER,attempts TEXT,actor TEXT,reason TEXT,created REAL)''')


def expire(store,now=None):
    now=now or time.time()
    db=store.db
    db.execute('UPDATE dispatch_codex SET payload=NULL WHERE expires<? AND payload IS NOT NULL',(now,))
    # Never turn an expired result into permission to repeat a paid call.
    rows=db.execute('''SELECT DISTINCT a.request FROM dispatch_answers a
        JOIN request_dispatches d ON d.id=a.attempt JOIN requests r ON r.id=a.request
        WHERE a.expires<? AND r.receipt IS NULL AND d.state IN ('stored','checkpoint','invalid','partial')''',(now,)).fetchall()
    for row in rows:
        db.execute("UPDATE request_dispatches SET state='expired',updated=? WHERE request=? AND state IN ('stored','checkpoint','invalid','partial')",(now,row[0]))
        clear_payload(store,row[0])


def clear_payload(store,request):
    store.db.execute('''UPDATE dispatch_codex SET payload=NULL,expires=NULL WHERE attempt IN
        (SELECT id FROM request_dispatches WHERE request=?)''',(request,))
    store.db.execute('UPDATE dispatch_answers SET answer=NULL WHERE request=? AND answer IS NOT NULL',(request,))
    store.db.execute('DELETE FROM dispatch_access WHERE request=?',(request,))


def saved(store,request):
    store.db.execute(f"UPDATE request_dispatches SET state='receipted',updated=? WHERE request=? AND state IN {OPEN}",(time.time(),request))
    clear_payload(store,request)


def retire_superseded(store, request):
    """A returned suggestion for an obsolete selection cannot be replayed.
    Never close a delivery of unknown outcome or issue a successful receipt.
    """
    row = store.db.execute("""SELECT r.snapshot,u.selected,u.version
        FROM requests r JOIN units u ON u.id=r.unit WHERE r.id=? AND r.receipt IS NULL
        AND json_extract(r.snapshot,'$.task')='rewrite_selection'""",(request,)).fetchone()
    if not row:
        return
    span = json.loads(row[0]).get('selection',{})
    if (row[1],row[2]) == (span.get('base_revision_id'),span.get('unit_version')):
        return
    # Only a stored transport reply is definitive. Started calls stay fenced.
    changed = store.db.execute("""UPDATE request_dispatches SET state='superseded',updated=?
        WHERE request=? AND state='stored'""",(time.time(),request)).rowcount
    if changed:
        store.db.execute("""UPDATE dispatch_answers SET answer=NULL WHERE request=? AND attempt IN
            (SELECT id FROM request_dispatches WHERE request=? AND state='superseded')""",(request,request))
        store.event('dispatch.superseded',dict(request=request,version=row[2]))


def startup(store):
    with store.atomic_write():
        setup(store)
        columns={row[1] for row in store.db.execute('PRAGMA table_info(dispatch_context)')}
        for name in ('local_inputs','remaining_wire'):
            if name not in columns:
                store.db.execute(f'ALTER TABLE dispatch_context ADD COLUMN {name} TEXT')
        # A pre-journal crash may have marked a successful HTTP read as
        # returned too soon. Protect only interrupted, unreceipted legacy jobs.
        store.db.execute("""UPDATE request_dispatches SET state='started'
             WHERE state='returned' AND request IN (SELECT r.id FROM requests r JOIN jobs j ON j.id=r.job
             WHERE r.receipt IS NULL AND j.state='interrupted'
             AND NOT EXISTS(SELECT 1 FROM dispatch_context c WHERE c.request=r.id))""")
        # A process can exit after the last receipt committed, just before
        # worker() updates the job badge. Count only this job's own generation.
        rows=store.db.execute(f"""SELECT j.id FROM jobs j WHERE j.state IN ('interrupted','failed')
              AND j.done=j.total AND j.total>0
              AND j.total=(SELECT count(*) FROM requests r
                     WHERE r.job=j.id AND r.epoch=j.epoch AND r.receipt IS NOT NULL)
              AND NOT EXISTS(SELECT 1 FROM requests r JOIN request_dispatches d ON d.request=r.id
                     WHERE r.job=j.id AND r.receipt IS NULL AND d.state IN {OPEN})""").fetchall()
        for row in rows:
            if not cancelled_parent(store,row[0]):
                store.db.execute("""UPDATE jobs SET state='completed',error='已核對全部保存回執，未重新派送'
                                 WHERE id=?""",(row[0],))
        expire(store)


def targets(snapshot,anchor):
    ids={u['unit_id'] for c in snapshot.get('draft_chapters',[]) for u in c['units']}
    ids.update(snapshot.get('analysis_window',{}).get('recoverable_source_ids',[]))
    ids.update(snapshot.get('source_hashes',{}))
    if snapshot.get('_resolution',{}).get('graph_version'):
        ids.update(snapshot['window_scope']['required_source_ids'])
    if snapshot.get('task')=='understand_chapters':
        ids.update(u['unit_id'] for c in snapshot.get('chapters',[]) if isinstance(c,dict)
                   for u in c.get('units',[]) if isinstance(u,dict) and 'unit_id' in u)
    return ids or {snapshot.get('unit_id') or anchor}


def _basis(store,request,snap):
    # The authorization is local only. It is not part of the model prompt.
    row=store.db.execute('''SELECT r.unit,r.epoch,r.job,j.book,j.config FROM requests r
                             JOIN jobs j ON r.job=j.id WHERE r.id=?''',(request,)).fetchone()
    if not row:
        raise Conflict('派送來源不存在')
    versions=[]
    for key in sorted(targets(snap,row['unit'])):
        current=store.db.execute("""SELECT u.book,u.version,u.selected,u.locked,
                   json_extract(u.data,'$.source_sha256'),d.version FROM units u
                   LEFT JOIN workspace_drafts d ON d.unit=u.id WHERE u.id=?""",(key,)).fetchone()
        if not current or current[0]!=row['book']:
            raise Conflict('派送原文位置已變更')
        versions.append((key,*current))
    return digest([CONTRACT,request,tuple(row),snap,versions])


def pin(store,rid,snap,scope,key_required=False):
    setup(store)
    store.db.execute('INSERT INTO dispatch_context(request,contract,basis,scope,created,key_required) VALUES(?,?,?,?,?,?)',
                     (rid,CONTRACT,_basis(store,rid,json.loads(dumps(snap))),scope,time.time(),int(key_required)))


def check(store,request,snap,*,legacy=False):
    if snap.get('resolution_phase')=='graph':
        import resolution_graph
        if resolution_graph.active(snap):
            row=store.db.execute('SELECT j.config FROM requests r JOIN jobs j ON j.id=r.job WHERE r.id=?',(request,)).fetchone()
            if not row:raise Conflict('關係派送缺少原始目的地')
            resolution_graph.verify(store,snap,json.loads(row[0]))
    if 'draft_chapters' not in snap and (snap.get('previous_chapter_summary') or snap.get('human_checked_context')):
        import volume_handoff
        volume_handoff.check_draft(store,request,snap)
    if snap.get('_volume_grant'):
        import hierarchy_context
        hierarchy_context.verify(store,snap)
    if snap.get('_reference_pins') or snap.get('prior_examples') or snap.get('approved_series_forms'):
        import reference_examples
        reference_examples.guard_receipt(store,request,snap)
    if snap.get('_series_references'):
        import reference_delivery
        reference_delivery.guard_candidate(store,request,snap['unit_id'],snap['_series_references'])
    row=store.db.execute('SELECT * FROM dispatch_context WHERE request=?',(request,)).fetchone()
    if not row and legacy:
        return
    if not row or row['contract']!=CONTRACT or row['basis']!=_basis(store,request,snap):
        raise Conflict('來源、選稿、草稿、模型或派送契約已改變，保留現稿，不套用舊回覆')
    return row['scope']


def live(store,rid):
    row=store.db.execute('''SELECT r.job,r.receipt,r.epoch,j.epoch,j.state FROM requests r
                    JOIN jobs j ON r.job=j.id WHERE r.id=?''',(rid,)).fetchone()
    if not row or row[1] or row[2]!=row[3] or row[4] not in ('running','paused'):
        raise Conflict('工作已結束、已取消或已有回執，拒絕晚到的回覆')
    if cancelled_parent(store,row[0]):
        raise Conflict('所屬流程已取消，拒絕寫回')
    return row[0]


def cancelled_parent(store,job):
    return bool(store.db.execute("""SELECT 1 FROM jobs j LEFT JOIN book_pipelines p
        ON p.id=json_extract(j.config,'$._pipeline_id') LEFT JOIN jobs m
        ON m.id=json_extract(j.config,'$._manual_parent')
        WHERE j.id=? AND (p.state='cancelled' OR m.state='cancelled')""",(job,)).fetchone())

def bind_remote(store,request,attempt,provider,thread_id,turn_id=None,*,identity=None):
    setup(store)
    if provider not in ('codex','antigravity') or not isinstance(thread_id,str) or not 1<=len(thread_id)<=200:raise ValueError('遠端工作識別無效')
    if turn_id is not None and (not isinstance(turn_id,str) or not 1<=len(turn_id)<=200):raise ValueError('遠端回合識別無效')
    if not store.db.execute('SELECT 1 FROM request_dispatches WHERE id=? AND request=?',(attempt,request)).fetchone():raise ValueError('派送識別不屬於此請求')
    old=store.db.execute('SELECT provider,thread_id,turn_id FROM dispatch_remote WHERE attempt=?',(attempt,)).fetchone()
    if old and (old[0]!=provider or old[1]!=thread_id or old[2] and old[2]!=turn_id):raise ValueError('不可改綁遠端工作')
    if identity is not None and (provider!='codex' or not isinstance(identity,tuple) or len(identity)!=2
            or not all(isinstance(x,str) and x for x in identity) or not identity[0].startswith('workshop-v1-')):
        raise Conflict('缺少工房 Codex 派送識別')
    if old and provider=='codex':
        prior=store.db.execute('SELECT origin,principal FROM dispatch_codex WHERE attempt=?',(attempt,)).fetchone()
        if (tuple(prior) if prior else None)!=identity:raise Conflict('不可改綁 Codex 環境')
    store.db.execute('INSERT INTO dispatch_remote VALUES(?,?,?,?,NULL,NULL) ON CONFLICT(attempt) DO UPDATE SET turn_id=excluded.turn_id',(attempt,provider,thread_id,turn_id))
    if identity is not None and not old:
        store.db.execute('INSERT INTO dispatch_codex(attempt,origin,principal) VALUES(?,?,?)',(attempt,*identity))


def journal_codex(store,request,attempt,text):
    """Commit the scoped MCP body before parsing. It is never a receipt or retry permit."""
    import http_dispatch
    with store.atomic_write():
        row=store.db.execute("""SELECT r.receipt,d.state FROM request_dispatches d
              JOIN requests r ON r.id=d.request JOIN dispatch_remote m ON m.attempt=d.id
              JOIN dispatch_codex c ON c.attempt=d.id
              WHERE d.id=? AND d.request=? AND m.provider='codex'""",(attempt,request)).fetchone()
        if not row:raise Conflict('MCP 提交與原派送不符')
        if row['receipt']:return
        live(store,request)
        if row['state']!='started':raise Conflict('原派送已結束')
        if not isinstance(text,str) or len(text.encode('utf-8'))>http_dispatch.LIMIT or http_dispatch.SECRET.search(text):
            raise ValueError('無法暫存此提交，請檢查大小、機密資訊與格式')
        store.db.execute('UPDATE dispatch_codex SET payload=?,expires=? WHERE attempt=?',
                         (text,time.time()+RETENTION,attempt))


def settle_received(store,job,request):
    """A lost completion event cannot invalidate a committed tool receipt."""
    with store.atomic_write():
        if cancelled_parent(store,job):return False
        changed=store.db.execute("""UPDATE jobs SET
            state=CASE WHEN done=total THEN 'completed' ELSE 'interrupted' END,
            error=CASE WHEN done=total THEN '已核對保存回執，未重新派送'
                       ELSE '已保存目前結果，其餘段落可從保存進度接續' END
            WHERE id=? AND state IN ('running','paused') AND done>0 AND EXISTS(
                SELECT 1 FROM requests r JOIN request_dispatches d ON d.request=r.id
                JOIN dispatch_remote m ON m.attempt=d.id
                WHERE r.job=jobs.id AND r.epoch=jobs.epoch AND r.id=? AND m.provider='codex'
                AND d.state='receipted' AND json_extract(r.receipt,'$.saved')=1)""",(job,request))
        return changed.rowcount==1

def remote_attempts(store,job):
    setup(store)
    return store.rows('''SELECT d.id AS attempt,d.request,m.provider,m.thread_id,m.turn_id,
        coalesce(c.origin,'desktop-v0') AS origin,c.principal,json_extract(r.snapshot,'$.task') AS task
        FROM request_dispatches d
        JOIN requests r ON r.id=d.request LEFT JOIN dispatch_remote m ON m.attempt=d.id
        LEFT JOIN dispatch_codex c ON c.attempt=d.id
        WHERE r.job=? AND d.state='started' AND r.receipt IS NULL''',(job,))


def event(store,request,phase,attempt=None):
    setup(store)
    if phase=='started':
        # Two workers may both prepare a snapshot before either starts. The
        # last overlap check and the attempt insert share the writer lock.
        row=store.db.execute("""SELECT j.book,r.snapshot,r.unit FROM requests r JOIN jobs j
                                ON j.id=r.job WHERE r.id=?""",(request,)).fetchone()
        if row:
            snap=json.loads(row[1])
            import chapter_routes
            chapter_routes.guard_packet(store,row[0],snap,row[2])
            check(store,request,snap,legacy=True)
            require_scope_ready(store,row[0],snap,row[2],exclude=request)
        attempt=uid();now=time.time()
        store.db.execute('INSERT INTO request_dispatches VALUES(?,?,?,?,?)',(attempt,request,'started',now,now))
        return attempt
    if phase!='returned' or not attempt:raise ValueError('派送事件無效')
    store.db.execute("UPDATE request_dispatches SET state='returned',updated=? WHERE id=? AND request=? AND state='started'",(time.time(),attempt,request))


def unknown(store,job):
    setup(store)
    return store.rows(f"""SELECT DISTINCT r.id,r.snapshot,r.unit FROM request_dispatches d JOIN requests r
        ON r.id=d.request WHERE r.job=? AND d.state IN {OPEN} AND r.receipt IS NULL""",(job,))


def require_job_ready(store,job):
    if unknown(store,job):
        raise DeliveryUnknown('有派送結果未知或已保存回覆待驗證，已停止自動重送。請先查看派送紀錄。')


def require_scope_ready(store,book,snapshot,anchor,*,exclude=None):
    setup(store)
    current=targets(snapshot,anchor)
    rows=store.rows(f"""SELECT DISTINCT r.id,r.snapshot,r.unit FROM request_dispatches d
        JOIN requests r ON r.id=d.request JOIN jobs j ON j.id=r.job
        WHERE j.book=? AND d.state IN {OPEN} AND r.receipt IS NULL""",(book,))
    for row in rows:
        if row['id']!=exclude and current & targets(json.loads(row['snapshot']),row['unit']):
            raise DeliveryUnknown('此範圍有派送結果未知或已保存回覆待驗證。請先查看派送紀錄，建立新流程也不會自動重送。')


def job_state(store,job):
    rows=unknown(store,job)
    if not rows:
        return {'dispatch_state':'no_unresolved_dispatch','unresolved_requests':[]}
    raw=store.db.execute("""SELECT 1 FROM request_dispatches d JOIN requests r ON r.id=d.request
                 WHERE r.job=? AND d.state='started' AND r.receipt IS NULL LIMIT 1""",(job,)).fetchone()
    return {'dispatch_state':'delivery_unknown' if raw else 'validation_pending',
            'unresolved_requests':[r['id'] for r in rows]}


def _open_attempts(store,rid):
    return store.rows(f"""SELECT d.id,d.state,d.created,a.number,a.outcome,a.expires,m.status AS remote_status
        FROM request_dispatches d LEFT JOIN dispatch_answers a ON d.id=a.attempt
        LEFT JOIN dispatch_remote m ON m.attempt=d.id WHERE d.request=? AND d.state IN {OPEN}
        ORDER BY d.rowid""",(rid,))


def list_pending(store,book):
    """Display opaque IDs only as action tokens. No source, credentials or model output."""
    rows=store.rows(f"""SELECT DISTINCT r.id AS request,j.id AS job,j.epoch,j.state AS job_state,
        j.created,u.chapter,u.ordinal,json_extract(j.config,'$.backend') AS backend,
        json_extract(j.config,'$.model') AS model,
        coalesce(json_extract(j.config,'$._pipeline_stage'),json_extract(j.config,'$.task'),'translate') AS stage,
        c.reason,c.key_required,json_extract(j.config,'$.base_url') AS base_url,json_extract(j.config,'$._pipeline_id') AS pipeline,
        p.state AS pipeline_state
        FROM request_dispatches d JOIN requests r ON r.id=d.request JOIN jobs j ON j.id=r.job
        LEFT JOIN dispatch_context c ON c.request=r.id LEFT JOIN units u ON u.id=r.unit
        LEFT JOIN book_pipelines p ON p.id=json_extract(j.config,'$._pipeline_id')
        WHERE j.book=? AND d.state IN {OPEN} AND r.receipt IS NULL AND j.state NOT IN ('running','queued','paused')
        ORDER BY j.created DESC""",(book,))
    for row in rows:
        attempts=_open_attempts(store,row['request'])
        row['attempts']=attempts
        states={a['state'] for a in attempts}
        row['state']=next((s for s in ('started','expired','invalid','partial','stored','checkpoint') if s in states),'closed')
        if row['reason']=='partial' and row['state'] in ('stored','checkpoint'):
            row['state']='partial'
        row['cancelled']=row['job_state']=='cancelled' or row['pipeline_state']=='cancelled' or cancelled_parent(store,row['job'])
    return rows


def abandon(store,book,rid,body):
    if body.get('accept_duplicate_cost') is not True or body.get('decision')!='abandon':
        raise ValueError('請明確確認，放棄後另行派送可能產生重複費用')
    reason=body.get('reason')
    if not isinstance(reason,str) or not reason.strip() or len(reason)>200:
        raise ValueError('請選擇放棄原因')
    with store.atomic_write():
        row=next((r for r in list_pending(store,book) if r['request']==rid),None)
        if not row or row['job']!=body.get('job') or type(body.get('epoch')) is not int or row['epoch']!=body['epoch']:
            raise Conflict('工作已改變，請重新核對派送紀錄')
        attempts=[a['id'] for a in row['attempts']]
        if not attempts or body.get('attempts')!=attempts or body.get('state')!=row['state']:
            raise Conflict('派送狀態已改變，請重新核對')
        now=time.time()
        store.db.execute('INSERT INTO dispatch_decisions VALUES(?,?,?,?,?,?,?)',
            (rid,row['job'],row['epoch'],dumps(attempts),'desktop_user',reason.strip(),now))
        store.db.execute(f"UPDATE request_dispatches SET state='abandoned',updated=? WHERE request=? AND state IN {OPEN}",(now,rid))
        clear_payload(store,rid)
        # A job runs requests serially. Retire its write authority before releasing the scope.
        store.db.execute("""UPDATE jobs SET epoch=epoch+1,
            state=CASE WHEN state='cancelled' THEN state ELSE 'interrupted' END,
            error='已手動放棄未完成派送，尚未重新派送' WHERE id=?""",(row['job'],))
        store.event('dispatch.abandoned',dict(job=row['job'],request=rid,epoch=row['epoch'],
                    attempts=attempts,actor='desktop_user',reason=reason.strip()))
        return dict(state='abandoned',sent=False)


def truncated(store,rid):
    # A verified output limit can use the existing safe window split. A
    # timeout, malformed JSON or missing response can never take this path.
    if store.db.execute("SELECT 1 FROM request_dispatches WHERE request=? AND state='started'",(rid,)).fetchone():
        return
    store.db.execute("UPDATE request_dispatches SET state='truncated',updated=? WHERE request=? AND state IN ('stored','checkpoint','partial')",(time.time(),rid))
    clear_payload(store,rid)
