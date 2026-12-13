"""The permanent evidence trail is built from receipts, not from a model summary."""
from store import Conflict


def extract(value):
    if not isinstance(value,dict) or 'counter_evidence' not in value:
        return value,[]
    value=dict(value)
    opposition=value.pop('counter_evidence')
    if value.get('contract_version')!='entity-relations-v3' or not isinstance(opposition,list) or len(opposition)>100:
        raise ValueError('反證須使用 v3 證據格式')
    return value,opposition


def attach(result,rows):
    if not rows:
        return
    graph=result['fact_graph']
    claims={c['id']:c for c in graph['claims']}
    proof={e['id']:e for e in graph['evidence']}
    in_summary={k for s in graph['summary_sentences'] for k in s['claim_refs']}
    seen=set()
    def where(ref):
        e=proof[ref]
        return e['unit_id'],e['start_cp'],e['end_cp']
    for item in rows:
        if not isinstance(item,dict) or set(item)!={'claim_id','reason','evidence_refs'}:
            raise ValueError('反證欄位無效')
        key=item['claim_id']
        refs=item['evidence_refs']
        if (not isinstance(key,str) or key not in claims or key in seen or
                not isinstance(item['reason'],str) or not 1<=len(item['reason'].strip())<=1000 or
                not isinstance(refs,list) or not refs or any(not isinstance(r,str) or r not in proof for r in refs)
                or len(set(refs))!=len(refs)):
            raise ValueError('反證需要唯一主張、原文位置與理由')
        support=[where(r) for r in claims[key]['evidence_refs']]
        if any(a==b and start<other_end and other_start<end
               for a,start,end in map(where,refs) for b,other_start,other_end in support):
            raise ValueError('支持與反證的原文位置不可重疊')
        if claims[key]['certainty']!='hypothesis' or key in in_summary:
            raise ValueError('有未解反證的主張須標為 hypothesis，不能直接寫進摘要')
        seen.add(key)
    result['counter_evidence']=rows


def entries(task,packet,result):
    facts=result.get('fact_graph') or {}
    e={r['id']:r for r in facts.get('evidence',[])}
    counters={r['claim_id']:r for r in result.get('counter_evidence',[])}
    scopes=packet.get('scene_context',{}).get('scenes',[])
    kind='整合' if packet.get('_analysis_plan') else '來源'
    def proofs(refs):
        return [{k:e[ref][k] for k in ('unit_id','start_cp','end_cp','quote')} for ref in refs]
    for claim in facts.get('claims',[]):
        opposite=counters.get(claim['id'],{})
        yield dict(node=task,kind=kind,claim=claim['id'],text=claim['statement'],
                   disposition='unresolved' if claim['certainty']=='hypothesis' else 'proposed',
                   reason=opposite.get('reason',''),support=proofs(claim['evidence_refs']),
                   counter=proofs(opposite.get('evidence_refs',[])))
    for q in result.get('context',{}).get('uncertainties','').splitlines():
        if q.strip():
            yield dict(node=task,kind=kind,claim=None,text=q,disposition='unresolved',
                       support=[],counter=[],reason='',scenes=scopes)


def finalize(snapshot,result,records=None):
    # Preserve every source disposition, including negative and unadopted
    # evidence from intermediate levels, even when the final output is empty.
    records=records or [('final',snapshot,result)]
    trace=[]
    outcomes={}
    for ordinal,packet,answer in records:
        for d in answer.get('analysis_coverage',[]):
            outcomes[d['source_claim_id']]=d
        trace.extend(entries(ordinal,packet,answer))
    for row in trace:
        if not row['claim']:
            continue
        key='task'+str(row['node'])+':claim:'+row['claim']
        d=outcomes.get(key)
        if d:
            row.update(disposition=d['disposition'],decision=d['reason'],next_claims=d['claim_refs'])
        for ev in row['support']+row['counter']:
            source=snapshot['_sources'][ev['unit_id']]['text']
            if source[ev['start_cp']:ev['end_cp']]!=ev['quote']:
                raise Conflict('跨窗引句已無法對回原文，沒有發布結果')
    result['scene_evidence']=trace
    local=bool(snapshot.get('_reused_units'))
    result['analysis_scope']=dict(local=local,windows=sum(not p.get('_analysis_plan') for _,p,_ in records),
                                  reused=len(snapshot.get('_reused_units',{})),
                                  processed=sum(len(ch['units']) for ch in snapshot['draft_chapters']))
    if local:
        # Keep the local explanation in the history, out of the chapter
        # summary, volume signals and the active fact summary index.
        facts=result.get('fact_graph',{})
        facts.pop('volume_signal',None)
        facts['summary_sentences']=[]
    return result


def pending(result):
    """Do not auto-ratify a claim that still has an opposing citation."""
    for row in result.get('scene_evidence',[]):
        if row['node']!='final' or not row['counter']:
            continue
        for claim in result['entity_graph'].get('claims',[]):
            if claim['id']==row['claim']:
                claim['analysis_reason']=row['reason']
                claim['counter_evidence']=row['counter']
