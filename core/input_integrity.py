"""Input delivery failures are not negative semantic judgments."""
import hashlib,json,time

class InputBlocked(ValueError):
    def __init__(self,message,state='incomplete',code='INPUT_INCOMPLETE'):
        if state not in ('incomplete','known_truncated','version_conflict'):raise ValueError('無效輸入狀態')
        super().__init__(message)
        self.input_state=state;self.code=code

def error_payload(error):
    result={'error':str(error)}
    if isinstance(error,InputBlocked):result.update(error_code=error.code,input_state=error.input_state,check_state='blocked_input')
    return result

def setup(store):
    store.db.execute('CREATE TABLE IF NOT EXISTS input_blocks(request TEXT,operation TEXT,state TEXT,code TEXT,message TEXT,updated REAL,PRIMARY KEY(request,operation))')

def operation(name,args):
    return hashlib.sha256(json.dumps([name,args],ensure_ascii=False,sort_keys=True).encode('utf8')).hexdigest()

def record(store,request,key,error):
    setup(store)
    store.db.execute('INSERT OR REPLACE INTO input_blocks VALUES(?,?,?,?,?,?)',(request,key,error.input_state,error.code,str(error)[:600],time.time()))

def resolve(store,request,key):
    setup(store)
    store.db.execute('DELETE FROM input_blocks WHERE request=? AND operation=?',(request,key))

def state(store,request):
    setup(store)
    rows=store.db.execute('SELECT state,code,message FROM input_blocks WHERE request=? ORDER BY updated DESC',(request,)).fetchall()
    if not rows:return {'input_state':'ready','input_observability':'no_known_delivery_failure'}
    return {'input_state':rows[0][0],'check_state':'blocked_input','input_issues':[{'code':r[1],'message':r[2]} for r in rows]}

def job_state(store,job):
    setup(store)
    rows=store.db.execute('SELECT id FROM requests WHERE job=?',(job,)).fetchall()
    blocked=[state(store,r[0]) for r in rows]
    return next((s for s in blocked if s['input_state']!='ready'),{'input_state':'ready','input_observability':'no_known_delivery_failure'})

def require_ready(store,request):
    setup(store)
    row=store.db.execute("SELECT state,message FROM input_blocks WHERE request=? AND operation!='submit' ORDER BY updated DESC LIMIT 1",(request,)).fetchone()
    if row:raise InputBlocked('必要輸入仍有未解決的交付問題：'+row[1],state=row[0])
