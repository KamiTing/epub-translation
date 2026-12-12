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
    def save():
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
        record.update(sent=level(effort),session=level(session))
        save()


def reported(effort):
    pair = _current.get()
    if pair and level(effort):
        pair[0]['reported'] = effort


def start_http(payload):
    if not _current.get() or not isinstance(payload,dict):
        return None
    thinking = payload.get('enable_thinking',payload.get('think'))
    sent(('on' if thinking else 'off') if isinstance(thinking,bool) else payload.get('reasoning_effort'))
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
    return json.loads(row[0]) if row else None
