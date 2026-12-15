"""Bounded, explicitly partial model context; internal conflict checks stay full."""
from store import dumps
import copy,json,re

def relevant_view(store,item,source):
    """Project only with saved dependency proofs and currently active facts."""
    if not item.get('review_id') or not item.get('facts'):return item
    graph=item['graph']
    people={e['id'] for e in graph.get('entities',[]) if e['canonical_source'] and e['canonical_source'] in source}
    people.update(a['entity_id'] for a in graph.get('aliases',[]) if a['source'] and a['source'] in source)
    if not people:return item
    row=store.db.execute('SELECT data FROM fact_memories WHERE review=?',(item['review_id'],)).fetchone()
    if not row:return item
    from book_pipeline import items
    import fact_projection,fact_memory
    facts=json.loads(row[0]);facts.update(copy.deepcopy(item['facts']))
    selected=[i for i in items(graph) if
              i['kind']=='entities' and i['value']['id'] in people or
              i['kind']=='aliases' and i['value']['entity_id'] in people and i['value']['source'] in source or
              i['kind']=='relations' and (i['value']['subject_id'] in people or i['value']['object_id'] in people) or
              i['kind']=='claims' and (i['value']['subject'] in people or i['value']['object'] in people)]
    projected,entities=fact_projection.project(facts,selected,graph['entities'])
    projected['projection']['coverage']='本次原文相關人物與必要依賴的背景投影；未選入項目不代表不存在或未核准。'
    subset=copy.deepcopy(graph);subset['entities']=entities;subset['claims']=projected['claims']
    fact_memory.restrict(subset,projected)
    return dict(item,graph=subset,facts=projected)

from knowledge_route import size
import memory_events, memory_wire
from review_context import digest


def people_in(graph,text):
    people={e['id'] for e in graph.get('entities',[]) if e.get('canonical_source') and e['canonical_source'] in text}
    people.update(a['entity_id'] for a in graph.get('aliases',[]) if a.get('source') and a['source'] in text)
    return people


def _groups(item, text, prior):
    """One edge only. Keep both directions and conflicting assertions together."""
    graph=item['graph']
    direct=people_in(graph,text)
    hits=direct|people_in(graph,prior)
    if not hits:
        return
    entities={e['id']:e for e in graph['entities']}
    edges={}
    facts=item.get('facts') or {}
    rich='entity_dependencies' in facts
    if rich:
        quotes={e['id']:e['quote'] for e in facts['evidence']}
        for c in facts['claims']:
            pair={c['subject'],c['object']}&entities.keys()
            if pair & hits:
                # Non-person objects distinguish separate events involving one
                # person. A negation about the same object stays with its claim.
                topic='' if len(pair)>1 else next((c[k] for k in ('object','subject')
                                                   if c[k] not in entities),'')
                edges.setdefault((tuple(sorted(pair)),topic),[]).append(c)
    elif not facts and not graph.get('claims'):
        for r in graph.get('relations',[]):
            pair={r['subject_id'],r['object_id']}
            if pair & hits and pair<=entities.keys():
                edges.setdefault((tuple(sorted(pair)),''),[]).append(r)
    if not edges:
        if not rich and not facts and not graph.get('claims') and not graph.get('relations'):
            subset=dict(graph,entities=[e for e in graph['entities'] if e['id'] in hits],
                        aliases=[a for a in graph.get('aliases',[]) if a['entity_id'] in hits])
            yield (len(direct),0),dict(item,graph=subset)
            return
        if not rich and not facts and not graph.get('claims') and graph.get('relations'):
            # An unsupported legacy assertion must never be promoted.
            return
        yield (len(direct),0),item
        return
    for (pair,topic),rows in sorted(edges.items()):
        ids=set(pair)
        subset=dict(entities=[entities[k] for k in pair],aliases=[
            a for a in graph.get('aliases',[]) if a['entity_id'] in ids and
            a['source'] and (a['source'] in text or a['source'] in prior)],relations=[])
        if rich:
            import fact_projection,fact_memory
            selected=[dict(kind='claims',value=c) for c in rows]
            selected.extend(dict(kind='aliases',value=a) for a in subset['aliases'])
            proof,persons=fact_projection.project(facts,selected,graph['entities'])
            proof['projection']['coverage']='只含此組主張及必要依據，其他事件未知。'
            subset.update(entities=persons,claims=proof['claims'],relations=graph.get('relations',[]))
            fact_memory.restrict(subset,proof)
            packet=dict(item,graph=subset,facts=proof)
        else:
            if not all((r.get('evidence') or {}).get('quote') and r['evidence'].get('unit_id') for r in rows):
                continue
            subset['relations']=sorted(rows,key=dumps)
            packet=dict(item,graph=subset)
        # Prefer two explicit endpoints, then exact event cues over generic links.
        cues=sum(bool(r.get(k)) and r[k] in text for r in rows for k in ('predicate','relation','statement'))
        if topic and topic in text:
            cues+=1
        # A differently worded event may still have an exact place or object
        # in its source quote. A shared name alone cannot distinguish events.
        mentions=[entities[k]['canonical_source'] for k in pair]
        hints=[quotes[ref] for row in rows for ref in row['evidence_refs']] if rich else [
            r['evidence']['quote'] for r in rows]
        for quote in hints:
            for name in mentions:
                if name:
                    quote=quote.replace(name,' ')
            if any(run[i:i+2] in text for run in re.findall(r'[一-龯ァ-ヺーA-Za-z0-9]{2,}',quote)
                   for i in range(len(run)-1)):
                cues+=1
                break
        yield (len(ids&direct),cues),packet


