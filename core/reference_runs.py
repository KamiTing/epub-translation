"""Local evidence extraction. Every dispatch is pinned to one scene and one receipt."""
import json
import threading
import time

import basalt_draft
import http_dispatch
import local_services
import model_checks
import model_reports
import model_routes
import providers
import reference_scope as witness
import series_memory as memory
import source_visibility
from series_workshop import check_fields, identifier, name
from store import Conflict, dumps, uid
import usage

ACTIVE=('queued','running','sent')
_cancels={}


def recover(store):
    with store.lock,store.db:
        store.db.execute("""UPDATE reference_runs SET state='unknown',message='已送出，結果不明，未重新派送'
            WHERE state='sent'""")
        store.db.execute("""UPDATE reference_runs SET state='cancelled',message='先前排隊已中止，未派送'
            WHERE state IN ('queued','running')""")


def profile(raw):
    default=dict(backend='chat',base_url=basalt_draft.BASE,model=basalt_draft.MODEL,local_only=True,
                 profile_role='reference',protocol='basalt_chat',service_kind='basalt',
                 output_mode='structured',output_contract='schema',prompt_template='reference',
                 reasoning_effort='auto')
    if raw is None:
        return default
    check_fields(raw,(*default,'api_key'))
    model_routes.validate('reference',raw)
    if not local_services.target(raw) or model_routes.local_url(raw).hostname not in model_routes.LOOPBACK:
        raise Conflict('參考提取只允許可驗證的本機 Qwen4 服務')
    effort=raw.get('reasoning_effort','auto')
    if effort!='auto' and not model_checks.verified_reference(raw,effort):
        raise Conflict('請先測試這個服務的思考開關，或使用自動')
    return dict(default,base_url=raw['base_url'].rstrip('/'),reasoning_effort=effort)


def payload(data,config):
    result=dict(model=config['model'],max_tokens=6144,temperature=0,stream=False,
                messages=witness.packet(data),response_format=dict(type='json_schema',
                json_schema=dict(name='evidence',strict=True,schema=witness.SCHEMA)))
    if config['reasoning_effort']!='auto':
        result['enable_thinking']=config['reasoning_effort']=='on'
    if len(dumps(result).encode())>24000:
        raise Conflict('本次提取的提示超過本機預算，請縮小所選範圍')
    return result


def _public(record):
    spec=json.loads(record['spec'])
    return dict(id=record['id'],state=record['state'],created=record['created'],
                message=record['message'],metrics=json.loads(record['metrics']),
                profile=spec['profile'],scope=spec['scope'],selected=spec['selected'])


def _previous(store,series,signature):
    return store.db.execute('''SELECT * FROM reference_runs WHERE series=? AND signature=?
        ORDER BY created DESC LIMIT 1''',(series,signature)).fetchone()


def _prepare(store,series,body):
    spec=dict(scope=body.get('scope'),selected=body.get('selected'),profile=profile(body.get('profile')))
    scope=witness.scope(store,series,spec['scope'])
    data=witness.subset(scope,spec['selected'])
    signature=witness.stamp(spec['scope'],data,spec['profile'])
    previous=_previous(store,series,signature)
    return spec,data,signature,previous,scope


def preview(store,series,body):
    check_fields(body,('scope','selected','profile'))
    with store.lock:
        spec,data,signature,previous,_=_prepare(store,series,body)
        request=payload(data,spec['profile'])
        return dict(signature=signature,chars=data['chars'],direction=data['direction'],warnings=data['warnings'],
                    local_readings=[n for r in data['rows'] for n in witness.local_readings(r,data['languages'])],
                    languages=data['languages'],model=request['model'],messages=request['messages'],
                    previous=_public(previous) if previous else None,profile=spec['profile'],
                    max_tokens=request['max_tokens'],bytes=len(dumps(request).encode()))


@source_visibility.read_scope
def batches(store,series,body):
    """Plan without dispatching. Rebuild progress from pinned per-batch receipts."""
    check_fields(body,('scope','profile','whole'))
    spec=body.get('scope')
    config=profile(body.get('profile'))
    if type(body.get('whole',False)) is not bool:
        raise ValueError('請指定是否規劃整卷')
    with store.lock:
        data=witness.scope(store,series,spec)
        history=_history(store,series)
        if body.get('whole'):
            import reference_volume
            return reference_volume.plan(store,series,spec,data,config,history)
        covered=_coverage(data,spec,config,history)
        result=partition(data,spec,config,covered)
        return dict(total=len(data['rows']),direction=data['direction'],meta=data['meta'],groups=result)


def _scope_key(spec):
    if 'alignment' in spec:
        return ('paired',spec['alignment']['id'])
    return tuple(spec[k] for k in ('source','revision','area','section'))


