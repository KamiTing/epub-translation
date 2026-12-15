"""First-use gate. Only a compact, approved, exact spelling may enter drafting.

Claims are not copied into the work glossary. Keep private evidence pins out of
model prompts, and re-open the grants for every read, dispatch and late result.
"""
import json
import re
from urllib.parse import urlsplit

import finalization
import parallel_text
import series_memory as memory
import source_catalog as catalog
import source_visibility as visibility
from series_source import _simplify
from series_workshop import check_fields, identifier
from store import Conflict, dumps, uid
import term_forms
import time


def _language(data):
    if data['direction']=='ja-zh':
        return 'ja'
    if data['direction'] in ('zh-zh','zh-only') and data['languages'][0]=='zh-Hant':
        return 'zh-Hans'
    raise Conflict('這是單語表記索引，尚無可核對的繁中譯名')


def _grant(data,item,remote):
    if item['kind'] not in ('name','address','term','style','relation'):
        raise Conflict('未支援的系列證據')
    if not all(m['trusted'] and m.get('read') and m['cite'] for m in data['meta']):
        raise Conflict('所有證據都需獨立授權引用。正文工作可比對，作為出處時須另指定有權限的參考本。')
    if remote and not all(m['send'] for m in data['meta']):
        raise Conflict('未允許外送')
    return _language(data)


def bind(store,series,body):
    check_fields(body,('claim','target','mode','until','confirmed','include_example'))
    row=memory.get(store,series,body.get('claim'))
    data,item=memory.checked(store,series,row)
    lang=_grant(data,item,False)
    mode=body.get('mode')
    example=catalog.flag(body.get('include_example',False))
    if item['kind'] in ('style','relation') and not example:
        raise Conflict('文體和關係只提供唯讀證據，請先允許引用引句')
    if example and mode=='term':
        raise Conflict('非劇情用語範圍不包含劇情引句')
    if mode=='term' and item['kind']!='term':
        raise Conflict('非劇情用語只適用於獨立核准的術語')
    if (item['speaker'] or item['listener']) and mode!='window':
        raise Conflict('說話者或對象限定的稱呼，須逐段指定適用範圍')
    proof=memory.proofs(store,row)[0]
    origin=dict(proof['ref'],block=proof['block'],cp=proof['cp'])
    target=body.get('target')
    if not isinstance(target,dict):
        raise ValueError('請選擇目標工作及可見起點')
    work=visibility._target(store,series,target)
    if work['language'] in catalog.LANG and work['language']!=lang and not any(
            c['language']==lang for c in work['sections']):
        raise Conflict('這項對照不適用於該工作語言')
    rule=visibility.disclose(store,series,dict(origin=origin,target=target,until=body.get('until'),
                                               mode=mode,confirmed=body.get('confirmed')))
    ident=uid()
    store.db.execute('INSERT INTO series_bindings VALUES(?,?,?,?,?,?,?,?,?,?)',
                     (series,ident,1,row['id'],row['revision'],rule['id'],rule['revision'],
                      target['book'],1,time.time()))
    if example:
        store.db.execute('INSERT INTO reference_examples VALUES(?,?,1)',(series,ident))
    return dict(id=ident,revision=1,rule=rule,language=lang,include_example=example)


def withdraw(store,series,body):
    check_fields(body,('id','revision'))
    r=store.db.execute('SELECT * FROM current_series_bindings WHERE series=? AND id=?',
                       (series,identifier(body.get('id'),'引用'))).fetchone()
    if not r or not r['active'] or r['revision']!=catalog.number(body.get('revision'),'引用版本'):
        raise Conflict('這項引用已變更')
    store.db.execute('INSERT INTO series_bindings VALUES(?,?,?,?,?,?,?,?,?,?)',
                     (series,r['id'],r['revision']+1,r['claim'],r['claim_revision'],r['rule'],
                      r['rule_revision'],r['book'],0,time.time()))
    rule=store.db.execute('SELECT revision,active FROM series_source_rules WHERE series=? AND id=? ORDER BY revision DESC LIMIT 1',
                          (series,r['rule'])).fetchone()
    if rule and rule['active'] and rule['revision']==r['rule_revision']:
        visibility.withdraw(store,series,dict(id=r['rule'],revision=r['rule_revision']))
    return dict(id=r['id'],revision=r['revision']+1)


def is_remote(config):
    if config.get('backend')=='convert':
        return False
    if config.get('backend') not in ('chat','responses') or not config.get('local_only'):
        return True
    return urlsplit(config.get('base_url','')).hostname not in ('127.0.0.1','::1','localhost')