def proof_id(item):
    return '@proof:'+digest(item)


def grams(text):
    return [run[i:i+2] for run in re.findall(r'[一-龯ァ-ヺーA-Za-z0-9]{2,}',text)
            for i in range(len(run)-1)]


def event_terms(packet):
    """Only quotes in this projected proof. Do not score the person's own name."""
    graph=packet['graph']
    names={e['canonical_source'] for e in graph['entities'] if e.get('canonical_source')}
    names.update(a['source'] for a in graph.get('aliases',[]) if a.get('source'))
    facts=packet.get('facts',{})
    evidence=facts.get('evidence') or [r.get('evidence',{}) for r in graph.get('relations',[])]
    text=' '.join(e.get('quote','') for e in evidence)
    for name in sorted(names,key=lambda n:(-len(n),n)):
        text=text.replace(name,' ')
    return grams(text)


def shared_cues(query,documents):
    return [len(query.intersection(doc)) for doc in documents]


def ranked_groups(memories,source,prior='',ranker=shared_cues):
    # Run only on the authorized, active projection. Never use corpus-wide counts.
    unique={}
    for item in memories:
        for (people,cues),packet in _groups(item,source,prior):
            key=proof_id(packet)
            unique[key]=(-people,-cues,item['chapter'],key,packet)
    pool=list(unique.values())
    bonus=ranker(set(grams(source)),[event_terms(p[-1]) for p in pool])
    return sorted(((a,b,-score,ch,key,packet) for (a,b,ch,key,packet),score in zip(pool,bonus,strict=True)),
                  key=lambda row:row[:5])


def select(memories,source,max_bytes=12000,*,prior='',index=None,ranker=shared_cues):
    candidates=ranked_groups(memories,source,prior,ranker)
    oversized=sum(size([item])>max_bytes for item in memories)
    chosen=[]
    offered=[]
    omitted=0
    used=2
    both=any(c[0]<=-2 for c in candidates)
    for endpoints,cues,_,_,key,packet in candidates:
        cost=size(packet)+int(bool(chosen))
        if used+cost<=max_bytes and not (both and endpoints==-1 and not cues and 'facts' not in packet):
            chosen.append(packet)
            used+=cost
        else:
            omitted+=1
            if len(offered)<8:
                if index is not None:
                    index[key]=packet
                offered.append(memory_events.summary(packet,key,omitted))
    count=len({m['chapter'] for m in chosen})
    tied=len(candidates)>1 and candidates[0][:3]==candidates[1][:3]
    delivered=memory_wire.compact(chosen)
    return chosen,{'wire':memory_wire.FORMAT,'event_lookup':memory_events.VERSION,'ambiguous_top':tied,'version':'memory_selection.v2','total_chapters':len(memories),'included_chapters':count,
        'omitted_chapters':len(memories)-count,'oversized_chapters':oversized,'budget_bytes':max_bytes,
        'included_bytes':size(delivered),'unshared_bytes':size(chosen),'omitted_groups':omitted,'proof_queries':offered,
        'coverage':('多組線索同分，排序不能認定人物或事件。' if tied else '')+'只選入相關背景。未選入不代表不存在。必要依據缺漏請依 proof_queries 補讀，仍不全時保留待確認。'}

def attach(store,bid,snapshot):
    from book_pipeline import memory
    source_ids=({u['unit_id'] for c in snapshot['draft_chapters'] for u in c['units']}
                if snapshot.get('mode')=='combined' else None)
    source='\n'.join(s['text'] for key,s in snapshot.get('_sources',{}).items()
                     if source_ids is None or key in source_ids) or snapshot.get('source_text','')
    import context_access
    access=context_access.scope(store,bid,context_access.chapters(snapshot))
    memories=memory(store,bid,access=access)
    context_access.require(access,memories)
    import memory_pages
    snapshot['_book']=bid
    snapshot['_memory_catalog']=memory_pages.pin(store,bid,memories,access=access)
    # Include explicitly permitted read-only predecessors in the host search
    # pool. The model still receives only a same-scene view from project().
    prior='\n'.join(u.get('source_text','') for c in snapshot.get('readonly_context',[]) for u in c['units'])
    scan=source+'\n'+prior
    views=[relevant_view(store,item,scan) for item in memories]
    snapshot['_knowledge_pool']={'machine':[v for v in views if people_in(v['graph'],scan)],
                                'human':snapshot.get('human_checked_context',{})}
    index={}
    chosen,coverage=select(views,source,index=index)
    if index:
        snapshot['_proof_index']=index
    else:
        snapshot.pop('_proof_index',None)
    coverage['projected_chapters']=sum(view is not original for view,original in zip(views,memories))
    coverage['lookup_instruction']=memory_events.GUIDE
    snapshot['machine_reviewed_context']=chosen
    snapshot['machine_context_coverage']=coverage


def reload_pool(store,packet):
    """Retry a failed leaf against its frozen catalog, not its truncated list."""
    if not packet.get('_memory_catalog'):
        return
    import memory_pages
    _,entries=memory_pages.catalog(store,packet)
    text='\\n'.join(r['text'] for r in packet['_sources'].values())
    packet['_knowledge_pool']=dict(machine=[relevant_view(store,row,text) for row in entries],
                                  human=packet.get('human_checked_context',{}))