def _history(store,series):
    """Index once for the whole volume. A later explicit retry supersedes its own attempt."""
    latest=set()
    by_scope={}
    for record in store.rows('SELECT * FROM reference_runs WHERE series=? ORDER BY created DESC,rowid DESC',(series,)):
        if record['signature'] in latest:
            continue
        latest.add(record['signature'])
        prior=json.loads(record['spec'])
        pin=prior['scope'].get('alignment')
        if pin and record['state'] in (*ACTIVE,'unknown'):
            old=store.db.execute('SELECT data FROM parallel_chapters WHERE series=? AND id=? AND revision=?',
                                 (series,pin['id'],pin['revision'])).fetchone()
            # A split or merge changes group IDs. Keep the old physical positions
            # quarantined until an operator explicitly resolves the original job.
            if old:
                prior['held']={b for g in json.loads(old['data'])['groups'] if g['id'] in prior['selected']
                               for b in g['left']+g['right']}
        by_scope.setdefault(_scope_key(prior['scope']),[]).append((record,prior))
    return by_scope


def _coverage(data,spec,config,history):
    # A different alignment revision alone need not invalidate neighbouring groups.
    # The stamp includes each group's uninterrupted confirmation and exact material.
    index={r['id']:r for r in data['rows']}
    covered={}
    for record,prior in history.get(_scope_key(spec),()):
        state=record['state']
        ids=prior['selected']
        unresolved=state in (*ACTIVE,'unknown')
        if unresolved and prior.get('held'):
            ids=set(ids).union(k for k,r in index.items()
                               if any(b.block in prior['held'] for b in r['target']+r['other']))
        if not unresolved:
            if prior['profile']!=config or not all(k in index for k in ids):
                continue
            part=dict(data,rows=[index[k] for k in ids])
            if witness.stamp(spec,part,config)!=record['signature']:
                continue
        metrics=json.loads(record['metrics'])
        if state=='completed' and (metrics.get('saturated') or metrics.get('candidates',0)>=8):
            state='limit'
        for k in ids:
            if k in index and (k not in covered or unresolved):
                covered[k]=(state,record['id'],metrics)
    return covered


def partition(data,spec,config,covered):
    rows=data['rows']
    groups=[]
    start=0
    while start<len(rows):
        first=rows[start]
        old=covered.get(first['id'])
        group=dict(first=start+1,selected=[first['id']],state='blocked')
        if old:
            state,ident,metrics=old
            group.update(state=state,id=ident,metrics=metrics)
            for row in rows[start+1:start+witness.MAX_ROWS]:
                if covered.get(row['id'])!=old:
                    break
                group['selected'].append(row['id'])
        else:
            selected=[]
            for row in rows[start:start+witness.MAX_ROWS]:
                if row['id'] in covered or (selected and any(b.possible_shift for side in ('target','other') for b in row[side])):
                    break
                selected.append(row['id'])
                try:
                    sub=witness.subset(dict(data,rows=rows[start:start+len(selected)]),selected)
                    size=len(dumps(payload(sub,config)).encode())
                except (Conflict,ValueError) as exc:
                    if len(selected)==1:
                        group['reason']=str(exc)
                    break
                group.update(state='ready',selected=list(selected),chars=sub['chars'],size=size,
                             signature=witness.stamp(spec,sub,config))
        groups.append(group)
        start+=len(group['selected'])
    return groups


def _parse(response,config,metrics):
    if not isinstance(response,dict):
        raise Conflict('缺少結構化回覆')
    metrics['usage']=usage.normalize(response.get('usage'))
    http_dispatch.require_complete_input(response)
    if response.get('model') not in (None,config['model']):
        raise Conflict('服務回報的模型名稱不符')
    options=response.get('choices')
    if not isinstance(options,list) or len(options)!=1 or options[0].get('finish_reason')!='stop':
        raise Conflict('輸出未完整結束，未寫入候選。請縮小提取範圍。')
    try:
        value=json.loads(options[0]['message']['content'])
    except (ValueError,KeyError,TypeError,RecursionError):
        raise Conflict('無法解析候選，未寫入資料') from None
    if not isinstance(value,dict) or set(value)!={'items'}:
        raise Conflict('缺少候選陣列，未寫入資料')
    return value['items']


def _update(store,series,ident,state,message,stats):
    store.db.execute('UPDATE reference_runs SET state=?,message=?,metrics=?,updated=? WHERE series=? AND id=?',
                     (state,message[:240],dumps(stats),time.time(),series,ident))


