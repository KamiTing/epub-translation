"""Non-text operational metrics. Never persist a prompt, a key or a private chain of thought."""
from contextlib import contextmanager
from contextvars import ContextVar
import json
import time
import model_routes

_current = ContextVar('model_report',default=None)


def setup(db):
    db.execute('''CREATE TABLE IF NOT EXISTS model_reports(
        request TEXT PRIMARY KEY, data TEXT NOT NULL, updated REAL NOT NULL)''')


def level(value):
    return value if isinstance(value,str) and model_routes.EFFORT.fullmatch(value) else None


def evaluate(record):
    # Only explicit, comparable values count. Token counts, elapsed time and
    # session defaults cannot stand in for a missing turn-level report.
    sent=level(record.get('sent'))
    reported=level(record.get('reported'))
    if sent and sent!='auto' and reported and sent!=reported:
        record.setdefault('effort_difference',dict(sent=sent,reported=reported))
    if record.get('effort_difference'):
        state='acknowledged' if record.get('acknowledged_at') else 'needs_confirmation'
    elif not reported:
        state='unknown'
    else:
        state='matched' if sent==reported else 'reported'
    record['effort_state']=state
    return record


def initial(config):
    stage = config.get('_pipeline_stage')
    role = config.get('profile_role') or ('audit' if stage=='audit' else 'understanding' if
        stage and stage!='translate' or config.get('task') in ('review_chapters','understand_chapters') else 'translation')
    return dict(**model_routes.describe(role,config), selected=level(config.get('reasoning_effort','auto')),
                sent=None, reported=None, session=None, first_byte_ms=None, first_token_ms=None)


@contextmanager
def observe(config, *, store=None, rid=None, stats=None):
    record = stats if stats is not None else {}
    record.update(initial(config))
    if store is not None and rid:
        with store.lock:
            previous=read(store,rid) or {}
            if previous.get('effort_state')=='needs_confirmation':
                record['effort_difference']=previous['effort_difference']
    def save():
        evaluate(record)
        if store is not None:
            with store.atomic_write():
                store.db.execute('INSERT OR REPLACE INTO model_reports VALUES(?,?,?)',
                    (rid,json.dumps(record,ensure_ascii=False),time.time()))
    start = time.perf_counter()
    token = _current.set((record,save))
    try:
        yield record
    finally:
        _current.reset(token)
        record['total_ms'] = round((time.perf_counter()-start)*1000,1)
        save()


def sent(effort=None,session=None):
    pair = _current.get()
    if pair:
        record, save = pair
        record.update(sent=level(effort),session=level(session),reported=None)
        save()


def reported(effort):
    pair = _current.get()
    if pair and level(effort):
        pair[0]['reported'] = effort
        evaluate(pair[0])


def http_effort(value,path):
    reasoning=value.get('reasoning')
    if path=='responses' and isinstance(reasoning,dict) and 'effort' in reasoning:
        return level(reasoning['effort'])
    return level(value.get('reasoning_effort'))


def start_http(payload,path=None):
    if not _current.get() or not isinstance(payload,dict):
        return None
    thinking = payload.get('enable_thinking',payload.get('think'))
    sent(('on' if thinking else 'off') if isinstance(thinking,bool) else http_effort(payload,path))
    return time.perf_counter()


def first_byte(start):
    if start is None or not _current.get():
        return
    record = _current.get()[0]
    if record.get('first_byte_ms') is None:
        record['first_byte_ms'] = round((time.perf_counter()-start)*1000,1)


def first_output(start):
    if start is None or not _current.get():
        return
    record=_current.get()[0]
    if record.get('first_token_ms') is None:
        record['first_token_ms'] = round((time.perf_counter()-start)*1000,1)


def read(store, request):
    row=store.db.execute('SELECT data FROM model_reports WHERE request=?',(request,)).fetchone()
    return evaluate(json.loads(row[0])) if row else None


def alerts(store,book):
    # Separate from unknown delivery: acknowledgement never requeues a call.
    rows=store.rows("""SELECT m.request,m.data,m.updated,u.chapter,u.ordinal,
             json_extract(j.config,'$.model') AS model,
             coalesce(json_extract(j.config,'$._pipeline_stage'),json_extract(j.config,'$.task'),'translate') AS stage,
             r.receipt IS NOT NULL AS saved
        FROM model_reports m JOIN requests r ON r.id=m.request JOIN jobs j ON j.id=r.job
        LEFT JOIN units u ON u.id=r.unit
        WHERE j.book=? AND json_extract(m.data,'$.acknowledged_at') IS NULL AND
         (json_extract(m.data,'$.effort_difference') IS NOT NULL OR
          json_extract(m.data,'$.sent')!=json_extract(m.data,'$.reported'))
        ORDER BY m.updated DESC""",(book,))
    for row in rows:
        info=evaluate(json.loads(row.pop('data')))
        if info['effort_state']=='needs_confirmation':
            yield dict(row,inference=info)


def acknowledge(store,book,rid,updated):
    from store import Conflict
    with store.atomic_write():
        row=store.db.execute("""SELECT m.data FROM model_reports m
             JOIN requests r ON r.id=m.request JOIN jobs j ON j.id=r.job
             WHERE j.book=? AND m.request=? AND m.updated=?""",(book,rid,updated)).fetchone()
        info=evaluate(json.loads(row[0])) if row else {}
        if info.get('effort_state')!='needs_confirmation':
            raise Conflict('推理紀錄已更新，請重新核對。')
        now=time.time()
        info['acknowledged_at']=now
        store.db.execute('UPDATE model_reports SET data=?,updated=? WHERE request=?',
                         (json.dumps(evaluate(info)),now,rid))
        return {'acknowledged':True}
