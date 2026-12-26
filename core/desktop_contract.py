"""Versioned native client boundary. No UI imports, transport secrets or model calls on reads."""
import hashlib
import itertools
import json
import re
import time

import chapter_routes
import migrations
import model_routes
import progress_cache
from store import Conflict, dumps, uid


API = 1
STREAM = uid()  # new process = require a new snapshot before accepting any deltas
_sequence = itertools.count(1)


def setup(db):
    # Additive companion to the v9 library. No migration or mutation of work records.
    db.execute("""CREATE TABLE IF NOT EXISTS desktop_commands_v1(
        book TEXT REFERENCES books(id) ON DELETE CASCADE, command_id TEXT,
        intent TEXT NOT NULL, result TEXT NOT NULL, created REAL NOT NULL,
        PRIMARY KEY(book,command_id))""")
    # Reverse rowid order per book serves recent undo receipts. Keep JSON
    # functions in the query, not the schema: older SQLite rejects expression
    # indexes on json_extract when the installed launcher sets trusted_schema=OFF.
    db.execute("""CREATE INDEX IF NOT EXISTS desktop_book_receipts_v1
        ON desktop_commands_v1(book)""")
    import paragraph_joins
    paragraph_joins.setup(db)


def describe(build, *, host='standalone', desktop_version=None):
    return dict(api_version=API, core_version=build['core_version'], build_id=build['build_id'],
                core_build_id=build['core_build_id'], desktop_host=host, desktop_version=desktop_version,
                library_version=migrations.SCHEMA, stream_id=STREAM, selection_unit='utf16',
                operations=['snapshot','events','workflow','correction','draft','suggestion','confirm','receipt','timing'])


class Rejected(Conflict):
    def __init__(self, code, message, recovery='refresh'):
        super().__init__(message)
        self.code, self.recovery = code, recovery


def digest(payload):
    value = json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False,
                       allow_nan=False)
    return hashlib.sha256(value.encode()).hexdigest()


def fields(data, required=(), optional=()):
    if (not isinstance(data, dict) or not set(required) <= data.keys()
            or data.keys() - set(required) - set(optional)):
        raise ValueError('操作欄位缺漏或包含未支援的欄位')


