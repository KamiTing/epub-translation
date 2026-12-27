"""Versioned scope declarations and spoiler boundaries shared by local reference consumers."""
from contextvars import ContextVar
from functools import wraps
import json
import time

import context_positions as positions
import formatter
import manuscript
import series_source
import source_catalog as catalog
import volume_plan
from series_workshop import check_fields, identifier
from store import Conflict, dumps, uid

REF = ('source','revision','area')
WORK = ('book','version')
TEXT_ROLES = ('reference','original')


def _chapter(items,section):
    for row in items:
        if row['id']==section:
            return row
    raise Conflict('所選章節不在授權範圍內')


def _target(store,series,ref):
    item = catalog.work(store,series,ref.get('book'))
    if item['version']!=ref.get('version'):
        raise Conflict('目標版本、分卷或整理設定已變更，請重新核對')
    return item


_reads=ContextVar('reference_reads',default=None)


def read_scope(fn):
    """Share verified chapter views only while reading one SQLite snapshot.

    No cross-request cache. Dispatch, later lookups and adoption each enter
    afresh. Permission checks, quote spans and destinations are never memoized.
    """
    @wraps(fn)
    def read(store,*args,**kwargs):
        active=_reads.get()
        if active and active[0] is store and store.db.in_transaction:
            return fn(store,*args,**kwargs)
        from progress_cache import snapshot
        with snapshot(store):
            token=_reads.set((store,{}))
            try:
                return fn(store,*args,**kwargs)
            finally:
                _reads.reset(token)
    return read


def _views(fields):
    def wrap(fn):
        @wraps(fn)
        def resolve(store,series,ref):
            active=_reads.get()
            if not active or active[0] is not store or not store.db.in_transaction:
                return fn(store,series,ref)
            cache=active[1]
            key=(fn,store.db.total_changes,series,dumps([ref.get(k) for k in (*fields,'section')]))
            if key not in cache:
                result=fn(store,series,ref)
                if len(cache)>=8:
                    cache.pop(next(iter(cache)))
                cache[key]=result
            return cache[key]
        return resolve
    return wrap


@_views(REF)
def _source_blocks(store,series,ref):
    record,area = catalog.pinned(store,series,ref)
    if area['role'] not in TEXT_ROLES or not area['read']:
        raise Conflict('此範圍未允許本機讀取參考文字')
    section = _chapter(catalog.scope(record,area),ref.get('section'))
    if section['placeholder'] or section['role'] in ('illustration','contents','publication'):
        raise Conflict('此節不提供文字證據')
    path,scan,settings = catalog.files(store,record)
    if not path.is_file() or manuscript.checksum(path)!=scan['original_sha256']:
        raise Conflict('原書快照已變更，無法核對證據')
    txt=scan['source_format']=='txt'
    raw=path.read_bytes() if txt else None
    ch=_chapter(scan['chapters'],section['id'])
    hidden,omitted=formatter.effective(scan,settings)
    if ch['document'] in hidden:
        raise Conflict('來源章節已排除')
    result=[]
    with manuscript.open_book(path,scan) as db:
        body=manuscript.body_for(db,ch['path'])
        nodes=list(body.iter())
        cuts,blanks=formatter.plan_document(scan,settings,body,ch['path'])
        rows=list(db.execute("SELECT * FROM blocks WHERE section=? ORDER BY node",(section['id'],)))
        for r in rows:
            if r['kind']=='blank':
                continue
            node = r['node']
            if node in blanks or node in omitted.get(ch['document'],()):
                continue
            original=r['text']
            if positions.sha(original)!=r['text_hash'] or series_source.text(nodes[node])!=original:
                raise Conflict('來源段落已變更')
            a,b=cuts.get(node,(0,len(original)))
            text=original[a:b]
            if not text.strip():
                continue
            origin=json.loads(r['origin'])
            runs,marks,byte_positions=[],[],()
            if txt:
                byte_positions=positions.byte_map(original,origin,raw,positions.txt_codec(scan,raw))[a:b+1]
            else:
                runs,marks=positions.node_map(nodes[node])
            version=scan['original_sha256']
            key=series_source.stable('position-v1',version,section['id'],r['id'])
            result.append(positions.Block(key,r['id'],version,section['id'],r['kind'],text,origin,
                          runs,marks,byte_positions,tuple(range(len(text)+1)),'',len(result),'readonly',
                          None,None,(),'unavailable',False,False,origin_start=a))
        import reference_boundaries
        reference_boundaries.annotate(result,rows,None if txt else nodes)
    return record,area,result


