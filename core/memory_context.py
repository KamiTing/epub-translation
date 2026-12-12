"""Bounded, explicitly partial model context; internal conflict checks stay full."""
from store import dumps
import copy,json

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

def select(memories,source,max_bytes=12000):
    def relevance(item):
        graph=item['graph']
        names={e['canonical_source'] for e in graph.get('entities',[])}|{a['source'] for a in graph.get('aliases',[])}
        return sum(bool(name) and name in source for name in names)
    ranked=sorted(enumerate(memories),key=lambda pair:(-relevance(pair[1]),pair[0]))
    chosen=[];oversized=0
    for _,item in ranked:
        if len(dumps([item]).encode('utf-8'))>max_bytes:oversized+=1;continue
        if not relevance(item):continue
        if len(dumps(chosen+[item]).encode('utf-8'))<=max_bytes:chosen.append(item)
    return chosen,{'version':'memory_selection.v1','total_chapters':len(memories),'included_chapters':len(chosen),
        'omitted_chapters':len(memories)-len(chosen),'oversized_chapters':oversized,'budget_bytes':max_bytes,
        'included_bytes':len(dumps(chosen).encode('utf-8')),
        'coverage':'只選入相關背景；不是全書完整記憶。未選入不代表沒有該人物或關係，不得據此猜測或否定。必要依據缺漏時回報待確認。'}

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
    views=[relevant_view(store,item,source) for item in memories]
    chosen,coverage=select(views,source)
    coverage['projected_chapters']=sum(view is not original for view,original in zip(views,memories))
    coverage['lookup_instruction']='需要其他背景時，MCP 用 epub_review_memory(request_id,query,offset=0)；相容 API 回覆 {"need_memory":{"query":"原表記","offset":0}}。依 next_offset 讀完同一查詢所有頁面；無結果不能當作原文沒有該事實。'
    snapshot['machine_reviewed_context']=chosen
    snapshot['machine_context_coverage']=coverage
