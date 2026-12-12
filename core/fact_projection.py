"""Dependency-closed fact views for individual audit and recheck windows."""
from fact_refs import alias_claim
import copy
from input_integrity import InputBlocked
from store import dumps

def project(facts,items,entities,source_ranges=None):
    claims={c['id']:c for c in facts['claims']};evidence={e['id']:e for e in facts['evidence']}
    catalog={e['id']:e for e in entities};dependencies=facts['entity_dependencies']
    wanted=set();people=set();targets={i['unit_id'] for i in items if i['kind']=='unit'}
    for item in items:
        kind=item['kind'];value=item.get('value',{})
        if kind=='claims':wanted.add(value['id'])
        elif kind=='entities':people.add(value['id'])
        elif kind=='aliases':
            people.add(value['entity_id']);wanted.add(alias_claim(facts,value))
        elif kind=='relations':
            people.update((value['subject_id'],value['object_id']))
            wanted.add(facts['relation_claims'].get(dumps([value['subject_id'],value['predicate'],value['object_id']])))
    # A translation check needs claims evidenced in its own units, including
    # their cross-unit identity proof, not every claim from the chapter.
    def relevant(ref):
        ev=evidence.get(ref,{})
        uid=ev.get('unit_id')
        if uid not in targets:return False
        if not source_ranges or uid not in source_ranges:return True
        start,end=source_ranges[uid]
        return 'start_cp' not in ev or 'end_cp' not in ev or ev['start_cp']<end and ev['end_cp']>start
    for claim in claims.values():
        if any(relevant(ref) for ref in claim['evidence_refs']):wanted.add(claim['id'])
    while True:
        before=(set(wanted),set(people))
        if not wanted<=claims.keys():raise InputBlocked('必要事實依賴缺漏，不能縮小核對上下文')
        for key in wanted:
            people.update(claims[key][field] for field in ('subject','object') if claims[key][field] in dependencies or claims[key][field] in catalog)
        if not people<=catalog.keys() or not people<=dependencies.keys():raise InputBlocked('必要人物定義或身分依賴缺漏，不能省略')
        for key in people:wanted.update(dependencies[key])
        if before==(wanted,people):break
    refs={ref for key in wanted for ref in claims[key]['evidence_refs']}
    if not refs<=evidence.keys():raise InputBlocked('必要原文證據缺漏，不能省略')
    aliases={k:v for k,v in facts['alias_claims'].items() if v in wanted}
    relations={k:v for k,v in facts['relation_claims'].items() if v in wanted}
    summaries=[s for s in facts['summary_sentences'] if set(s['claim_refs'])<=wanted]
    result={'version':facts['version'],'claims':[c for c in facts['claims'] if c['id'] in wanted],
        'evidence':[e for e in facts['evidence'] if e['id'] in refs],'summary_sentences':summaries,
        'entity_dependencies':{k:v for k,v in dependencies.items() if k in people},
        'alias_claims':aliases,'relation_claims':relations,
        'alias_dependencies':[c for c in facts['alias_dependencies'] if c in wanted],
        'relation_dependencies':[c for c in facts['relation_dependencies'] if c in wanted],
        'projection':{'version':'fact_projection.v1','coverage':'只供本次 check_items 核對；省略項仍由其他窗口處理，非已通過。',
            'included_claims':len(wanted),'omitted_claims':len(claims)-len(wanted),
            'omitted_summary_sentences':len(facts['summary_sentences'])-len(summaries)}}
    if 'alias_bindings' in facts:result['alias_bindings']=[r for r in facts['alias_bindings'] if r['claim_ref'] in wanted]
    return copy.deepcopy(result),[copy.deepcopy(e) for e in entities if e['id'] in people]
