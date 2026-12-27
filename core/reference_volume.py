"""Derive a resumable local extraction queue from one pinned source area or pair.

The plan is disposable. A run is the durable unit of work and must pass the
usual preview signature, source and permission checks again at dispatch.
"""
from collections import Counter

import parallel_text as pairs
import reference_scope as witness
from store import Conflict


def _body(row):
    # Never discard a paragraph inside a confirmed many-to-many correspondence.
    return all(b.kind!='heading' for side in ('target','other') for b in row[side])


def _scope_list(store,series,scope,info,pair):
    if 'alignment' not in scope:
        for section in pairs.readable(store,series,scope):
            if pairs.allowed(section):
                yield dict(scope,section=section['id'])
        return
    order=[{r['id']:n for n,r in enumerate(info[side])} for side in ('left','right')]
    def position(row):
        return order[0][row['left']],order[1][row['right']]
    for row in sorted(pairs.summary(store,series,pair),key=position):
        if row['confirmed']:
            yield dict(alignment=dict(id=row['id'],revision=row['revision']))


def _eligible(store,series,info):
    return [sum(b.kind!='heading' for s in info[name] for b in pairs.blocks(
        store,series,dict(pairs.anchor(info[side]),section=s['id'])))
        for side,name in (('origin','left'),('target','right'))]


def plan(store,series,scope,first,config,history):
    import reference_runs as runs
    chapters=[]
    counts=Counter()
    # A receipt can cover several disjoint residual rows after re-pairing.
    # Count evidence once per actual receipt and coverage per source block.
    saved={}
    by_state={}
    seen=set()
    paired='alignment' in scope
    info=pair=None
    if paired:
        anchor=pairs.current(store,series,scope['alignment']['id'])
        pair=dict(id=anchor['pair'],revision=anchor['pair_revision'])
        info=pairs.pair_info(store,series,pair)
    totals=[0,0] if paired else [0]
    headings=0
    for current in _scope_list(store,series,scope,info,pair):
        data=first if current==scope else witness.scope(store,series,current)
        if data['direction']!=first['direction']:
            raise Conflict('語言方向不一致，請分開預覽。')
        rows=[r for r in data['rows'] if _body(r)]
        headings+=len(data['rows'])-len(rows)
        for row in rows:
            for side,ref in zip(('target','other'),data['refs']):
                for block in row[side]:
                    key=(ref.get('source',ref.get('book')),ref['section'],block.block)
                    if key in seen:
                        raise Conflict('同一來源位置重複，請先檢查配對。')
                    seen.add(key)
        # A manually selected receipt may also cover a chapter heading.
        # Validate the original selection before excluding non-body rows.
        covered=runs._coverage(data,current,config,history)
        data=dict(data,rows=rows)
        groups=runs.partition(data,current,config,covered)
        counts.update(g['state'] for g in groups)
        indexed={r['id']:r for r in rows}
        for group in groups:
            state=group['state']
            group['reading_count']=sum(len(witness.local_readings(indexed[key],data['languages']))
                                       for key in group['selected'])
            positions=by_state.setdefault(state,[0,0] if paired else [0])
            for key in group['selected']:
                positions[0]+=len(indexed[key]['target'])
                if paired:positions[1]+=len(indexed[key]['other'])
            if state in ('completed','limit'):
                saved[group['id']]=(state,group['metrics'])
        if sum(len(g['selected']) for g in groups)!=len(rows):
            raise Conflict('分批範圍有缺口，已停止規劃。')
        if paired:
            left='target' if pairs.anchor(data['refs'][0])==pairs.anchor(info['origin']) else 'other'
            totals[0]+=sum(len(r[left]) for r in rows)
            totals[1]+=sum(len(r['other' if left=='target' else 'target']) for r in rows)
        else:
            totals[0]+=len(rows)
        chapters.append(dict(scope=current,meta=data['meta'],refs=data['refs'],total=len(rows),groups=groups))
    eligible=_eligible(store,series,info) if paired else totals
    if any(n>m for n,m in zip(totals,eligible)):
        raise Conflict('已配對的段數大於可讀範圍，請重新核對。')
    if paired and pairs.anchor(first['refs'][0])!=pairs.anchor(info['origin']):
        eligible.reverse()
        totals.reverse()
    if any(sum(counts[i] for counts in by_state.values())!=n for i,n in enumerate(totals)):
        raise Conflict('各狀態的段數與提取清單不符，請重新確認。')
    status=dict(receipts=len(saved),by_state=by_state,
                saved=[sum(v[i] for k,v in by_state.items() if k in ('completed','limit'))
                       for i in range(len(totals))],
                unmatched=[m-n for n,m in zip(totals,eligible)],
                zero=sum(metrics.get('candidates')==0 for _,metrics in saved.values()),
                saturated=sum(state=='limit' for state,_ in saved.values()),
                unsupported=sum(metrics.get('unsupported',0) for _,metrics in saved.values()),
                candidates=sum(metrics.get('candidates',0) for _,metrics in saved.values()))
    return dict(paired=paired,chapters=chapters,counts=dict(counts),eligible=eligible,
                included=totals,coverage=status,excluded_headings=headings,profile=config,
                total=sum(c['total'] for c in chapters),direction=first['direction'])