def _worker(store,root,series,ident,cancel):
    stats=dict(calls=0)
    started=time.perf_counter()
    sent=returned=False
    final=None

    def notify(message):
        with store.lock,store.db:
            if not sent and not cancel.is_set():
                _update(store,series,ident,'running',message,stats)

    def dispatch(phase,*args):
        nonlocal sent,returned
        if phase=='started':
            with store.atomic_write():
                if cancel.is_set() or sent:
                    raise Conflict('本次提取已取消或送出')
                memory.material(store,series,memory.run(store,series,ident))
                stats['calls']=1
                _update(store,series,ident,'sent','已送往本機 Qwen4，等待候選',stats)
                sent=True
        elif phase=='returned':
            returned=True

    try:
        with store.lock:
            record=memory.run(store,series,ident)
            config=profile(json.loads(record['spec'])['profile'])
            data=memory.material(store,series,record)
            request=payload(data,config)
            stats.update(chars=data['chars'],input_bytes=len(dumps(request).encode()))
        with model_reports.observe(config,stats=stats), local_services.pool.hold(
                root,config,cancel,stats,notify,release=False):
            # Release the queue slot after every durable result. The worker's
            # own idle service can then be reused briefly by another approved
            # request; queued models can immediately take the GPU instead.
            now=time.perf_counter()
            response=providers.api_call(config['base_url'],'chat/completions',request,'',True,
                                        timeout=240,dispatch=dispatch)
            stats['inference_ms']=round((time.perf_counter()-now)*1000)
            returned=True
            items=_parse(response,config,stats)
            with store.atomic_write():
                if cancel.is_set() or memory.run(store,series,ident)['state']!='sent':
                    raise Conflict('已取消，不採用晚到結果')
                data=memory.material(store,series,record)
                stats.update(memory.ingest(store,series,ident,data,items))
                stats['saturated']=len(items)>=8
                success=('completed',f"提取完成 · {stats['candidates']} 項候選 · {stats['unsupported']} 項須補證")
                if stats['saturated']:
                    success=('completed','已保存 · 候選達上限，請檢查有無漏項')
                _update(store,series,ident,*success,stats)
            final=success  # Only report success once the candidates and receipt committed.
    except Exception as e:
        if final is None:
            stats.pop('candidates',None)
            stats.pop('unsupported',None)
            if cancel.is_set():
                final=('cancelled','已停止，不採用回覆')
            elif sent and not returned:
                final=('unknown','已送出但結果不明。程式不會自動重送。')
            else:
                final=('failed',str(e) if isinstance(e,(Conflict,providers.ProviderError,ValueError)) else
                       '無法完成本機提取，請檢查模型與來源版本')
    finally:
        stats['wall_ms']=round((time.perf_counter()-started)*1000)
        with store.lock,store.db:
            if final:
                _update(store,series,ident,*final,stats)
            _cancels.pop(ident,None)


def start(store,root,series,body):
    check_fields(body,('scope','selected','profile','signature','request_key','retry','confirmed','planned'))
    if type(body.get('planned',False)) is not bool:
        raise ValueError('派送類型無效')
    key=name(body.get('request_key'),'提交識別碼',100)
    if body.get('confirmed') is not True:
        raise ValueError('請先確認送往本機的段落')
    with store.lock:
        with store.atomic_write():
            spec,_,signature,previous,scope=_prepare(store,series,body)
            if body.get('signature')!=signature:
                raise Conflict('原文、對齊或模型已變更，請重新預覽')
            prior=store.db.execute('SELECT * FROM reference_runs WHERE series=? AND request_key=?',(series,key)).fetchone()
            if prior:
                if prior['signature']!=signature:
                    raise Conflict('相同識別碼不能更改提取內容')
                return dict(_public(prior),reused=True)
            if previous:
                if previous['state'] in (*ACTIVE,'completed'):
                    return dict(_public(previous),reused=True)
                if previous['state']=='unknown' and body.get('retry')!=previous['id']:
                    raise Conflict('上次請求結果不明，須明確確認才能重新派送')
            # A manual batch can overlap the proposed one and extend past it.
            # Recheck its complete evidence under this same write lock.
            covered=_coverage(scope,spec['scope'],spec['profile'],_history(store,series))
            for key_id in spec['selected']:
                if key_id not in covered:
                    continue
                state,old,_=covered[key_id]
                if body.get('planned'):
                    raise Conflict('這批的進度已改變，請重新預覽。未重送已處理的段落。')
                if state in (*ACTIVE,'unknown') and not (
                        previous and old==previous['id'] and state=='unknown' and body.get('retry')==old):
                    raise Conflict('範圍內有未結案的提取，請先查核原批次。不能改選段落重新派送。')
            if store.db.execute("SELECT 1 FROM reference_runs WHERE state IN ('queued','running','sent')").fetchone():
                raise Conflict('已有參考提取進行中，請先等候或取消')
            ident=uid()
            store.db.execute('INSERT INTO reference_runs VALUES(?,?,?,?,?,?,?,?,?,?)',
                (series,ident,key,signature,dumps(spec),'queued','等待本機模型','{}',time.time(),time.time()))
        cancel=_cancels[ident]=threading.Event()
        threading.Thread(target=_worker,args=(store,root,series,ident,cancel),daemon=True).start()
        return _public(memory.run(store,series,ident))


def status(store,series,body):
    check_fields(body,('id','cancel'))
    with store.lock:
        if 'id' not in body:
            return dict(items=[_public(r) for r in store.rows(
                'SELECT * FROM reference_runs WHERE series=? ORDER BY created DESC LIMIT 30',(identifier(series,'系列'),))])
        record=memory.run(store,series,body['id'])
        if body.get('cancel') is True and record['state'] in ACTIVE and record['id'] in _cancels:
            _cancels[record['id']].set()
            record['message']='取消中，將捨棄尚未保存的回覆'
        return _public(record)
