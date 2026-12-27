"""Source-grounded, chapter-scoped machine forms; no implicit global aliases."""
from fact_refs import alias_claim
import json,re
from review_context import digest
from store import dumps

def setup(store):
    store.db.execute('CREATE TABLE IF NOT EXISTS machine_name_rules(review TEXT,id TEXT,book TEXT,chapter INTEGER,source TEXT,data TEXT,PRIMARY KEY(review,id))')
    store.db.execute('CREATE INDEX IF NOT EXISTS machine_name_rules_scope ON machine_name_rules(book,chapter,source)')

def save(store,review,book,result,snapshot,origin=None):
    facts=result.get('fact_graph')
    if not facts:return
    setup(store);origin=origin or review
    claims={c['id']:c for c in facts['claims']};evidence={e['id']:e for e in facts['evidence']}
    graph=result['entity_graph'];people={e['id']:e for e in graph['entities'] if e['kind']=='person'}
    forms=[(e['id'],e['canonical_source'],e['target'],'public_name',facts['entity_dependencies'][e['id']],'entities') for e in people.values()]
    forms += [(a['entity_id'],a['source'],a['target'],a['form_type'],[alias_claim(facts,a)],'aliases') for a in graph['aliases'] if a['entity_id'] in people]
    for entity,source,target,kind,dependencies,graph_kind in forms:
        # Include identity dependencies, not only the alias's representative quote.
        dependencies=sorted(set(dependencies+facts['entity_dependencies'][entity]))
        refs=sorted({r for cid in dependencies for r in claims[cid]['evidence_refs']})
        spans=[]
        for ref in refs:
            ev=evidence[ref];unit=store.unit(ev['unit_id']);raw=snapshot['_sources'][ev['unit_id']]
            spans.append(dict(ev,chapter=unit['chapter'],ordinal=unit['ordinal'],source_sha256=raw['source_sha256'],view_sha256=digest(raw['text'])))
        if not spans:continue
        reveal=max(spans,key=lambda e:(e['ordinal'],e['end_cp']))
        # Current contract permits chapter scope only. Never infer cross-book or
        # cross-chapter applicability from co-occurrence or a familiar spelling.
        chapter=reveal['chapter']
        rule={'id':'machine-form:'+digest([origin,entity,source]),'entity_ref':'machine-entity:'+digest([origin,entity]),
              'local_entity':entity,'source':source,'target':target,'form_type':kind,
              'approval':'machine_checked','scope':{'chapter_from':chapter,'chapter_to':chapter},
              'revealed_at':{k:reveal[k] for k in ('unit_id','ordinal','end_cp')},
              'claim_refs':dependencies,'evidence':spans,'graph_kind':graph_kind}
        store.db.execute('INSERT INTO machine_name_rules VALUES(?,?,?,?,?,?)',(review,rule['id'],book,chapter,source,dumps(rule)))

def clone(store,original,review):
    setup(store)
    store.db.execute('INSERT INTO machine_name_rules SELECT ?,id,book,chapter,source,data FROM machine_name_rules WHERE review=?',(review,original))

def raw_boundary(unit,plain_cp):
    """Map a normalized end position to raw text without splitting tokens."""
    import understanding
    raw=unit['source_text'];cursor=0;visible=0
    for token in re.finditer(r'\[\[[a-f0-9]{8}:\d+\]\]',raw):
        if visible+token.start()-cursor>=plain_cp:return cursor+plain_cp-visible
        visible+=token.start()-cursor
        replacement=understanding.plain(dict(unit,source_text=token.group()))
        visible+=len(replacement);cursor=token.end()
        if visible>=plain_cp:return cursor
    return min(len(raw),cursor+plain_cp-visible)