@_views(WORK)
def _work_blocks(store,series,ref):
    target=_target(store,series,ref)
    section=_chapter(target['sections'],ref.get('section'))
    _,_,blocks=positions.load(store,target['book'],section['number'],reference=True)
    return target,section,blocks


def paragraphs(store,series,body):
    """Read a bounded local page, with the same checks as the evidence resolver."""
    with store.lock:
        if 'book' in body:
            check_fields(body,(*WORK,'section','offset','focus'))
            _,_,blocks=_work_blocks(store,series,body)
        else:
            check_fields(body,(*REF,'section','offset','focus'))
            _,_,blocks=_source_blocks(store,series,body)
        start=catalog.number(body.get('offset',0),'段落位置',0,len(blocks))
        if 'focus' in body:
            block = next((b for b in blocks[start:start+40] if b.block==body['focus']),None)
            if block is None:
                raise Conflict('所選段落不在這一頁，請重新整理')
            return dict(id=block.block,text=block.text)
        return dict(total=len(blocks),offset=start,items=[
            dict(id=b.block,number=i+1,excerpt=b.text[:180],length=len(b.text),
                 eligible=b.locate(0,len(b.text))['evidence_eligible']) for i,b in enumerate(blocks[start:start+40],start)])


def _locate(blocks,ref,point):
    block=next((b for b in blocks if b.block==ref.get('block')),None)
    if block is None:
        raise Conflict('找不到指定的原文段落')
    if point:
        start=catalog.number(ref.get('offset'),'段內位置',0,len(block.text)-1)
        end=next(cp for cp in positions.cluster_edges(block.text) if cp>start)
    else:
        cp=ref.get('cp')
        if not isinstance(cp,list) or len(cp)!=2:
            raise ValueError('請指定證據的文字範圍')
        start,end=cp
        positions.check_range(len(block.text),start,end)
        if not block.text[start:end].strip():
            raise ValueError('空白不能作為證據')
    edges=set(positions.cluster_edges(block.text))
    if start not in edges or end not in edges:
        raise ValueError('請勿切開組合字元')
    return block,block.source_evidence(start,end)


def evidence(store,series,ref):
    check_fields(ref,(*REF,'section','block','cp'))
    record,area,blocks=_source_blocks(store,series,ref)
    block,location=_locate(blocks,ref,False)
    return dict(**ref,series=series,asset=record['asset'],edition=record['edition'],
                volume=area['volume'],kind=area['kind'],language=area['language'],
                paragraph=block.ordinal+1,location=location)


def point(store,series,ref,*,until=False):
    check_fields(ref,(*WORK,'section','block','offset'))
    target,section,blocks=_work_blocks(store,series,ref)
    # positions.load already validates the original TXT. EPUB lookup normally
    # uses only the TWBook, so also verify the backing EPUB before approving it.
    current=manuscript.current(store,target['book'])
    if current and current[0]['source_format']=='epub':
        scan=current[0]
        path=manuscript.original_path(store,target['book'],scan)
        if not path.is_file() or manuscript.checksum(path)!=scan['original_sha256']:
            raise Conflict('目標原書已變更，請重新核對位置')
    # Authorizing the final paragraph needs a boundary *after* its final
    # grapheme. It is never a valid start, lookup point or piece of evidence.
    edge=next((b for b in blocks if b.block==ref.get('block')),None) if until else None
    at_end=bool(edge and edge.text and type(ref.get('offset')) is int and ref['offset']==len(edge.text))
    probe=dict(ref,offset=list(positions.cluster_edges(edge.text))[-2]) if at_end else ref
    block,location=_locate(blocks,probe,True)
    ordinal=next(i for i,b in enumerate(blocks) if b.block==block.block)
    return dict(**ref,series=series,edition=target['edition'],volume=target['volume'],kind=target['kind'],
                volume_id=section['volume_id'],paragraph=ordinal+1,location=location,
                order=[section['number'],ordinal,ref['offset']],**({'after_paragraph':True} if at_end else {}))


def _rule(store,series,body):
    ident=body.get('id')
    if ident is None and 'revision' not in body:
        return uid(),1
    row=store.db.execute('SELECT revision,active FROM series_source_rules WHERE series=? AND id=? ORDER BY revision DESC LIMIT 1',
                         (series,identifier(ident,'規則'))).fetchone()
    if not row or not row['active'] or row['revision']!=catalog.number(body.get('revision'),'規則修訂',1,10**9):
        raise Conflict('對照範圍或揭露設定已變更，請重新整理')
    return ident,row['revision']+1


