"""Fact-dependent summaries; rejection atomically removes active derivatives."""
from fact_refs import alias_claim
import json
from store import dumps

def setup(store):
    store.db.execute('CREATE TABLE IF NOT EXISTS fact_memories(review TEXT PRIMARY KEY,book TEXT,data TEXT,approved TEXT,active TEXT)')

def save(store,review,book,data):
    setup(store)
    store.db.execute('INSERT INTO fact_memories VALUES(?,?,?,\'[]\',\'[]\')',(review,book,dumps(data)))

def activate(store,review,approved):
    setup(store)
    row=store.db.execute('SELECT data FROM fact_memories WHERE review=?',(review,)).fetchone()
    if not row:return
    data=json.loads(row[0]);valid={c['id'] for c in data['claims'] if c['id'] in approved and c['certainty']!='hypothesis'}
    dependencies=data.get('entity_dependencies',{})
    while True:
        unavailable={eid for eid,refs in dependencies.items() if not set(refs)<=valid}
        revised={c['id'] for c in data['claims'] if c['id'] in valid and not any(c[k] in unavailable for k in ('subject','object'))}
        if revised==valid:break
        valid=revised
    active=[s for s in data['summary_sentences'] if set(s['claim_refs'])<=valid]
    store.db.execute('UPDATE fact_memories SET approved=?,active=? WHERE review=?',(dumps(sorted(valid)),dumps(active),review))

def reject(store,review,ids):
    setup(store)
    row=store.db.execute('SELECT approved FROM fact_memories WHERE review=?',(review,)).fetchone()
    if row:activate(store,review,set(json.loads(row[0]))-set(ids))

def active(store,review):
    setup(store)
    row=store.db.execute('SELECT data,approved,active FROM fact_memories WHERE review=?',(review,)).fetchone()
    if not row:return None
    data=json.loads(row[0]);approved=set(json.loads(row[1]));claims=[c for c in data['claims'] if c['id'] in approved]
    evidence={r for c in claims for r in c['evidence_refs']}
    return {'claims':claims,'summary_sentences':json.loads(row[2]),'evidence':[e for e in data['evidence'] if e['id'] in evidence]}

def project_graph(store,review,graph):
    """Revalidate saved graph against current fact decisions at every read."""
    import copy
    setup(store)
    row=store.db.execute('SELECT data,approved FROM fact_memories WHERE review=?',(review,)).fetchone()
    if not row:return graph
    result=copy.deepcopy(graph);approved=set(json.loads(row[1]))
    result['claims']=[c for c in result.get('claims',[]) if c['id'] in approved]
    restrict(result,json.loads(row[0]))
    return result

def dependencies(facts,items):
    result=set()
    for item in items:
        value=item['value'];kind=item['kind']
        if kind=='claims':result.add(value['id'])
        elif kind=='entities':result.update(facts['entity_dependencies'].get(value['id'],[]))
        elif kind=='aliases':result.add(alias_claim(facts,value))
        elif kind=='relations':result.add(facts['relation_claims'].get(dumps([value['subject_id'],value['predicate'],value['object_id']])))
    result.discard(None)
    return result

def restrict(graph,facts,held=()):
    """Remove dependent descriptions/forms when their facts did not pass."""
    valid={c['id'] for c in graph.get('claims',[]) if c['certainty']!='hypothesis'}-dependencies(facts,held)
    all_entities=set(facts['entity_dependencies'])
    while True:
        graph['entities']=[e for e in graph['entities'] if set(facts['entity_dependencies'][e['id']])<=valid]
        entities={e['id'] for e in graph['entities']}
        revised={c['id'] for c in graph.get('claims',[]) if c['id'] in valid and not any(c[k] in all_entities-entities for k in ('subject','object'))}
        if revised==valid:break
        valid=revised
    graph['claims']=[c for c in graph.get('claims',[]) if c['id'] in valid]
    # Correspondence is by the original normalized rows, not their filtered indices.
    graph['aliases']=[a for a in graph['aliases'] if a['entity_id'] in entities and alias_claim(facts,a) in valid]
    graph['relations']=[r for r in graph['relations'] if r['subject_id'] in entities and r['object_id'] in entities and facts['relation_claims'].get(dumps([r['subject_id'],r['predicate'],r['object_id']])) in valid]
    return valid