def effective(store,book,units,*,matching_only=False):
    """Only the newest decision source can supply a rule; no rejected fallback."""
    if not matching_only:
        setup(store)
    chapters={u.get('chapter') for u in units};result=[]
    if None in chapters:
        units=[dict(u,chapter=store.unit(u['unit_id'])['chapter'],ordinal=store.unit(u['unit_id'])['ordinal']) for u in units]
        chapters={u['chapter'] for u in units}
    for chapter in chapters:
        selected=[u for u in units if u['chapter']==chapter];seen=set()
        rows=store.db.execute('SELECT n.review,n.data FROM machine_name_rules n JOIN chapter_reviews r ON r.id=n.review WHERE n.book=? AND n.chapter=? ORDER BY r.created DESC,r.rowid DESC',(book,chapter)).fetchall()
        identities={}
        for review,data in rows:
            item=json.loads(data)
            identities.setdefault((review,item['source']),set()).add(item['entity_ref'])
        for review,data in rows:
            rule=json.loads(data);source=rule['source']
            if source in seen:continue
            seen.add(source)
            # A chapter-wide spelling rule cannot resolve two distinct people.
            # Keep both records, but never choose the first row or an older rule.
            if len(identities[(review,source)])>1:continue
            if not any(source in u['source_text'] for u in selected):continue
            import fact_memory,reference_examples
            if not reference_examples.current_review(store,book,review,background=True):continue
            facts=fact_memory.active(store,review)
            if facts is None or not set(rule['claim_refs'])<={c['id'] for c in facts['claims']}:continue
            applied=store.db.execute('SELECT m.data FROM pipeline_chapters c JOIN pipeline_memory m ON m.run=c.run AND m.chapter=c.chapter WHERE c.review=? ORDER BY m.rowid DESC LIMIT 1',(review,)).fetchone()
            if not applied:continue
            graph=fact_memory.project_graph(store,review,json.loads(applied[0]))
            if rule['graph_kind']=='entities':approved=any(e['id']==rule['local_entity'] and e['target']==rule['target'] for e in graph['entities'])
            else:approved=any(a['entity_id']==rule['local_entity'] and a['source']==source and a['target']==rule['target'] for a in graph['aliases'])
            if not approved:continue
            valid=True
            for ev in rule['evidence']:
                current=store.unit(ev['unit_id'])
                # Review coordinates refer to the normalized source view, while
                # source_sha256 guards the underlying original EPUB unit.
                import understanding
                raw=understanding.plain(current)
                if current['book']!=book or current['source_sha256']!=ev['source_sha256'] or digest(raw)!=ev['view_sha256'] or raw[ev['start_cp']:ev['end_cp']]!=ev['quote']:
                    valid=False;break
            if not valid:continue
            eligible=[]
            for unit in selected:
                if matching_only and source not in unit['source_text']:continue
                ordinal=unit.get('ordinal')
                if ordinal is None:ordinal=store.unit(unit['unit_id'])['ordinal']
                if ordinal<rule['revealed_at']['ordinal']:continue
                minimum=0
                if ordinal==rule['revealed_at']['ordinal']:
                    current=store.unit(unit['unit_id']);normalized=understanding.plain(current)
                    if unit.get('_selected_blocks'):
                        from paragraph_drafts import project,block_id
                        blocks=unit['_selected_blocks']
                        partial=project(current,blocks)
                        if partial['source_text']!=unit['source_text']:continue
                        pos=offset=0
                        threshold=rule['revealed_at']['end_cp']
                        # The normalized view counts both surrounding LFs and
                        # the boundary marker. Older groups used only two LFs.
                        gap=2
                        if current.get('boundaries'):
                            separator='\n'+current['boundaries'][0]+'\n'
                            gap=len(understanding.plain(dict(current,source_text=separator)))
                        for part in current['parts']:
                            n=len(understanding.plain(part))
                            if block_id(part) in blocks:
                                offset+=min(n+gap,max(0,threshold-pos))
                            pos+=n+gap
                        minimum=raw_boundary(partial,offset)
                    elif unit['source_text']==normalized:minimum=rule['revealed_at']['end_cp']
                    elif unit['source_text']==current['source_text']:minimum=raw_boundary(current,rule['revealed_at']['end_cp'])
                    else:continue
                eligible.append({'unit_id':unit['unit_id'],'minimum_cp':minimum})
            if eligible:result.append(dict(rule,review_id=review,eligible_mentions=eligible))
    return result
