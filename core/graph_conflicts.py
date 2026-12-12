"""Defer conflicting forms and their dependents, never an unrelated graph."""
from term_forms import mappings

def filter_graph(graph,original_items,memories,terms):
    known={}
    for memory in memories:
        for entity in memory['graph']['entities']:
            known.setdefault(entity['canonical_source'],set()).add(entity['target'])
        for alias in memory['graph']['aliases']:
            known.setdefault(alias['source'],set()).add(alias['target'])
    human={}
    for term in terms:
        if term['kind']=='記憶':continue
        for source,target in mappings(term):human.setdefault(source,set()).add(target)
    known.update(human)
    held=[];blocked=set()
    def conflicting(source,target):
        return source in known and known[source]!={target}
    for item in original_items:
        kind=item['kind'];value=item['value']
        if value not in graph.get(kind,[]):continue
        conflict=(kind=='entities' and conflicting(value['canonical_source'],value['target']) or
                  kind=='aliases' and conflicting(value['source'],value['target']))
        if conflict:
            held.append(item)
            if kind=='entities':blocked.add(value['id'])
    for item in original_items:
        kind=item['kind'];value=item['value']
        if value not in graph.get(kind,[]) or item in held:continue
        if kind=='aliases' and value['entity_id'] in blocked or kind=='relations' and (value['subject_id'] in blocked or value['object_id'] in blocked):held.append(item)
    result={kind:[value for value in values if not any(i['kind']==kind and i['value']==value for i in held)] for kind,values in graph.items()}
    return result,held