def review_destination(store,book,config):
    """Include downstream reviewers in permission checks before analysis."""
    remote=is_remote(config)
    if not remote and config.get('_pipeline_id'):
        # A local analysis may be followed by an external audit. Avoid
        # deriving proposals from citations that cannot follow the workflow.
        import book_pipeline,workflow_policy
        row=store.db.execute('SELECT config FROM book_pipelines WHERE id=? AND book=?',
                             (config['_pipeline_id'],book)).fetchone()
        if row:
            profiles=json.loads(row[0])
            required=workflow_policy.requirements(workflow_policy.normalize(profiles.get('workflow')))
            remote=any(is_remote(book_pipeline.profile_for_stage(profiles,stage)) for stage in required)
    return remote or bool(config.get('_remote_review'))


def _matches(item,language,text):
    if language=='ja':
        source=item['original']
        if item.get('kind') in ('name','address'):
            return [source] if term_forms.name_count(text,source) else []
        return [source] if source and source in text else []
    # An existing Chinese spelling may identify its simplified glyph variant.
    # This is never used to invent a Japanese original or an alias.
    source=_simplify.convert(item['original'] or item['surface'])
    pattern='[·．・‧]'.join(re.escape(part) for part in re.split('[·．・‧]',source))
    return sorted(set(re.findall(pattern,text))) if source else []


def _bindings(store,book):
    return store.rows('''SELECT b.*,c.item,c.context,c.entity,r.data,r.active AS live_rule,r.revision AS latest,
        EXISTS(SELECT 1 FROM reference_examples q WHERE q.series=b.series AND q.binding=b.id
               AND q.revision=b.revision) AS include_example
        FROM current_series_bindings b JOIN current_series_claims c
        ON c.series=b.series AND c.id=b.claim AND c.revision=b.claim_revision
        JOIN series_source_rules r ON r.id=b.rule AND r.series=b.series AND r.revision=b.rule_revision
        WHERE b.active=1 AND b.book=? AND c.state='approved' AND r.active=1
        AND NOT EXISTS(SELECT 1 FROM series_source_rules n WHERE n.series=r.series AND n.id=r.id
                       AND n.revision>r.revision) ORDER BY b.created DESC,b.id''',(book,))


def _point(work,unit,block,offset):
    return dict(book=work['book'],version=work['version'],section=work['sections'][unit['chapter']]['id'],
                block=block.block,offset=offset)


def _near_forms(item,language,text):
    """Local human lookup only. Never expand a model rule by fuzzy matching."""
    spelling=item['original'] or item['surface']
    if language=='zh-Hans':
        spelling=_simplify.convert(spelling)
    if not 4<=len(spelling)<=24 or not spelling.isalpha():
        return []
    variants=set()
    for i in range(len(spelling)):
        pattern=re.escape(spelling[:i])+r'[^\W\d_]'+re.escape(spelling[i+1:])
        for match in re.finditer(pattern,text):
            if match.group()!=spelling:
                variants.add(match.group())
    return [(v,spelling) for v in sorted(variants)[:3]]


def _overlap(item,language,source,override):
    if not (source in override or override in source):
        return False
    if language=='ja' and item['kind'] in ('name','address'):
        # An override for a longer name does not govern a separate nickname.
        short,long=sorted((source,override),key=len)
        return bool(term_forms.name_count(long,short))
    return True


