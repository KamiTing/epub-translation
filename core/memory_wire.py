"""Window-local evidence sharing. The host retains the original proof packets."""
from collections import Counter
from copy import deepcopy
from knowledge_route import size
from review_context import canonical
from input_integrity import InputBlocked

FORMAT='shared_evidence.v1'
TABLES={'graph':('entities','aliases','relations','claims'),
        'facts':('claims','evidence','summary_sentences','alias_bindings')}


def _cells(groups):
    for row in groups:
        # A chapter number, entity name, or identical quote cannot identify a source.
        if not row.get('review_id') or (row.get('facts') or {}).get('version')!='facts.v3':
            continue
        origin=canonical({k:v for k,v in row.items() if k not in ('graph','facts')})
        for section,keys in TABLES.items():
            for key in keys:
                values=row.get(section,{}).get(key)
                if isinstance(values,list):
                    for n,item in enumerate(values):
                        yield origin,key,values,n,item


def compact(groups):
    """Intern only byte-equivalent records in one revision and one authorized window."""
    if not any(g.get('review_id') and (g.get('facts') or {}).get('version')=='facts.v3' for g in groups):
        return groups
    rows=deepcopy(groups)
    locations=list(_cells(rows))
    keys=[(origin,kind,canonical(item)) for origin,kind,_,_,item in locations]
    counts=Counter(keys)
    pool={}
    seen={}
    for key,(_,kind,values,n,item) in zip(keys,locations,strict=True):
        if counts[key]<2:
            continue
        if key not in seen:
            ref=kind[0]+str(len(pool)+1)
            seen[key]=ref
            pool[ref]=item
        values[n]={'$ref':seen[key]}
    if not pool:
        return groups
    packet=dict(format=FORMAT,shared=pool,groups=rows,
                guide='各組的 $ref 指向本窗 shared 中同鍵的完整紀錄。各組仍依原章與來源判讀，禁止跨組推定身分。')
    return packet if size(packet)<size(groups) else groups


def restore(packet):
    if isinstance(packet,list):
        return packet
    if packet.get('format')!=FORMAT:
        raise InputBlocked('共用證據版本不符')
    groups=deepcopy(packet['groups'])
    for _,_,values,n,item in _cells(groups):
        if isinstance(item,dict) and set(item)=={'$ref'}:
            key=item['$ref']
            if key not in packet['shared']:
                raise InputBlocked('本窗缺少引用的完整證據')
            values[n]=deepcopy(packet['shared'][key])
    return groups


def present(view):
    """Applied after role filtering, shared by the two renderers and sizing."""
    if view.get('machine_context_coverage',{}).get('wire')!=FORMAT:
        return view
    groups=view.get('machine_reviewed_context')
    if not isinstance(groups,list) or not groups:
        return view
    return dict(view,machine_reviewed_context=compact(groups))
