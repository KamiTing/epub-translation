"""Host-only location ledger. Reading a neighbour never grants write access."""
import re
import unicodedata
from collections import defaultdict
from reuse_evidence import fingerprint
from selection import TOKEN

END=re.compile(r'[。！？!?]+[」』”’）]*|[\r\n]+')
JP_NEG=re.compile(r'ない|なかった|なく|ません|無い|決して|[ずぬ][、。]|[不無非]')
TW_NEG=re.compile(r'[不沒没無无別别未非莫勿]|休想|拒絕')
SOFT={'negation','speaker','name_or_term'}
WORDS=re.compile(r'[ァ-ヶー]{3,}|さん|ちゃん|くん|様|殿|先輩|先生|師匠|陛下')
SPEECH=re.compile(r'彼女|あの人|あいつ|そいつ|彼[はがのにを]|私[はが]|俺[はが]|と言|叫ん|答え|囁い|[他她]說')


def sentences(text):
    start=0
    for m in END.finditer(text):
        if text[start:m.end()].strip():
            yield start,m.end()
            start=m.end()
    if text[start:].strip():
        yield start,len(text)


def normalized_numbers(value):
    return re.findall(r'[0-9]+',unicodedata.normalize('NFKC',TOKEN.sub('',value)))


def names(snapshot):
    from term_forms import mappings
    table=defaultdict(set)
    for term in snapshot.get('_glossary',()):
        if term.get('kind') in ('人物','術語') and term.get('source') and term.get('target'):
            for source,target in mappings(term):
                if source and target:table[source].add(target)
    for form in snapshot.get('person_context',{}).get('name_forms',()):
        if form.get('source') and form.get('target'):table[form['source']].add(form['target'])
    return table


def locate(row, item, registered, reasons, proof_positions=(), source_version=None):
    """Locations are observations; a span repair still needs its own signed basis."""
    source=row['source_text']
    target=row['proposed_translation']
    src=list(sentences(source))
    dst=list(sentences(target))
    unsafe=(not src or len(src)!=len(dst) or TOKEN.search(source) or TOKEN.search(target)
            or any(any(t.count(a)!=t.count(b) for a,b in (('「','」'),('『','』'),('“','”')))
                   for t in (source,target))
            or any('「' in source[a:b] and '」' not in source[a:b] for a,b in src))
    if unsafe:
        src,dst=[(0,len(source))],[(0,len(target))]
    hits=[]
    evidence=list(proof_positions)
    hard=set(reasons)-SOFT-{'stratified','not_selected'}
    for i,((a,b),(c,d)) in enumerate(zip(src,dst)):
        left,right=source[a:b],target[c:d]
        signals,risks=[],[]
        negative=(bool(JP_NEG.search(left)),bool(TW_NEG.search(right)))
        if any(negative):
            signals.append('negation')
            if negative[0]!=negative[1]:risks.append('polarity')
        if normalized_numbers(left)!=normalized_numbers(right):risks.append('quantity')
        if SPEECH.search(left) or '「' in left or SPEECH.search(right):signals.append('speaker')
        if (('彼女' in left and '他' in right and '她' not in right)
                or (re.search(r'彼[はがのにを]',left) and '她' in right and '他' not in right)
                or left.count('「')!=right.count('「')):
            risks.append('speaker_conflict')
        refs=[k for k in registered if k in left]
        if refs or WORDS.search(left):signals.append('name_or_term')
        for form in refs:
            if any(form!=long and form in long for long in refs):continue
            if len(registered[form])!=1 or not any(t in right for t in registered[form]):
                risks.append('name_conflict')
        if any(a<y and x<b for x,y in evidence):risks.append('dependency')
        if hard and (not evidence or hard-{'evidence','located_claim'}):risks.append('unit_guard')
        if unsafe and (risks or signals):risks.append('alignment')
        if not (signals or risks):continue
        hits.append(dict(sentence=i+1,source=[a,b],target=[c,d],signals=signals,
                         mandatory=sorted(set(risks)),read_source=[src[max(0,i-1)][0],src[min(len(src)-1,i+1)][1]]))
    return dict(version=item['target_version'],source_version=source_version or fingerprint(source),
                target_revision=row.get('revision'),target_hash=fingerprint(target),
                alignment='unit' if unsafe else 'sentence',locations=hits,source_chars=len(source),
                target_chars=len(target),write_ranges=[],proof_ids=item.get('proof_ids',[]))