def _rules(store,unit,language,remote,terms,*,near=None):
    if language not in ('ja','zh-Hans'):
        return []
    book=unit['book']
    import reference_examples
    preference=reference_examples.mode(store,book)
    if preference['mode']=='off':
        return []
    rows=_bindings(store,book)
    if not rows:
        return []
    from understanding import plain
    import name_rules,person_search
    from review_context import digest
    text=plain(unit)
    overrides=[s for t in terms if t.get('kind')!='記憶' for s in term_forms.sources(t) if s and s in text]
    # A choice on a particular occurrence, or a previously settled work
    # rule, takes priority over a broad series-level spelling.
    original=store.unit(unit['id'])
    decisions=person_search.current_choices(store,original)
    if unit.get('_selected_blocks'):
        from knowledge_route import paragraph_choices
        decisions=paragraph_choices(original,unit['_selected_blocks'],decisions)
    overrides.extend(v['source'] for v in decisions)
    overrides.extend(r['source'] for r in name_rules.effective(store,book,[dict(unit,unit_id=unit['id'])]) if r['source'] in text)
    cache={}
    work=selected=None
    possible=[]
    meanings={}
    for r in rows:
        item=json.loads(r['item'])
        if item['kind'] not in ('name','address','term'):
            continue
        matches=[s for s in _matches(item,language,text) if not any(_overlap(item,language,s,m) for m in overrides)]
        hints=[]
        if not matches and near is not None and not remote and len(near)<8:
            hints=[(v,s) for v,s in _near_forms(item,language,text)
                   if not any(v in m or m in v for m in overrides)]
        if not matches and not hints:
            continue
        series=r['series']
        try:
            claim=memory.get(store,series,dict(id=r['claim'],revision=r['claim_revision']))
            data,item=memory.checked(store,series,claim,cache)
            if _grant(data,item,False)!=language:
                continue
            record=memory.run(store,series,claim['run'])
            rule=json.loads(r['data'])
            if not work:
                work=catalog.work(store,series,book)
                ref=dict(parallel_text.anchor(work),section=work['sections'][unit['chapter']]['id'])
                selected=[b for b in visibility._work_blocks(store,series,ref)[2] if b.unit==unit['id']]
                if unit.get('_selected_blocks'):
                    selected=[b for b in selected if b.block in unit['_selected_blocks']]
                    if [b.block for b in selected]!=unit['_selected_blocks']:
                        raise Conflict('局部譯名的段落位置無法確認')
            if not selected:
                continue
            # One assignment is sent together. No evidence may be revealed to
            # an earlier paragraph or reach beyond the exclusive end.
            first=_point(work,unit,selected[0],0)
            shareable=not remote or all(m['send'] for m in data['meta'])
            opts=dict(id=r['rule'],revision=r['rule_revision'],remote=remote and shareable,
                      usage='term' if rule['mode']=='term' else 'plot')
            import knowledge_route
            decision=knowledge_route.route('translate','mapping',visible=visibility.check(store,series,dict(opts,at=first))['eligible'])
            if decision[0]!='required':
                continue
            if rule.get('until'):
                from context_positions import cluster_edges
                cp=list(cluster_edges(selected[-1].text))[-2]
                last=_point(work,unit,selected[-1],cp)
                if not visibility.check(store,series,dict(opts,at=last))['eligible']:
                    continue
            if hints:
                for current,previous in hints:
                    hint=dict(current=current,previous=previous,target=item['surface'],volume=data['meta'][0]['volume'])
                    if hint not in near and len(near)<8:
                        near.append(hint)
                continue
            for source in matches:
                # A private homonym can exclude a public result. Never permit
                # disclosure merely because its competing spelling is local.
                meanings.setdefault(source,set()).add((claim['entity'],item['surface']))
                if knowledge_route.route('translate','mapping',authorized=shareable)[0]!='required':
                    continue
                pin=dict(series=series,binding=r['id'],revision=r['revision'],claim=claim['id'],
                         knowledge=claim['revision'],rule=r['rule'],rule_revision=r['rule_revision'],
                         evidence=record['signature'],scope=json.loads(record['spec'])['scope'],
                         language=language,remote=remote,unit=unit['id'],target_version=work['version'])
                if preference['revision']:
                    pin['mode_revision']=preference['revision']
                term=dict(source=source,target=item['surface'],kind='術語' if item['kind']=='term' else '人名',
                          aliases=[],name_forms=[],note='')
                possible.append(dict(pin=pin,term=term,entity=claim['entity']))
        except (ValueError,OSError):
            continue
    # Conflicting identities or translations are never resolved by frequency.
    result=[]
    for match in sorted(possible,key=lambda x:-len(x['term']['source'])):
        source=match['term']['source']
        if len(meanings[source])!=1 or any(source in p['term']['source'] and text.count(source)==text.count(p['term']['source'])
                                   for p in result):
            continue
        if not any(p['term']==match['term'] for p in result):
            result.append(match)
    return result


def rules(store,unit,language,remote,terms):
    with store.lock:
        return _rules(store,unit,language,remote,terms)


@visibility.read_scope
def attach(store,unit,config,terms,result):
    if result.get('task')!='translate':
        return
    remote=is_remote(config)
    matches=rules(store,unit,result.get('source_language'),remote,terms)
    import reference_examples
    if not result.get('_paragraph_scope'):
        reference_examples.attach_draft(store,unit,config,result)
    if matches:
        result['terms']=[*result['terms'],*(m['term'] for m in matches)]
        result['_series_references']=matches


