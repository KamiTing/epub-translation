"""Series-level, versioned identities, forms, mentions, evidence and directed assertions."""
import json
import re
import time

import chapter_labels
import reference_scope as witness
import source_catalog as catalog
from series_workshop import check_fields, identifier, name
from store import Conflict, dumps, uid


def setup(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS reference_runs(
      series TEXT NOT NULL REFERENCES series(id), id TEXT NOT NULL, request_key TEXT NOT NULL,
      signature TEXT NOT NULL, spec TEXT NOT NULL, state TEXT NOT NULL,
      message TEXT NOT NULL, metrics TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL,
      PRIMARY KEY(series,id), UNIQUE(series,request_key)
    );
    CREATE INDEX IF NOT EXISTS reference_reuse ON reference_runs(series,signature,state);
    CREATE TABLE IF NOT EXISTS series_identities(
      series TEXT NOT NULL REFERENCES series(id), id TEXT NOT NULL, kind TEXT NOT NULL,
      label TEXT NOT NULL, created REAL NOT NULL, PRIMARY KEY(series,id)
    );
    CREATE TABLE IF NOT EXISTS series_claims(
      series TEXT NOT NULL, id TEXT NOT NULL, revision INTEGER NOT NULL,
      run TEXT NOT NULL, state TEXT NOT NULL, entity TEXT, item TEXT NOT NULL,
      context TEXT NOT NULL, issue TEXT NOT NULL, actor TEXT NOT NULL, created REAL NOT NULL,
      PRIMARY KEY(series,id,revision),
      FOREIGN KEY(series,run) REFERENCES reference_runs(series,id),
      FOREIGN KEY(series,entity) REFERENCES series_identities(series,id)
    );
    CREATE VIEW IF NOT EXISTS current_series_claims AS SELECT c.* FROM series_claims c
      WHERE NOT EXISTS(SELECT 1 FROM series_claims n WHERE n.series=c.series AND n.id=c.id
                       AND n.revision>c.revision);
    CREATE TABLE IF NOT EXISTS series_evidence(
      series TEXT NOT NULL, claim TEXT NOT NULL, revision INTEGER NOT NULL, side INTEGER NOT NULL,
      proof TEXT NOT NULL, PRIMARY KEY(series,claim,revision,side),
      FOREIGN KEY(series,claim,revision) REFERENCES series_claims(series,id,revision)
    );
    CREATE VIEW IF NOT EXISTS series_forms AS SELECT series,id,revision,entity,state,
      json_extract(item,'$.surface') AS surface,json_extract(item,'$.original') AS original,
      json_extract(item,'$.form') AS form,json_extract(item,'$.speaker') AS speaker,
      json_extract(item,'$.listener') AS listener FROM current_series_claims
      WHERE json_extract(item,'$.kind') IN ('name','address','term');
    CREATE VIEW IF NOT EXISTS series_mentions AS SELECT series,claim,revision,side,
      json_extract(proof,'$.ref') AS source,json_extract(proof,'$.block') AS block,
      json_extract(proof,'$.mention') AS offsets,json_extract(proof,'$.text') AS surface
      FROM series_evidence;
    CREATE VIEW IF NOT EXISTS series_relationships AS SELECT series,id,revision,entity,state,context,
      json_extract(item,'$.subject') AS subject,json_extract(item,'$.predicate') AS predicate,
      json_extract(item,'$.object') AS object,
      json_extract(context,'$.subject_entity') AS subject_entity,
      json_extract(context,'$.object_entity') AS object_entity FROM current_series_claims
      WHERE json_extract(item,'$.kind')='relation';
    CREATE TABLE IF NOT EXISTS series_bindings(
      series TEXT NOT NULL, id TEXT NOT NULL, revision INTEGER NOT NULL, claim TEXT NOT NULL,
      claim_revision INTEGER NOT NULL, rule TEXT NOT NULL, rule_revision INTEGER NOT NULL,
      book TEXT NOT NULL, active INTEGER NOT NULL, created REAL NOT NULL,
      PRIMARY KEY(series,id,revision),
      FOREIGN KEY(series,claim,claim_revision) REFERENCES series_claims(series,id,revision),
      FOREIGN KEY(series,rule,rule_revision) REFERENCES series_source_rules(series,id,revision),
      FOREIGN KEY(series,book) REFERENCES series_books(series,book)
    );
    CREATE VIEW IF NOT EXISTS current_series_bindings AS SELECT c.* FROM series_bindings c
      WHERE NOT EXISTS(SELECT 1 FROM series_bindings n WHERE n.series=c.series AND n.id=c.id
                       AND n.revision>c.revision);
    CREATE TABLE IF NOT EXISTS reference_examples(
      series TEXT NOT NULL, binding TEXT NOT NULL, revision INTEGER NOT NULL,
      PRIMARY KEY(series,binding,revision),
      FOREIGN KEY(series,binding,revision) REFERENCES series_bindings(series,id,revision)
    );
    CREATE TABLE IF NOT EXISTS reference_modes(
      book TEXT PRIMARY KEY REFERENCES books(id), revision INTEGER NOT NULL, mode TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS reference_uses(
      request TEXT PRIMARY KEY, book TEXT NOT NULL, stage TEXT NOT NULL, pins TEXT NOT NULL, created REAL NOT NULL
    );
    CREATE INDEX IF NOT EXISTS series_bindings_work ON series_bindings(book,active);
    CREATE TABLE IF NOT EXISTS reference_receipts(
      request TEXT PRIMARY KEY,series TEXT NOT NULL REFERENCES series(id),book TEXT NOT NULL,
      unit TEXT NOT NULL, pins TEXT NOT NULL, created REAL NOT NULL
    );
    """)


def run(store,series,ident):
    row=store.db.execute('SELECT * FROM reference_runs WHERE series=? AND id=?',
                         (identifier(series,'系列'),identifier(ident,'提取紀錄'))).fetchone()
    if not row:
        raise Conflict('找不到本系列的提取紀錄')
    return dict(row)


def material(store,series,record,cache=None):
    spec=json.loads(record['spec'])
    data=witness.select(store,series,spec['scope'],spec['selected'],cache,prior=True)
    if witness.stamp(spec['scope'],data,spec['profile'])!=record['signature']:
        raise Conflict('證據版本或提取範圍已改變')
    return data


def get(store,series,pin):
    check_fields(pin,('id','revision'))
    row=store.db.execute('SELECT * FROM current_series_claims WHERE series=? AND id=?',
                         (series,identifier(pin.get('id'),'候選'))).fetchone()
    if not row or row['revision']!=catalog.number(pin.get('revision'),'知識修訂',1,10**9):
        raise Conflict('此項已被其他操作修改，請重新核對')
    return dict(row)


def proofs(store,row):
    return [json.loads(r[0]) for r in store.db.execute('''SELECT proof FROM series_evidence
        WHERE series=? AND claim=? AND revision=? ORDER BY side''',(row['series'],row['id'],row['revision']))]


def checked(store,series,row,cache=None):
    if row['state']!='approved' or row['issue']:
        raise Conflict('此項未經核准或已撤回')
    data=material(store,series,run(store,series,row['run']),cache)
    item=json.loads(row['item'])
    if witness.validate_item(data,item)!=proofs(store,row):
        raise Conflict('證據範圍或引句已改變')
    return data,item


def _append(store,series,ident,revision,job,item,proof,state='candidate',entity=None,
            context=None,issue='',actor='model'):
    store.db.execute('INSERT INTO series_claims VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                     (series,ident,revision,job,state,entity,dumps(item),dumps(context or {}),issue,actor,time.time()))
    store.db.executemany('INSERT INTO series_evidence VALUES(?,?,?,?,?)',
                         ((series,ident,revision,i,dumps(p)) for i,p in enumerate(proof)))


def ingest(store,series,job,data,items):
    """Invalid quotations can be corrected locally. They never authorize a citation."""
    if not isinstance(items,list) or len(items)>8:
        raise ValueError('回傳筆數超出契約，沒有採用')
    invalid=0
    seen=set()
    for item in items:
        if (not isinstance(item,dict) or set(item)!=set(witness.FIELDS) or
                not all(isinstance(v,str) and len(v)<=1200 for v in item.values()) or
                item['kind'] not in witness.KINDS or item['form'] not in witness.FORMS):
            raise ValueError('候選結構不完整，沒有採用')
        fingerprint=tuple(item[k] for k in witness.FIELDS if k!='note')
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        issue=''
        try:
            proof=witness.validate_item(data,item)
        except ValueError as error:
            invalid+=1
            issue=str(error)
            proof=[]
        _append(store,series,uid(),1,job,item,proof,issue=issue)
    return dict(candidates=len(seen),unsupported=invalid)


def conflicts(store,series,row,item,cache=None):
    if item['kind'] not in ('name','address','term'):
        return []
    cache={} if cache is None else cache
    result=[]
    for other in store.rows("""SELECT f.id,f.surface,f.original,f.entity,f.state,r.spec FROM series_forms f
        JOIN current_series_claims c ON c.series=f.series AND c.id=f.id
        JOIN reference_runs r ON r.series=c.series AND r.id=c.run
        WHERE f.series=? AND f.id!=? AND f.state IN ('approved','candidate')
        AND (f.surface=? OR (?!='' AND f.original=?))""",
        (series,row['id'],item['surface'],item['original'],item['original'])):
        if _access(store,series,other,cache):
            other.pop('spec')
            result.append(other)
    return result


def _identity_active(store,series,ident,kind):
    rows=store.rows("""SELECT r.spec FROM current_series_claims c
        JOIN series_identities e ON e.series=c.series AND e.id=c.entity
        JOIN reference_runs r ON r.series=c.series AND r.id=c.run
        WHERE c.series=? AND e.id=? AND e.kind=? AND c.state IN ('approved','candidate')""",
        (series,identifier(ident,'身分'),kind))
    cache={}
    return any(_access(store,series,r,cache) for r in rows)


def _flags(item,others,data):
    warnings=[]
    if data['direction']=='zh-zh' and item['original'] and item['kind'] in ('name','address','term'):
        from series_source import _simplify
        if _simplify.convert(item['surface'])!=_simplify.convert(item['original']):
            warnings.append('兩側用詞不同，請核對前後文中實際指的是誰或什麼。引句存在仍可能配錯。')
    if others:
        warnings.append('同名或多種譯法，須逐筆核對身分')
    if item['kind']=='address' or item['kind']=='name' and item['form']!='full':
        warnings.append('請核對全名、簡稱、暱稱或敬稱所指的身分')
    if item['kind'] in ('relation','style'):
        warnings.append('須核對說話視角、語氣或關係方向')
    if item['kind']=='address' and (not item['speaker'] or not item['listener']):
        warnings.append('說話者或對象未明，請保留未知或補證')
    if item['kind']=='term' or len(item['surface'].strip())<=1 or item['surface'] in (
            '圖書館','国王','國王','公主','殿下','陛下','老師','先生','大人','母親','父親','王宮','學校','魔法'):
        warnings.append('請排除普通名詞及泛稱')
    if data['direction']=='ja-index':
        warnings.append('日文單語只能索引原表記')
    if any(not m['trusted'] for m in data['meta']):
        warnings.append('來源尚未信任')
    return warnings


def _entity(store,series,body,item,others):
    if item['kind'] not in ('name','address','term'):
        return None
    choice=body.get('entity')
    kind='term' if item['kind']=='term' else 'person'
    if choice and choice!='new':
        if not _identity_active(store,series,choice,kind):
            raise Conflict('無法連結到這個系列身分')
        return choice
    if others and choice!='new':
        raise Conflict('請明確指定為新身分或連結既有人物，程式不依名稱合併')
    label=name(body.get('label') or item['surface'],'辨識名稱',120)
    old=store.rows('SELECT id FROM series_identities WHERE series=? AND kind=? AND label=?',
                   (series,kind,label))
    if any(_identity_active(store,series,r['id'],kind) for r in old):
        raise Conflict('這個辨識名稱已存在。請加上身分說明，或指定既有身分。')
    ident=uid()
    store.db.execute('INSERT INTO series_identities VALUES(?,?,?,?,?)',(series,ident,kind,label,time.time()))
    return ident


def _one(store,series,body,cache,batch):
    check_fields(body,('claim','decision','item','entity','label','context','confirmed'))
    row=get(store,series,body.get('claim'))
    decision=body.get('decision')
    allowed={'candidate':('approve','reject','edit'),'approved':('withdraw','edit'),
             'rejected':('edit',),'withdrawn':('edit',)}
    if decision not in allowed.get(row['state'],()):
        raise Conflict('目前狀態無法執行這個決定')
    entity=row['entity']
    context=json.loads(row['context'])
    item=json.loads(row['item'])
    proof=proofs(store,row)
    issue=row['issue']
    state={'approve':'approved','reject':'rejected','edit':'candidate','withdraw':'withdrawn'}[decision]
    if decision in ('edit','approve'):
        data=material(store,series,run(store,series,row['run']),cache)
        item=body.get('item',item)
        proof=witness.validate_item(data,item)
        issue=''
        context=body.get('context',context)
        check_fields(context,('perspective','period','known_by','status','subject_entity','object_entity'))
        if any(not isinstance(v,str) or len(v)>150 for v in context.values()) or context.get(
                'status','reported') not in ('reported','fact','uncertain'):
            raise ValueError('適用範圍或主張狀態無效')
        if item['kind']=='relation':
            linked=[context[k] for k in ('subject_entity','object_entity') if context.get(k)]
            if len(set(linked))!=len(linked) or not all(
                    _identity_active(store,series,k,'person') for k in linked):
                raise Conflict('請分別核對關係兩側的身分，無法確定時留空')
        else:
            context={}
        if decision=='approve':
            if not all(m['trusted'] for m in data['meta']):
                raise Conflict('請先在來源範圍核准信任')
            others=conflicts(store,series,row,item,cache)
            flags=_flags(item,others,data)
            if batch and (entity or flags or row['issue'] or item['kind']!='name'):
                raise Conflict('成批核准只接受有明確證據且無衝突的人名。請另行核對疑點。')
            if flags and body.get('confirmed') is not True:
                raise Conflict('請確認已逐項核對歧義及證據')
            entity=_entity(store,series,body,item,others)
            if item['kind']=='relation':
                context=dict(context,status=context.get('status','reported'))
        elif entity:
            old_kind=json.loads(row['item'])['kind']
            if (item['kind'] not in ('term','address','name') or
                    (old_kind=='term')!=(item['kind']=='term')):
                entity=None
    revision=row['revision']+1
    _append(store,series,row['id'],revision,row['run'],item,proof,state,entity,context,issue,'human')
    return dict(id=row['id'],revision=revision,state=state,entity=entity)


def decide(store,series,body):
    if 'batch' not in body:
        return _one(store,series,body,{},False)
    check_fields(body,('batch',))
    items=body['batch']
    if not isinstance(items,list) or not 1<=len(items)<=40:
        raise ValueError('每次可成批核准 1 至 40 項')
    cache={}
    return dict(items=[_one(store,series,dict(claim=pin,decision='approve'),cache,True) for pin in items])


def _access(store,series,record,cache):
    request=json.loads(record['spec'])
    spec=request['scope']
    key=(json.dumps(spec,sort_keys=True),tuple(request['selected']))
    if key not in cache:
        try:
            if 'alignment' in spec:
                pin=spec['alignment']
                doc,_,groups=witness.parallel.confirmed(store,series,pin,prior=True)
                if not set(request['selected']).issubset(g['id'] for g in groups):
                    raise Conflict('已解除對齊')
                info=witness.parallel.pair_info(store,series,dict(id=doc['pair'],revision=doc['pair_revision']))
                refs=[info['origin'],info['target']]
                direction=info['direction']
                if refs[0]['language']!='zh-Hant':
                    refs.reverse()
                languages=[r['language'] for r in refs]
            else:
                refs=[spec]
                languages=[catalog.pinned(store,series,spec)[1]['language']]
                direction='ja-index' if languages[0]=='ja' else 'zh-only'
            for ref in refs:
                witness.parallel.readable(store,series,ref)
            cache[key]=dict(direction=direction,languages=languages,meta=[
                catalog.pinned(store,series,x)[1] if 'book' not in x else
                dict(trusted=True,read=True,cite=False,send=False) for x in refs])
        except (ValueError,OSError):
            cache[key]=None
    return cache[key]


def _binding_labels(store,series):
    result={}
    works={}
    for b in store.rows('''SELECT b.id,b.revision,b.claim,b.claim_revision,b.rule,b.rule_revision,b.book,d.data,
        EXISTS(SELECT 1 FROM reference_examples q WHERE q.binding=b.id AND q.series=b.series
               AND q.revision=b.revision) AS include_example
        FROM current_series_bindings b JOIN series_source_rules d
        ON b.series=d.series AND b.rule=d.id AND b.rule_revision=d.revision
        WHERE b.series=? AND b.active=1 AND d.active=1 AND NOT EXISTS(
            SELECT 1 FROM series_source_rules n WHERE n.series=d.series AND n.id=d.id AND n.revision>d.revision)
        ''',(series,)):
        info=json.loads(b.pop('data'))
        def name(p):
            title=labels.get(p['order'][0], '章名未載入')
            return f"「{title}」第 {p['paragraph']} 段第 {p['offset']+1} 字"
        try:
            if b['book'] not in works:
                work=catalog.work(store,series,b['book'])
                sections=sorted(work['sections'],key=lambda s:s['contents_position'])
                works[b['book']]=(work['version'],chapter_labels.captions((s['number'],s['title']) for s in sections))
            version,labels=works[b['book']]
            if version!=info['target']['version']:
                continue
        except ValueError:
            continue
        b['description']=name(info['target'])+' 起'+('，至'+name(info['until'])+'前' if info.get('until') else '')
        result.setdefault((b['claim'],b['claim_revision']),[]).append(b)
    return result


def inventory(store,series,body):
    check_fields(body,('offset','state','query','run','entity'))
    state=body.get('state','all')
    query=body.get('query','')
    if state not in ('all','candidate','approved','rejected','withdrawn','inactive') or not isinstance(
            query,str) or len(query)>150:
        raise ValueError('查詢範圍無效')
    with store.lock:
        identifier(series,'系列')
        rows=store.rows('''SELECT c.*,r.spec FROM current_series_claims c JOIN reference_runs r
            ON c.series=r.series AND c.run=r.id WHERE c.series=? ORDER BY c.created DESC,c.id''',(series,))
        labels={r['id']:r for r in store.rows('SELECT id,label,kind FROM series_identities WHERE series=? ORDER BY label',(series,))}
        bindings=_binding_labels(store,series)
        active_ids=set()
        result=[]
        cache={}
        counts=dict(candidate=0,approved=0,rejected=0,withdrawn=0,inactive=0)
        for r in rows:
            visible=_access(store,series,r,cache)
            k=r['state'] if visible else 'inactive'
            counts[k]+=1
            if visible and r['entity'] and k in ('approved','candidate'):
                active_ids.add(r['entity'])
            if ((state!='all' and state!=k) or body.get('run') and r['run']!=body['run'] or
                    body.get('entity') and r['entity']!=body['entity']):
                continue
            item=json.loads(r['item']) if visible else {}
            label=labels.get(r['entity'],{}).get('label','') if visible else ''
            if query and query.casefold() not in (' '.join(item.values())+' '+label).casefold():
                continue
            result.append(dict(id=r['id'],revision=r['revision'],run=r['run'],state=k,
                               saved_state=r['state'],label=label,item=item,
                               issue=r['issue'] if visible else '來源、權限或對齊已變更，僅保留紀錄',
                               entity=r['entity'] if visible else None,
                               bindings=bindings.get((r['id'],r['revision']),[]) if visible else []))
        offset=catalog.number(body.get('offset',0),'分頁',0,10**7)
        page=result[offset:offset+30]
        import reference_delivery
        for r in page:
            if r['state'] not in ('candidate','approved'):
                continue
            data=_access(store,series,run(store,series,r['run']),cache)
            if r['state']=='candidate':
                r['flags']=_flags(r['item'],conflicts(store,series,r,r['item'],cache),data)
            else:
                try:
                    r['language']=reference_delivery._grant(data,r['item'],False)
                    r['citable']=True
                except Conflict as e:
                    r.update(citable=False,restriction=str(e))
        return dict(counts=counts,total=len(result),items=page,offset=offset,
                    identities=[v for k,v in labels.items() if k in active_ids])


def detail(store,series,pin):
    with store.lock:
        row=get(store,series,pin)
        record=run(store,series,row['run'])
        data=material(store,series,record)
        item=json.loads(row['item'])
        comparison=[]
        cache={}
        for other in conflicts(store,series,row,item,cache):
            other_row=store.db.execute('SELECT * FROM current_series_claims WHERE series=? AND id=?',
                                      (series,other['id'])).fetchone()
            comparison.append(dict(other,item=json.loads(other_row['item']),proof=proofs(store,other_row)))
        history=store.rows('''SELECT revision,actor,state,item,context,entity,created FROM series_claims
                              WHERE series=? AND id=? ORDER BY revision DESC''',(series,row['id']))
        for old in history:
            old['item']=json.loads(old['item'])
            old['context']=json.loads(old['context'])
        return dict(claim=pin,item=item,proof=proofs(store,row),state=row['state'],issue=row['issue'],
                    entity=row['entity'],history=history,context=json.loads(row['context']),
                    flags=_flags(item,comparison,data),comparison=comparison,
                    source=json.loads(record['spec'])['scope'],meta=data['meta'],refs=data['refs'],
                    direction=data['direction'],languages=data['languages'],
                    rows=[witness._show(r) for r in data['rows']])
