"""Compare semantic glossary input, not unrelated rows or storage revisions."""
import copy,json
from term_forms import sources

def projection(terms,texts):
    result=[]
    for term in terms:
        # Unknown legacy shapes remain dependencies rather than being discarded.
        known=term.get('kind') in ('人物','術語','記憶') and isinstance(term.get('source'),str)
        relevant=not known or term['kind']=='記憶' or any(s and s in text for s in sources(term) for text in texts)
        if not relevant:continue
        value={k:copy.deepcopy(v) for k,v in term.items() if k not in ('id','book','version')}
        for field in ('aliases','name_forms'):
            if field in value:value[field]=sorted(value[field],key=lambda item:json.dumps(item,ensure_ascii=False,sort_keys=True))
        result.append(value)
    return sorted(result,key=lambda item:json.dumps(item,ensure_ascii=False,sort_keys=True))

def matches(snapshot,current):
    old=snapshot.get('_glossary')
    if not isinstance(old,list) or not isinstance(current,list):return old==current
    sources=snapshot.get('_sources')
    if not sources:return old==current
    texts=[row['text'] for row in sources.values()]
    return projection(old,texts)==projection(current,texts)

def matches_unit(snapshot,current,unit_id):
    """Eligibility of the unit's checked translation. Chapter claims keep full scope."""
    source=snapshot.get('_sources',{}).get(unit_id)
    if not source:return matches(snapshot,current)
    return matches({'_sources':{unit_id:source},'_glossary':snapshot.get('_glossary')},current)