def guard(store,book,snapshot,unit_id):
    # A job without a reference never opens the series library or a second
    # snapshot. This includes legacy dispatch ledgers with no such tables.
    if snapshot.get('_series_references') or snapshot.get('_reference_pins') or snapshot.get('prior_examples'):
        _guard_references(store,book,snapshot,unit_id)


@visibility.read_scope
def _guard_references(store,book,snapshot,unit_id):
    if snapshot.get('_reference_pins') or snapshot.get('prior_examples'):
        import reference_examples
        reference_examples.guard(store,book,snapshot)
    matches=snapshot.get('_series_references')
    if not matches:
        return
    unit=store.unit(unit_id)
    if unit['book']!=book or snapshot.get('task')!='translate':
        raise Conflict('引用工作或段落版本不符')
    finalization.guard_model_edit(store,unit)
    if snapshot.get('_paragraph_scope'):
        from paragraph_drafts import project
        unit=project(unit,snapshot['_paragraph_scope']['blocks'])
    current=rules(store,unit,snapshot['source_language'],matches[0]['pin']['remote'],store.terms(book))
    if current!=matches or any(m['term'] not in snapshot.get('terms',[]) for m in matches):
        raise Conflict('引用來源、授權、對齊、揭露點或核准譯名已變更，未採用舊回覆')


def record(store,request,book,unit,snapshot):
    import reference_examples
    matches=snapshot.get('_series_references')
    if matches or snapshot.get('_reference_pins'):
        guard(store,book,snapshot,unit)
        reference_examples.record(store,request,book,snapshot)
    if matches:
        store.db.execute('INSERT INTO reference_receipts VALUES(?,?,?,?,?,?)',
            (request,matches[0]['pin']['series'],book,unit,dumps([x['pin'] for x in matches]),time.time()))


@visibility.read_scope
def guard_candidate(store,request,unit,expected=None):
    if not request and not expected:
        return
    with store.lock:
        row=store.db.execute("""SELECT r.unit AS anchor,r.snapshot,f.book,f.unit,f.pins,f.series
            FROM requests r LEFT JOIN reference_receipts f ON f.request=r.id WHERE r.id=?""",(request,)).fetchone()
        snapshot=json.loads(row['snapshot']) if row else {}
        import reference_examples
        reference_examples.guard_receipt(store,request,snapshot)
        saved=snapshot.get('_series_references')
        if not saved and not expected and not (row and row['pins']):
            return
        if (not saved or not row['pins'] or unit!=row['anchor'] or unit!=row['unit'] or
                row['series']!=saved[0]['pin']['series'] or
                json.loads(row['pins'])!=[m['pin'] for m in saved] or
                expected is not None and expected!=saved):
            raise Conflict('找不到與此次請求相符的引用紀錄，請重新確認')
        guard(store,row['book'],snapshot,unit)


@visibility.read_scope
def preview(store,series,body):
    check_fields(body,('at','remote','language'))
    with store.lock:
        at=visibility.point(store,series,body.get('at'))
        language=body.get('language')
        if language not in ('ja','zh-Hans'):
            raise ValueError('請指定日文或簡中初譯')
        remote=catalog.flag(body.get('remote',False))
        _,chapter,rows=visibility._work_blocks(store,series,at)
        block=next(b for b in rows if b.block==at['block'])
        unit=store.unit(block.unit)
        finalization.guard_model_edit(store,unit)
        near=[]
        matches=_rules(store,unit,language,remote,store.terms(unit['book']),near=near)
        import reference_examples
        from understanding import plain
        examples=reference_examples.preview(store,unit['book'],[unit],language,{} if remote else
            dict(backend='convert'),'understand',plain(unit))
        draft=reference_examples.preview(store,unit['book'],[unit],language,
            dict(backend='chat',output_mode='structured',local_only=not remote,base_url='http://127.0.0.1'),
            'translate',plain(unit))
        import knowledge_route
        decisions=[knowledge_route.route('translate','mapping') for m in matches]
        decisions.extend(('skip','near_form') for hint in near)
        return dict(retrieval=knowledge_route.summary(decisions),unit=unit['id'],paragraph=at['paragraph'],chapter=chapter['title'],examples=examples,draft_examples=draft,near=near,
                    items=[dict(term=m['term'],claim=m['pin']['claim'],revision=m['pin']['knowledge'])
                           for m in matches],remote=remote)