def _save(store,series,body,kind,data):
    ident,revision=_rule(store,series,body)
    left,right=data['origin'],data['target']
    if right.get('book'):
        record=store.db.execute('SELECT revision FROM volume_plans WHERE book=?',(right['book'],)).fetchone()
        data['volume_revision']=record[0] if record else 0
    if revision>1:
        old=store.db.execute('SELECT kind,source FROM series_source_rules WHERE series=? AND id=? AND revision=?',
                             (series,ident,revision-1)).fetchone()
        if old['kind']!=kind or old['source']!=left['source']:
            raise Conflict('不能將原規則移到其他來源')
    store.db.execute('INSERT INTO series_source_rules VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
       (series,ident,revision,left['source'],left['revision'],kind,1,right.get('book'),
        right.get('source'),right.get('revision'),dumps(data),time.time()))
    return dict(id=ident,revision=revision)


def _range(store,series,ref,*,target=False):
    if not isinstance(ref,dict):
        raise ValueError('缺少配對範圍')
    if target and 'book' in ref:
        check_fields(ref,(*WORK,'first','last'))
        item=_target(store,series,ref)
        rows=item['sections']
        lang=item['language']
    else:
        check_fields(ref,(*REF,'first','last'))
        source,area=catalog.pinned(store,series,ref)
        if area['role'] not in TEXT_ROLES+('body',):
            raise ValueError('圖片不能建立文字配對')
        rows=catalog.scope(source,area)
        lang=area['language']
    chosen=catalog.interval(rows,ref.get('first'),ref.get('last'))
    if not any(not row.get('placeholder') and row.get('blocks',1)>0 and
               row.get('role') not in ('contents','publication','illustration') for row in chosen):
        raise ValueError('配對範圍缺少可用文字')
    return dict(**ref,language=lang,chapters=len(chosen),whole=len(chosen)==len(rows),
                first_title=chosen[0]['title'],last_title=chosen[-1]['title'])


def pair(store,series,body):
    """Declared coverage only. Never create an aligned example from order or labels."""
    check_fields(body,('id','revision','origin','target'))
    left=_range(store,series,body.get('origin'))
    right=_range(store,series,body.get('target'),target=True)
    if left['source']==right.get('source') and left['area']==right.get('area'):
        raise ValueError('請選擇兩份不同的範圍')
    if right.get('book') and store.db.execute('SELECT 1 FROM series_body_publications WHERE series=? AND book=? AND source=? AND area=?',
                                             (series,right['book'],left['source'],left['area'])).fetchone():
        raise ValueError('不能與自己建立的同一份正文配對')
    if 'zh-Hant' not in (left['language'],right['language']):
        raise ValueError('請選一份繁中對照本')
    languages={left['language'],right['language']}
    direction='ja-zh' if 'ja' in languages else 'zh-zh' if languages<=set(catalog.LANG[1:]) else 'unknown'
    return _save(store,series,body,'pair',dict(origin=left,target=right,direction=direction,
                  coverage='full' if left['whole'] and right['whole'] else 'partial',aligned=False))


def disclose(store,series,body,*,lookup_only=False):
    """An explicit reader boundary independent of pair coverage or publication order."""
    check_fields(body,('id','revision','origin','target','until','mode','confirmed'))
    mode=body.get('mode')
    if mode not in ('mapping','window','term') or body.get('confirmed') is not True:
        raise ValueError('請明確核准揭露位置或非劇情用語範圍')
    origin=evidence(store,series,body.get('origin'))
    _,area=catalog.pinned(store,series,origin)
    if not area['trusted']:
        raise Conflict('請先核對並信任此來源範圍')
    target=point(store,series,body.get('target'))
    end=point(store,series,body['until'],until=True) if body.get('until') is not None else None
    if end and (target['book']!=end['book'] or target['version']!=end['version'] or end['order']<=target['order']):
        raise ValueError('可見終點必須在同一工作內且晚於起點')
    if mode=='window' and not end:
        raise ValueError('人工適用範圍需要指定終點')
    rule=dict(origin=origin,target=target,until=end,mode=mode)
    if lookup_only:
        rule['lookup_only']=True
    return _save(store,series,body,'disclosure',rule)


def withdraw(store,series,body):
    check_fields(body,('id','revision'))
    ident,rev=_rule(store,series,body)
    store.db.execute('''INSERT INTO series_source_rules
        SELECT series,id,?,source,source_revision,kind,0,book,other_source,other_revision,data,?
        FROM series_source_rules WHERE series=? AND id=? AND revision=?''',
        (rev,time.time(),series,ident,rev-1))
    return dict(id=ident,revision=rev)


