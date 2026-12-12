"""Persist transport uncertainty independently of validation and job status."""
import json,time
from store import uid

class DeliveryUnknown(ValueError):pass

def setup(store):
    store.db.execute('CREATE TABLE IF NOT EXISTS request_dispatches(id TEXT PRIMARY KEY,request TEXT,state TEXT,created REAL,updated REAL)')
    store.db.execute('CREATE TABLE IF NOT EXISTS dispatch_remote(attempt TEXT PRIMARY KEY,provider TEXT,thread_id TEXT,turn_id TEXT,status TEXT,checked REAL)')

def bind_remote(store,request,attempt,provider,thread_id,turn_id=None):
    setup(store)
    if provider not in ('codex','antigravity') or not isinstance(thread_id,str) or not 1<=len(thread_id)<=200:raise ValueError('遠端工作識別無效')
    if turn_id is not None and (not isinstance(turn_id,str) or not 1<=len(turn_id)<=200):raise ValueError('遠端回合識別無效')
    if not store.db.execute('SELECT 1 FROM request_dispatches WHERE id=? AND request=?',(attempt,request)).fetchone():raise ValueError('派送識別不屬於此請求')
    old=store.db.execute('SELECT provider,thread_id,turn_id FROM dispatch_remote WHERE attempt=?',(attempt,)).fetchone()
    if old and (old[0]!=provider or old[1]!=thread_id or old[2] and old[2]!=turn_id):raise ValueError('不可改綁遠端工作')
    store.db.execute('INSERT INTO dispatch_remote VALUES(?,?,?,?,NULL,NULL) ON CONFLICT(attempt) DO UPDATE SET turn_id=excluded.turn_id',(attempt,provider,thread_id,turn_id))

def remote_attempts(store,job):
    setup(store)
    return store.rows('''SELECT d.id AS attempt,d.request,m.provider,m.thread_id,m.turn_id FROM request_dispatches d
        JOIN requests r ON r.id=d.request LEFT JOIN dispatch_remote m ON m.attempt=d.id
        WHERE r.job=? AND d.state='started' AND r.receipt IS NULL''',(job,))

def event(store,request,phase,attempt=None):
    setup(store)
    if phase=='started':
        attempt=uid();now=time.time()
        store.db.execute('INSERT INTO request_dispatches VALUES(?,?,?,?,?)',(attempt,request,'started',now,now))
        return attempt
    if phase!='returned' or not attempt:raise ValueError('派送事件無效')
    store.db.execute("UPDATE request_dispatches SET state='returned',updated=? WHERE id=? AND request=?",(time.time(),attempt,request))

def unknown(store,job):
    setup(store)
    return store.rows("SELECT DISTINCT r.id,r.snapshot,r.unit FROM request_dispatches d JOIN requests r ON r.id=d.request WHERE r.job=? AND d.state='started' AND r.receipt IS NULL",(job,))

def require_job_ready(store,job):
    rows=unknown(store,job)
    if rows:raise DeliveryUnknown('派送結果未知：原工作可能已送出但尚無保存回執，已停止自動重送。請先查回原工作結果。')

def targets(snapshot,anchor):
    ids={u['unit_id'] for c in snapshot.get('draft_chapters',[]) for u in c['units']}
    ids.update(snapshot.get('analysis_window',{}).get('recoverable_source_ids',[]))
    return ids or {snapshot.get('unit_id') or anchor}

def require_scope_ready(store,book,snapshot,anchor):
    setup(store);current=targets(snapshot,anchor)
    rows=store.rows("SELECT DISTINCT r.snapshot,r.unit FROM request_dispatches d JOIN requests r ON r.id=d.request JOIN jobs j ON j.id=r.job WHERE j.book=? AND d.state='started' AND r.receipt IS NULL",(book,))
    for row in rows:
        if current&targets(json.loads(row['snapshot']),row['unit']):
            raise DeliveryUnknown('此範圍有派送結果未知的原工作；建立新流程也不會自動重送，請先查回回執。')

def job_state(store,job):
    rows=unknown(store,job)
    return {'dispatch_state':'delivery_unknown' if rows else 'no_unresolved_dispatch','unresolved_requests':[r['id'] for r in rows]}