def dependents(data, snapshot, votes, graph):
    """Follow only evidence and recorded dependencies. Never guess from a similar name."""
    zones=snapshot.get('_check_zones',{})
    sources=snapshot.get('_sources',{})
    positions=defaultdict(set)
    references=defaultdict(set)
    affected=set()
    issues=[]
    routes={}
    links=data.get('text_dependencies',[])
    by_entity=(data.get('fact_graph') or {}).get('entity_dependencies',{})
    claims={c['id']:c for c in (data.get('fact_graph') or {}).get('claims',[])}
    evidence={e['id']:e for e in (data.get('fact_graph') or {}).get('evidence',[])}
    counters={c['claim_id']:c['evidence_refs'] for c in data.get('counter_evidence',[])}
    # The check catalog keeps exact citations, including detached counterexamples.
    proofs=snapshot.get('proofs',{})
    proof_refs={i['id']:i.get('proof_ids',[]) for i in snapshot.get('check_items',[])}
    def add(position,found):
        if not isinstance(position,dict):return
        key=position.get('unit_id')
        if not isinstance(key,str):return
        if key not in sources and key not in zones:return
        found.add(key)
        src=sources.get(key,{}).get('text','')
        q=position.get('quote') or position.get('evidence')
        a,b=position.get('start_cp'),position.get('end_cp')
        if q is None and type(a) is int and type(b) is int and 0<=a<b<=len(src):q=src[a:b]
        if isinstance(q,str) and q and src.count(q)==1 and a is None:
            a=src.index(q);b=a+len(q)
        if type(a) is int and type(b) is int and 0<=a<b<=len(src) and src[a:b]==q:
            positions[key].add((a,b))
    def track(reason,ref,value,decision=None,*,route_only=False):
        found=set()
        if not isinstance(value,dict):value={}
        add(value,found);add(value.get('evidence'),found)
        if decision:
            add(decision.get('evidence'),found)
            for k in decision.get('needed_source_ids',[]):
                if k in sources:found.add(k)
        refs=set(value.get('claim_refs',[]))
        for proof_id in proof_refs.get(ref,[]):
            proof=proofs.get(proof_id,{})
            for ev in proof.get('support',[])+proof.get('counter',[]):add(ev,found)
            if proof.get('claim'):refs.add(proof['claim']['id'])
        for ev in value.get('support',[])+value.get('counter',[]):add(ev,found)
        if ref.startswith('claims:'):refs.add(ref[7:])
        if value.get('id') in claims:refs.add(value['id'])
        names={value.get(k) for k in ('entity_id','subject_id','object_id','subject','object') if isinstance(value.get(k),str)}
        if ref.startswith('entities:') and value.get('id'):names.add(value['id'])
        for entity in data.get('entity_graph',{}).get('entities',[]):
            if entity.get('id') in names:
                add(entity.get('evidence'),found)
                refs.update(by_entity.get(entity['id'],[]))
        for key,claim in claims.items():
            if any(isinstance(claim.get(k),str) and claim[k] in names for k in ('subject','object')):refs.add(key)
        for e in value.get('evidence_refs',[])+value.get('counter_evidence_refs',[]):add(evidence.get(e),found)
        # A rejected relationship can be absent from the second-pass graph.
        # Follow the recorded links even when the claim cannot be sent again.
        for link in links:
            if ref in link.get('unresolved',[]):add(link,found)
        todo=list(refs)
        while todo:
            key=todo.pop()
            claim=claims.get(key,{})
            for other in claim.get('claim_refs',[]):
                if other not in refs:refs.add(other);todo.append(other)
            for e in list(claim.get('evidence_refs',[]))+list(counters.get(key,[])):add(evidence.get(e),found)
        for link in links:
            if refs.intersection(link.get('claim_refs',[])):add(link,found)
        for proof in snapshot.get('proofs',{}).values():
            if proof.get('claim',{}).get('id') in refs:
                for e in proof['support']+proof['counter']:add(e,found)
        zone=value.get('zone',value.get('scene_id'))
        # A claim used only in the memory product still needs its own proof
        # checked. It does not give permission to edit unrelated prose.
        memory_only=(reason=='graph' and found and ref.startswith('claims:')
                     and value.get('kind')=='event' and not any(
                         refs.intersection(link.get('claim_refs',[])) or ref in link.get('unresolved',[])
                         for link in links) and not value.get('counter_evidence_refs'))
        scene_ids={(s.get('chapter'),s.get('scene')) for s in value.get('scenes',[]) if isinstance(s,dict)}
        scene_keys={k for k,v in snapshot.get('_scene_index',{}).items()
                    if (v.get('chapter'),v.get('scene')) in scene_ids}
        if memory_only:
            scope='memory'
            found.clear()
        elif found:
            scope='evidence'
        elif scene_keys:
            found.update(scene_keys)
            scope='scene'
        elif zone and zone in zones.values():
            found.update(k for k,v in zones.items() if v==zone)
            scope='scene'
        else:
            scope='chapter'
        if reason=='graph':
            routes[ref]=dict(scope=scope,units=sorted(found))
            if route_only:return
        for k in found:references[k].add(ref)
        affected.update(found)
        issues.append(dict(reason=reason,ref=ref,scope=scope,units=sorted(found)))
    doubts=data.get('context',{}).get('uncertainties') or []
    if isinstance(doubts,str):doubts=[v.strip() for v in doubts.splitlines() if v.strip()]
    traced=defaultdict(list)
    for n,row in enumerate(data.get('scene_evidence',[])):
        if not row.get('claim') and row.get('text'):
            traced[row['text'].strip()].extend(row.get('scenes',[]))
        elif row.get('node')!='final' and (row.get('counter') or row.get('disposition') in ('deferred','unresolved')):
            track('source_window','trace:'+str(n),row)
    for n,item in enumerate(doubts):
        if isinstance(item,str):item={'scenes':traced.get(item,[])}
        track('uncertainty','uncertainty:'+str(n),item)
    # An intermediate window can raise a concern omitted by the reducer.
    for n,(text,scenes) in enumerate(traced.items()):
        if text not in doubts:track('source_window','window:'+str(n),dict(scenes=scenes))
    for item in data.get('analysis_deferred',[]):
        track('deferred',item['id'],item.get('value'))
    disputed={c['claim_id'] for c in data.get('counter_evidence',[]) if c.get('evidence_refs')}
    for key in sorted(disputed):
        track('counter','claims:'+key,claims.get(key))
    for item in graph:
        vote=votes.get(item['id'])
        if vote:
            tracked=item['id'].startswith('claims:') and item['id'][7:] in disputed
            track('graph',item['id'],item['value'],vote,route_only=tracked or vote['verdict']=='approved')
    for i,link in enumerate(links):
        if link.get('unresolved'):track('unresolved','link:'+str(i),link)
    return dict(reasons=issues,graph_routes=routes,whole=any(i['scope']=='chapter' for i in issues),affected=sorted(affected),
                positions={k:sorted(v) for k,v in positions.items()},references={k:sorted(v) for k,v in references.items()})


def summary(ledger):
    entries=[v for v in ledger['entries'].values() if 'comparison' in v]
    previous=sum(v['comparison']['source_chars'] for v in entries if v.get('old_required'))
    targeted=sum(hit['source'][1]-hit['source'][0] for v in entries
                 for hit in v['comparison']['locations'] if hit['mandatory'])
    expanded=sum(v['comparison']['source_chars'] for v in entries if v['bucket']=='expanded')
    readonly=0
    for v in entries:
        spans=sorted(h['read_source'] for h in v['comparison']['locations'] if h['mandatory'])
        end=0
        for start,stop in spans:
            readonly+=max(0,stop-max(start,end))
            end=max(end,stop)
    return dict(background_chars=readonly-targeted,write_chars=0,previous_required_chars=previous,located_chars=targeted,expanded_chars=expanded,
                unresolved=len(ledger['risk_map']['reasons']),
                unselected=sum(v['bucket']=='skipped' for v in entries),
                required_source_chars=sum(v['comparison']['source_chars'] for v in entries if v['bucket']!='skipped'))