def list_rules(store,series,records,works):
    sources={r['source']:r for r in records}
    targets={b['book']:b for b in works}
    result=[]
    for row in store.rows('''SELECT r.* FROM series_source_rules r WHERE series=? AND active=1 AND
        NOT EXISTS(SELECT 1 FROM series_source_rules t WHERE t.series=r.series AND t.id=r.id AND t.revision>r.revision)
        ORDER BY r.created DESC''',(series,)):
        info=json.loads(row['data'])
        origin,target=info['origin'],info['target']
        valid=all(sources.get(r.get('source'),{}).get('enabled') and
                  sources[r['source']]['revision']==r['revision'] for r in (origin,target) if 'source' in r)
        if row['book']:
            work=targets.get(row['book'],{})
            valid=valid and work.get('version')==target['version']
            moved=volume_plan.changed_sections(store,row['book'],info.pop('volume_revision',0))
            if valid and moved:
                sections=[s['id'] for s in work['sections']]
                affected=volume_plan.affected(info,sections,moved)
                if affected:
                    info['moved_sections']=sorted(affected)
                    # A moved start/end affects the entire rule. Otherwise only
                    # the changed destination is excluded, exactly as in check().
                    valid=('section' in target and target['section'] not in moved
                           and (info.get('until') or {}).get('section') not in moved)
        for ref in (origin,target,info.get('until')):
            if ref is not None:
                ref.pop('location',None)
        result.append(dict(id=row['id'],revision=row['revision'],kind=row['kind'],valid=bool(valid),**info))
    return result

def _pick(row,keys):
    return {k:row[k] for k in keys}


def check(store,series,body):
    """Fail closed for unconfirmed, stale, late or out-of-scope evidence.

    This is a policy preview, not a model grant. Consumers must verify
    the same revision again on dispatch, lookup and adoption of a late result.
    """
    check_fields(body,('id','revision','at','remote','usage'))
    with store.lock:
        identifier(series,'系列')
        remote=catalog.flag(body.get('remote',False))
        usage=body.get('usage','plot')
        if usage not in ('plot','term'):
            raise ValueError('引用用途無效')
        def verdict(reason,allowed=False):
            return dict(eligible=allowed,reason=reason,remote=remote,dispatched=False)
        row=store.db.execute('''SELECT * FROM series_source_rules WHERE series=? AND id=?
                               ORDER BY revision DESC LIMIT 1''',(series,identifier(body.get('id'),'規則'))).fetchone()
        if not row or row['kind']!='disclosure' or not row['active'] or row['revision']!=catalog.number(
                body.get('revision'),'規則修訂',1,10**9):
            return verdict('沒有有效的揭露核准，或設定已撤回')
        data=json.loads(row['data'])
        if (data['mode']=='term')!=(usage=='term'):
            return verdict('非劇情用語與劇情證據須分別核准')
        origin,target,end=data['origin'],data['target'],data['until']
        try:
            _,area=catalog.pinned(store,series,origin)
            if not (area['trusted'] and area['read'] and area['cite']):
                return verdict('尚未核准信任、讀取或引用')
            if remote and not area['send']:
                return verdict('未允許外送')
            if not isinstance(body.get('at'),dict) or body['at'].get('book')!=target['book']:
                return verdict('不在指定的目標工作')
            at=point(store,series,body['at'])
            # Compare positions inside one confirmed target, never across two books.
            if at['version']!=target['version']:
                return verdict('目標版本已變更')
            moved=volume_plan.changed_sections(store,target['book'],data.get('volume_revision',0))
            if moved and volume_plan.affected(data,[],moved,at=at['section']):
                return verdict('揭露起訖或本章已移卷，請重新核對這個位置')
            if at['order']<target['order']:
                return verdict('尚未到達可見起點')
            if end and at['order']>=end['order']:
                return verdict('超過核准的適用範圍')
            if evidence(store,series,_pick(origin,(*REF,'section','block','cp')))!=origin:
                return verdict('原書證據已變更')
            for bound,is_end in ((target,False),(end,True)):
                if bound and point(store,series,_pick(bound,(*WORK,'section','block','offset')),until=is_end)!=bound:
                    return verdict('目標位置已變更')
        except (ValueError,OSError) as exc:
            return verdict(str(exc) if isinstance(exc,ValueError) else '無法核對來源檔案')
        return verdict('位置和權限符合。另需核准的詞條與有效引用設定。',True)