def key(value):
    if not isinstance(value, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{8,100}', value):
        raise ValueError('請使用固定且唯一的操作識別碼')
    return value


def query_args(query):
    fields(query, ('chapter',), ('selection', 'run_id', 'include_text'))
    if 'include_text' in query and type(query['include_text']) is not bool:
        raise ValueError('章節文字選項無效')
    if type(query['chapter']) is not int or query['chapter'] < 0:
        raise ValueError('章節位置無效')
    if 'selection' in query and not isinstance(query['selection'], dict):
        raise ValueError('章段範圍無效')
    if 'run_id' in query and (not isinstance(query['run_id'], str) or not query['run_id']):
        raise ValueError('缺少工作識別碼')
    return query


def _frame(store, bid, operation, body):
    import desktop_snapshot
    fields(body, ('query',), ('cursor',) if operation == 'events' else ())
    query = query_args(body['query'])
    scope_id = digest([bid, query])
    cursor = body.get('cursor')
    if cursor is not None:
        fields(cursor, ('stream_id', 'scope_id', 'sequence', 'revision'))
        if type(cursor['sequence']) is not int or cursor['sequence'] < 0:
            raise ValueError('事件次序無效')
    # Existing workers and the old desktop still write through several routes.
    # Read authoritative state in a single SQLite snapshot, never replay commands
    # or infer adoption from the last event alone.
    with progress_cache.snapshot(store):
        data = desktop_snapshot.snapshot(store, bid, query)
        sequence = next(_sequence)
    revision = digest(data)
    current = dict(stream_id=STREAM, scope_id=scope_id, sequence=sequence, revision=revision)
    kind = 'snapshot'
    if operation == 'events':
        if (not cursor or cursor['stream_id'] != STREAM or cursor['scope_id'] != scope_id
                or cursor['sequence'] >= sequence):
            kind = 'resync'
        else:
            kind = 'changed' if cursor['revision'] != revision else 'unchanged'
    return dict(kind=kind, cursor=current, run_id=query.get('run_id'),
                snapshot=None if kind == 'unchanged' else data)


def _receipt(store, bid, command_id, intent=None):
    row = store.db.execute('SELECT intent,result FROM desktop_commands_v1 WHERE book=? AND command_id=?',
                           (bid, key(command_id))).fetchone()
    if row is None:
        return None
    if intent is not None and row['intent'] != intent:
        raise Rejected('command_conflict', '同一項操作已有不同的內容，請重新預覽', 'preview')
    return json.loads(row['result'])


def _record(store, bid, command_id, intent, result, *, finish=False):
    value = dict(result, command_id=command_id, resend=False)
    if finish:
        store.db.execute('UPDATE desktop_commands_v1 SET result=? WHERE book=? AND command_id=? AND intent=?',
                         (dumps(value), bid, command_id, intent))
    else:
        store.db.execute('INSERT INTO desktop_commands_v1 VALUES(?,?,?,?,?)',
                         (bid, command_id, intent, dumps(value), time.time()))
    return value


def _workflow(store, bid, spec):
    import desktop_workflow
    value = desktop_workflow.decide(store, bid, spec)
    # Hash the server decision (including the frozen effective settings), never
    # transient credentials or an unrelated set of next-run model defaults.
    return dict(value, preview_revision=digest([bid, value]))


def _launch(store, bid, action, command, spec, launchers, keys):
    if action == 'suggest':
        import desktop_suggestion
        return desktop_suggestion.launch(store,bid,spec,command['preview_revision'],keys,launchers['translate'])
    decision = _workflow(store, bid, spec)
    target = decision['actions'][action]
    if not target['enabled']:
        raise Rejected('action_blocked', target['reason'], 'inspect')
    if decision['preview_revision'] != command['preview_revision']:
        raise Rejected('stale_preview', '工作或選取已變更，請重新確認', 'preview')
    mode, run = decision['mode'], decision['run']
    args = target['body']
    key_id = command['command_id']
    job = mode == 'translate'
    configs = {'translation':args['config']} if job else args.get('profiles', {})
    for role, secret in keys.items():
        if (role not in ('translation','understanding','audit') or role not in configs
                or role == 'audit' and not decision['workflow']['audit']
                or chapter_routes.local_only(decision['preview'])):
            raise ValueError('只有本次使用的 API 角色可帶入暫用金鑰')
        if action == 'resume' and 'profiles' in spec:
            import book_pipeline
            supplied = spec['profiles'].get(role) if isinstance(spec['profiles'], dict) else None
            if not isinstance(supplied, dict) or book_pipeline.safe_config(supplied) != configs[role]:
                raise ValueError('暫用金鑰的模型設定與原工作不同，請確認後再續跑')
        model_routes.attach_api_key(configs[role], secret)
    if action == 'start':
        if job:
            result = launchers['translate'](args)
        else:
            result = launchers['pipeline'](bid, dict(args, request_key=key_id))
            run = result['id']
    else:
        result = launchers[action](bid,run,args)
    return dict(state='accepted', action=action, run_id=run,
                job_id=result['id'] if job else None, preview_revision=command['preview_revision'])


def _finalize(store, bid, spec, revision):
    """A whole-unit decision needs its own current, complete selection."""
    import desktop_snapshot
    import review_state
    fields(spec, ('query', 'unit_id', 'selected', 'version', 'verification_basis'))
    query = query_args(spec['query'])
    page = desktop_snapshot.snapshot(store, bid, query)
    card = next((u for u in page['units'] if u['id'] == spec['unit_id']), None)
    if (not card or digest(page) != revision or any(
            type(spec[k]) is not type(card[k]) or spec[k] != card[k]
            for k in ('selected','version','verification_basis'))):
        raise Rejected('stale_preview', '選稿或檢查依據已改變，請重新確認')
    if not card['actions']['confirm']['enabled']:
        raise Rejected('action_blocked', '請核對整個區塊的範圍、稿件與待處理工作', 'inspect')
    review_state.verify_unit(store, card['id'], dict(basis=card['verification_basis']))
    return dict(action='finalize', state='saved', scope_id=digest([bid,query]),
                run_id=query.get('run_id'), preview_revision=revision, unit_id=card['id'],
                selected=card['selected'], version=card['version'], whole_unit_finalized=True,
                shared=False)


def _confirm(store, bid, body, launchers):
    fields(body, ('command_id','action','spec','preview_revision'), ('api_keys',))
    command_id = key(body['command_id'])
    action, spec, revision = body['action'], body['spec'], body['preview_revision']
    keys = body.get('api_keys', {})
    if (action not in ('start','resume','change_policy','edit','undo','finalize','suggest','adopt','dismiss',
                       'adopt_draft','discard_draft')
            or not isinstance(spec,dict) or not isinstance(keys,dict)
            or not isinstance(revision,str) or not revision):
        raise ValueError('請先取得有效預覽並指定操作')
    intent = digest([action,revision,spec])  # secrets are accepted only in api_keys
    with store.lock:
        with store.atomic_write():
            known = _receipt(store, bid, command_id, intent)
            if known:
                return dict(known, replayed=True)
            if action in ('adopt_draft','discard_draft'):
                import desktop_drafts
                if keys:
                    raise ValueError('處理草稿不使用模型')
                result = desktop_drafts.apply(store,bid,action,spec,revision)
                return _record(store,bid,command_id,intent,result)
            if action in ('adopt','dismiss'):
                import desktop_suggestion
                if keys:
                    raise ValueError('採用或駁回不使用模型')
                result = desktop_suggestion.resolve(store,bid,action,spec,revision)
                return _record(store,bid,command_id,intent,result)
            if action == 'finalize':
                if keys:
                    raise ValueError('人工定案不使用模型')
                return _record(store,bid,command_id,intent,_finalize(store,bid,spec,revision))
            if action in ('edit','undo'):
                if keys or (action == 'undo') != ('undo_of' in spec):
                    raise ValueError('訂正操作不符')
                import desktop_correction
                edited = desktop_correction.apply(store,bid,spec,revision)
                result = dict(edited,preview_revision=revision)
                store.event('desktop.'+action,dict(book=bid,unit=result['anchor']['unit_id'],
                                                   version=result['version'],command_id=command_id))
                return _record(store,bid,command_id,intent,result)
            # Launchers commit before starting workers. Reserve the command
            # durably first: losing a reply is never permission to dispatch twice.
            if store.db.execute("""SELECT 1 FROM desktop_commands_v1
                    WHERE book=? AND intent=? AND json_extract(result,'$.state')='unknown'""",
                    (bid,intent)).fetchone():
                raise Rejected('unknown_result', '此工作尚未取得確定回執，請查詢原工作', 'inspect')
            _record(store,bid,command_id,intent,dict(action=action,state='unknown',
                    preview_revision=revision,next_action='inspect',resend=False))
        try:
            result = _launch(store,bid,action,body,spec,launchers,keys)
        except (Conflict, ValueError) as exc:
            # A blocked check never unlocks the same command for a retry.
            with store.atomic_write():
                _record(store,bid,command_id,intent,dict(action=action,state='blocked',
                    preview_revision=revision,next_action=getattr(exc,'recovery','inspect'),
                    resend=False),finish=True)
            raise
        with store.atomic_write():
            return _record(store,bid,command_id,intent,result,finish=True)


def _timing(store, bid, body):
    fields(body, ('command_id','opt_in','query','paragraph_id','kind','active_ms','interruptions'))
    if body['opt_in'] is not True:
        raise Rejected('timing_disabled','未啟用本次閱讀計時','continue_reading')
    if (body['kind'] not in ('read','compare','edit','verify')
            or type(body['active_ms']) is not int or not 0 <= body['active_ms'] <= 86400000
            or type(body['interruptions']) is not int or not 0 <= body['interruptions'] <= 10000):
        raise ValueError('閱讀計時資料無效')
    query = query_args(body['query'])
    command_id = key(body['command_id'])
    intent = digest(['timing',body])
    with store.atomic_write():
        old = _receipt(store,bid,command_id,intent)
        if old:
            return dict(old,replayed=True)
        import desktop_snapshot
        page = desktop_snapshot.snapshot(store,bid,query)
        if body['paragraph_id'] not in page['scope']['paragraph_ids']:
            raise Rejected('outside_scope', '計時位置不在目前範圍')
        result = {k:body[k] for k in ('kind','active_ms','interruptions','paragraph_id')}
        return _record(store,bid,command_id,intent,dict(result,state='saved',action='timing',
                       scope_id=digest([bid,query]),run_id=query.get('run_id')))


def handle(store, bid, operation, body, *, launchers=None):
    """Transport-independent entry point. Runtime errors are handled by the host."""
    if type(body.get('api_version')) is not int or body['api_version'] != API:
        raise Rejected('incompatible_api', '桌面與核心的通訊版本不符', 'check_version')
    params = {k:v for k,v in body.items() if k != 'api_version'}
    with store.lock:
        if not store.db.execute('SELECT 1 FROM books WHERE id=?',(bid,)).fetchone():
            raise Rejected('unknown_book', '找不到這本書', 'open_library')
        if operation in ('snapshot','events'):
            result = _frame(store,bid,operation,params)
        elif operation in ('workflow','correction','draft'):
            fields(params, ('spec',))
            spec = params['spec']
            if not isinstance(spec,dict):
                raise ValueError('工作內容格式不符')
            with progress_cache.snapshot(store):
                if operation == 'workflow':
                    result = _workflow(store,bid,spec)
                elif operation == 'draft':
                    import desktop_drafts
                    result, _ = desktop_drafts.plan(store,bid,spec)
                else:
                    import desktop_correction
                    result, _ = desktop_correction.plan(store,bid,spec)
        elif operation == 'suggestion':
            import desktop_suggestion
            fields(params, (), ('spec',))
            with progress_cache.snapshot(store):
                result = (desktop_suggestion.preview(store,bid,params['spec']) if 'spec' in params
                          else desktop_suggestion.latest(store,bid))
        elif operation == 'confirm':
            result = _confirm(store,bid,params,launchers)
        elif operation == 'receipt':
            fields(params, ('command_id',))
            result = _receipt(store,bid,params['command_id']) or dict(
                state='not_found',command_id=params['command_id'],resend=False,next_action='inspect')
        elif operation == 'timing':
            result = _timing(store,bid,params)
        else:
            raise ValueError('此版本不支援這項操作')
    return dict(api_version=API, book_id=bid, operation=operation, data=result)


def error(operation, exc):
    if isinstance(exc, (ConnectionError, TimeoutError)):
        return dict(api_version=API, operation=operation, error_code='unknown_result',
                    error='連線中斷，請先核對工作回執', next_action='inspect', resend=False)
    if isinstance(exc, Rejected):
        code, recovery = exc.code, exc.recovery
    elif isinstance(exc, Conflict):
        code, recovery = 'state_conflict', 'refresh'
    elif isinstance(exc, ValueError):
        code, recovery = getattr(exc, 'code','invalid_input'), 'correct_input'
    else:
        code, recovery = 'invalid_input', 'correct_input'
    reason = str(exc) if isinstance(exc, ValueError) else '操作資料格式不符'
    return dict(api_version=API, operation=operation, error_code=code, error=reason,
                next_action=recovery, resend=False)
