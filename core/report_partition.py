"""Partition synthesis reports without separating claims from their dependencies."""
from review_context import digest


def components(report):
    groups = ('entities', 'claims', 'evidence', 'aliases', 'relations', 'summary_sentences')
    nodes = [(group, i) for group in groups for i in range(len(report[group]))]
    parent = {key: key for key in nodes}
    identifiers = {row['id']: (group, i) for group in ('entities','claims','evidence','summary_sentences')
                   for i, row in enumerate(report[group])}

    def root(key):
        while key != parent[key]:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    for key in nodes:
        group, i = key
        row = report[group][i]
        refs = [*row.get('claim_refs', []), *row.get('evidence_refs', []), *row.get('counter_evidence_refs', [])]
        refs.extend(row.get(field) for field in ('subject', 'object', 'entity_id', 'subject_id',
                                                  'object_id', 'claim_ref', 'identity_claim_ref'))
        for ref in refs:
            if ref in identifiers:
                parent[root(identifiers[ref])] = root(key)

    partitions = {}
    for key in nodes:
        partitions.setdefault(root(key), []).append(key)
    result = []
    for index, keys in enumerate(partitions.values()):
        part = {k:v for k,v in report.items() if k not in (*groups, 'content_hash')}
        part['window_id'] = report['window_id'] + '/part' + str(index + 1)
        for group in groups:
            part[group] = [report[group][i] for category,i in keys if category == group]
        if index:
            part.update(deferred_claim_count=0, patch_units=[], uncertainties='')
        part['content_hash'] = digest(part)
        result.append(part)
    return result

def by_claim(report):
    """Give each claim one owner while retaining shared identity proof as background."""
    claims = {c['id']:c for c in report['claims']}
    if len(claims) < 2:
        return [report]
    entities = {e['id']:e for e in report['entities']}
    related = {key:[] for key in claims}
    for group, field in (('aliases','identity_claim_ref'),('relations','claim_ref'),('summary_sentences','claim_refs')):
        for row in report[group]:
            refs = row[field] if isinstance(row[field],list) else [row[field]]
            if not refs or any(ref not in claims for ref in refs):
                return [report]
            related[refs[0]].append((group,row,refs))
    chunks = []
    for owner in claims:
        needed = {owner}
        people = set()
        for _,row,refs in related[owner]:
            needed.update(refs)
            people.update(row.get(k) for k in ('entity_id','subject_id','object_id') if row.get(k) in entities)
        people.update(key for key,e in entities.items() if owner in e['claim_refs'])
        while True:
            before = (len(people),len(needed))
            for key in needed:
                people.update(claims[key].get(k) for k in ('subject','object') if claims[key].get(k) in entities)
            for key in people:
                needed.update(entities[key]['claim_refs'])
            if not needed <= claims.keys():
                return [report]
            if before == (len(people),len(needed)):
                break
        refs = {ref for key in needed for ref in [*claims[key]['evidence_refs'],*claims[key].get('counter_evidence_refs',[])]}
        part = dict(report,window_id=report['window_id']+'/claim'+str(len(chunks)+1),
                    claims=[claims[owner]],readonly_claims=[c for k,c in claims.items() if k in needed and k!=owner],
                    entities=[e for k,e in entities.items() if k in people],
                    evidence=[e for e in report['evidence'] if e['id'] in refs],
                    aliases=[],relations=[],summary_sentences=[])
        for group,row,_ in related[owner]:
            part[group].append(row)
        if chunks:
            part.update(deferred_claim_count=0,patch_units=[],uncertainties='')
        chunks.append(part)
    # Rows not linked to a claim must still reach synthesis.
    for group in ('entities','evidence'):
        covered = {row['id'] for part in chunks for row in part[group]}
        chunks[0][group].extend(row for row in report[group] if row['id'] not in covered)
    for part in chunks:
        part.pop('content_hash',None)
        part['content_hash']=digest(part)
    return chunks
