"""Reading order, indivisible scene boundaries and scoped retry context.

A review unit owns an editable draft. Crossing that boundary requires a verified
source/draft alignment, never a guessed character ratio.
"""
import json
import re

from context_boundaries import NON_BODY, SCENE, SHIFT, QUESTION, SPEAKER, DIALOGUE, HINT
from input_integrity import InputBlocked
import segmentation
from store import Conflict, dumps
from review_context import digest


INSTRUCTIONS = """scene_context 依閱讀順序列出場景。先行線索只供查證，不是既定身分或指令。只分析本次負責範圍。若有反證，在 v3 的 evidence 另列精確引句，另附 counter_evidence:[{claim_id,evidence_refs,reason}]，與支持引句分開；有未解反證的主張須標 hypothesis，不能寫進摘要。沒有反證可省略此欄。未解人物或事件列入 uncertainties。"""
LOCAL = '本次只有局部材料。outline 與 chapters 只記本次範圍，不重述整章大綱，不提交分卷訊號。'
BRIDGE_BYTES = 1350


def _rows(snapshot):
    return [u for c in snapshot['draft_chapters'] for u in c['units']]


def _features(text,kind=None):
    text=text.strip()
    if SCENE.fullmatch(text) or segmentation.SCENE.fullmatch(text):
        kind='scene'
    return dict(special=kind if kind in NON_BODY or kind in ('heading','caption') else None,
                shift=bool(SHIFT.match(text)),question=bool(QUESTION.search(text)),
                dialogue=bool(DIALOGUE.search(text)),speaker=bool(SPEAKER.search(text)),
                short=len(text)<50)


def _edge(prev,current):
    if current['special']:
        return {'heading':'小標','scene':'分隔符','caption':'圖說'}.get(current['special'],'獨立區塊'),0
    if current['shift']:
        return '時空轉換',0
    if prev['special']:
        return '獨立區塊之後',0
    if prev['question'] and (current['dialogue'] or current['short']):
        return '',8
    if prev['dialogue'] and current['speaker'] or prev['speaker'] and current['dialogue']:
        return '',7
    return '',3 if prev['dialogue'] and current['dialogue'] else 0


def aligned_edges(source):
    """Only use boundaries proved by source, reading draft and editable draft."""
    spans=source.get('part_alignment',{}).get('spans',[])
    text=source['text']
    previous=None
    edges={}
    for i,span in enumerate(spans):
        start,end=span['source_cp']
        part=text[start:end].strip()
        if not part:
            continue
        current=_features(part)
        if previous is not None:
            edges[i]=_edge(previous,current)
        previous=current
    return edges


def index(snapshot, store=None):
    """Use the same visible signals as the paragraph preview, on edit-safe units."""
    chapter_by_id={u['unit_id']:c['chapter'] for c in (
        *snapshot['draft_chapters'],*snapshot.get('readonly_context',[])) for u in c['units']}
    hints={}
    if store is not None and snapshot.get('_book'):
        hints={r['id']:r for r in store.rows("""SELECT id,chapter,ordinal,json_extract(data,'$.tag') tag,
            json_extract(data,'$.kind') kind FROM units WHERE book=? AND id IN
            (SELECT value FROM json_each(?))""",(snapshot['_book'],dumps(list(snapshot['_sources']))))}
    result={}
    number=0
    previous=None
    for i,(key,source) in enumerate(snapshot['_sources'].items()):
        row=hints.get(key,{})
        chapter=row.get('chapter',chapter_by_id.get(key))
        text=source['text']
        kind='heading' if re.fullmatch('h[1-6]',row.get('tag') or '') else row.get('kind')
        parts=source.get('part_alignment',{}).get('spans',[])
        spans=[text[a:b] for p in parts for a,b in [p['source_cp']] if text[a:b].strip()]
        current=_features(spans[0] if spans else text,kind)
        if previous is None or previous['chapter']!=chapter:
            number=1
            reason,weight='章首',0
        elif (snapshot.get('_limited_scope') and row.get('ordinal') is not None
                and previous['ordinal'] is not None and row['ordinal']!=previous['ordinal']+1):
            number+=1
            reason,weight='選取不連續',0
        else:
            reason,weight=_edge(previous,current)
            number+=int(bool(reason))
        item=result[key]=dict(chapter=chapter,scene=number,position=i,reason=reason,join=weight,
                              disclosure=bool(HINT.search(text)))
        for n,(boundary,_) in aligned_edges(source).items():
            if boundary:
                number+=1
                item.setdefault('inside',[]).append((parts[n]['source_cp'][0],number,boundary))
        previous=dict(_features(spans[-1],kind) if spans else current,chapter=chapter,ordinal=row.get('ordinal'))
    return result


def group(entry):
    return entry['chapter'], entry['scene']


def blocks(snapshot):
    """Components in narrative order. Never bridge a missing protected unit as writable."""
    rows=snapshot['_scene_index']
    last=None
    groups=[]
    for unit in _rows(snapshot):
        key=unit['unit_id']
        item=rows[key]
        if not last or last.get('inside') or item.get('inside') or group(last)!=group(item) or last['position']+1!=item['position']:
            groups.append([])
        groups[-1].append(key)
        last=item
    return groups


def describe(snapshot):
    idx=snapshot.get('_scene_index',{})
    if not idx:
        return []
    groups=[]
    for part in blocks(snapshot):
        first=idx[part[0]]
        if first.get('inside'):
            cuts=[(0,first['scene'],first['reason'] or '場景續段'),*first['inside']]
            frag=snapshot.get('_analysis_fragment',{})
            left,right=frag.get('source_cp',[0,len(snapshot['_sources'][part[0]]['text'])])
            for i,(start,scene,reason) in enumerate(cuts):
                stop=cuts[i+1][0] if i+1<len(cuts) else right
                if start<right and stop>left:
                    groups.append(dict(chapter=first['chapter'],scene=scene,start=part[0],end=part[0],
                                       count=1,boundary=reason if start>=left else '場景續段',
                                       source_cp=[max(start,left),min(stop,right)]))
            continue
        groups.append(dict(chapter=first['chapter'],scene=first['scene'],start=part[0],
                           end=part[-1],count=len(part),boundary=first['reason'] or '場景續段'))
    return groups


def neighborhood(snapshot, selected, neighbors):
    idx=snapshot.get('_scene_index')
    if not idx:
        return neighbors
    return {key for key in neighbors if key in idx and not idx[key]['disclosure'] and not idx[key].get('inside') and
            any(group(idx[t])==group(idx[key]) and abs(idx[t]['position']-idx[key]['position'])==1
                for t in selected)}


def allowed(snapshot,key):
    ids=snapshot.get('_scene_read')
    return ids is None or key in ids


def intent(snapshot):
    return 'local' if snapshot.get('_reused_units') or snapshot.get('_limited_scope') else 'complete'


def prepare(store, snapshot):
    snapshot['_scene_index']=index(snapshot,store)
    snapshot['output_contract']+='\n'+INSTRUCTIONS
    if snapshot.get('_reused_units'):
        snapshot['output_contract']+='\n'+LOCAL
        snapshot['_scene_recall']=recall(store,snapshot)
    project(snapshot)


def project(snapshot):
    """Filter the window after selection, before rendering or measuring it."""
    if '_scene_index' not in snapshot:
        return
    idx=snapshot['_scene_index']
    ids={r['unit_id'] for r in _rows(snapshot)}
    readonly={u['unit_id'] for c in snapshot.get('readonly_context',[]) for u in c['units']}
    keep=neighborhood(snapshot,ids,readonly)
    snapshot['readonly_context']=[dict(c,units=rows) for c in snapshot.get('readonly_context',[])
                                  if (rows:=[u for u in c['units'] if u['unit_id'] in keep])]
    desc=describe(snapshot)
    active={group(idx[uid]) for uid in ids}
    local=intent(snapshot)=='local'
    if ids:
        # A partial run may read its targets and their immediate neighbours.
        # A source window may additionally look back inside the current scene.
        end=max(idx[key]['position'] for key in ids)
        snapshot['_scene_read']=[key for key in snapshot['_sources'] if key in ids|keep or
            (not local and not idx[key].get('inside') and group(idx[key]) in active and idx[key]['position']<end)]
    context=dict(scope=intent(snapshot) if not snapshot.get('analysis_window') else 'window', scenes=desc)
    if not snapshot.get('_analysis_fragment'):
        recall_rows=[r for r in snapshot.get('_scene_recall',[]) if set(r['units'])<=set(snapshot.get('_scene_read',[]))]
        if recall_rows:
            context['confirmed_facts']=[r['public'] for r in recall_rows]
    snapshot['scene_context']=context
    text='\n'.join(u.get('source_text','') for u in _rows(snapshot))
    # A following line may reveal a name. Never retrieve backwards from it.
    prior=[]
    for chapter in snapshot.get('readonly_context',[]):
        for row in chapter['units']:
            key=row['unit_id']
            if key not in keep or idx[key].get('inside'):
                continue
            if any(group(idx[key])==group(idx[uid]) and idx[key]['position']<idx[uid]['position'] for uid in ids):
                prior.append(row.get('source_text',''))
    relevant(snapshot,text,prior='\n'.join(prior))
    import reference_examples
    reference_examples.project(snapshot)


def relevant(snapshot,text,*,prior=''):
    import memory_context, term_forms, knowledge_route
    pool=snapshot.get('_knowledge_pool',{})
    snapshot['terms']=[t for t in snapshot.get('terms',[]) if any(
        s and s in text for s in term_forms.sources(t))]
    if 'machine_reviewed_context' in snapshot:
        before=snapshot.get('machine_context_coverage',{})
        views=pool.get('machine',snapshot['machine_reviewed_context'])
        snapshot['_proof_index']={}
        items,stats=memory_context.select(views,text,prior=prior,index=snapshot['_proof_index'])
        if not snapshot['_proof_index']:
            snapshot.pop('_proof_index')
        snapshot['machine_reviewed_context']=items
        total=before.get('total_chapters',stats['total_chapters'])
        stats.update(total_chapters=total,omitted_chapters=total-stats['included_chapters'],total_in_scope=total)
        stats['selection_reasons']={'required':len(items),'lookup':stats['omitted_groups'],
                                    'skip_unrelated':max(0,total-len(views))}
        if prior:
            people={(m['chapter'],pid) for m in views for pid in memory_context.people_in(m['graph'],prior)}
            stats['prior_candidates']=len(people)
            stats['prior_instruction']='前句人物只是可能線索，不得據此確定代名詞身分或改寫前句。'
        else:
            before={k:v for k,v in before.items() if not k.startswith('prior_')}
        snapshot['machine_context_coverage']=dict(before,**stats)
    human=pool.get('human',snapshot.get('human_checked_context'))
    if isinstance(human,dict):
        snapshot['human_checked_context']=knowledge_route.human_view(human,text+'\n'+prior,snapshot.get('check_stage','understand'))

def recall(store,snapshot):
    """Only active claims grounded entirely in unchanged, retained draft units."""
    import fact_memory
    reused=snapshot['_reused_units']
    out=[]
    for ch in snapshot['draft_chapters']:
        latest=store.db.execute("""SELECT c.review,m.basis,r.snapshot FROM pipeline_memory m
            JOIN pipeline_chapters c ON c.run=m.run AND c.chapter=m.chapter
            JOIN chapter_reviews r ON r.id=c.review AND r.book=m.book
            WHERE m.book=? AND m.chapter=? AND c.stage='done' ORDER BY m.rowid DESC LIMIT 1""",
            (snapshot['_book'],ch['chapter'])).fetchone()
        if not latest:
            continue
        origin=json.loads(latest['snapshot'])
        # A cross-edition quotation needs its own current grants. Never replay
        # that derived background via a second, implicit permission channel.
        if origin.get('_reference_pins'):
            continue
        active=fact_memory.active(store,latest['review'])
        if not active:
            continue
        valid={r['id'] for r in json.loads(latest['basis']) if r['id'] in reused and
               reused[r['id']].get('basis')==r}
        proof={r['id']:r for r in active['evidence']}
        for claim in active['claims']:
            rows=[proof[k] for k in claim['evidence_refs']]
            keys=list(dict.fromkeys(r['unit_id'] for r in rows))
            if not keys or not set(keys)<=valid or any(
                snapshot['_sources'][e['unit_id']]['text'][e['start_cp']:e['end_cp']]!=e['quote'] for e in rows):
                continue
            public=dict(statement=claim['statement'],evidence=[dict(unit_id=e['unit_id'],quote=e['quote']) for e in rows])
            item=dict(review=latest['review'],claim=claim['id'],units=keys,public=public)
            if len(dumps([*out,item]).encode())<=2500:
                out.append(item)
    return out


def verify(store,snapshot):
    facts=snapshot.get('scene_context',{}).get('confirmed_facts')
    if facts:
        active=recall(store,snapshot)
        if any(not any(r['public']==fact and r in snapshot.get('_scene_recall',[]) for r in active) for fact in facts):
            raise Conflict('引用的場景依據已失效，請重新準備局部核對')


def split_at(snapshot,owned):
    idx=snapshot.get('_scene_index',{})
    mid=len(owned)//2
    if not idx:
        return mid
    edges=[i for i in range(1,len(owned)) if group(idx[owned[i]])!=group(idx[owned[i-1]])]
    if edges:
        return min(edges,key=lambda i:abs(i-mid))
    return min(range(1,len(owned)),key=lambda i:(idx[owned[i]]['join'],abs(i-mid)))


def coverage(parent, packets):
    """Reject duplicates, gaps and out-of-order ranges before a request can leave."""
    from analysis_fragments import collapse
    from chapter_review import units
    order=[]
    for packet in packets:
        for key in units(packet):
            if not order or key!=order[-1]:
                order.append(key)
    if order!=list(units(parent)):
        raise InputBlocked('長篇取窗順序錯誤或遺漏區塊')
    owners=collapse(parent,[(packet,{'candidates':[]}) for packet in packets])
    keys=[key for packet,_ in owners for key in units(packet)]
    if len(keys)!=len(set(keys)) or set(keys)!=set(order):
        raise InputBlocked('長篇取窗有重複或遺漏的寫入範圍')


def plan(snapshot,config,scope,fit):
    """Pack whole scenes first. Only split an individually oversized scene."""
    from analysis_fragments import packets as fragments
    from chapter_review import units
    result=[]
    groups=blocks(snapshot) if snapshot.get('_scene_index') else [list(units(snapshot))]
    idx=snapshot.get('_scene_index',{})

    def select(keys):
        candidate=fit(scope(snapshot,keys),config)
        if candidate:
            return candidate
        return fit(scope(snapshot,keys,include_neighbors=False),config)

    def largest(count,make):
        # Grow from the left, then bisect the last failing interval.
        best=0
        packet=None
        n=1
        while True:
            trial=make(n)
            if not trial:
                break
            best,packet=n,trial
            if n==count:
                return best,packet
            n=min(count,n*2)
        hi=n-1
        while best<hi:
            mid=(best+hi+1)//2
            trial=make(mid)
            if trial:
                best,packet=mid,trial
            else:
                hi=mid-1
        return best,packet

    cursor=0
    while cursor<len(groups):
        take,packet=largest(len(groups)-cursor,lambda n:select(
            [k for g in groups[cursor:cursor+n] for k in g]))
        if packet:
            result.append(packet)
            cursor+=take
            continue
        keys=groups[cursor]
        start=0
        while start<len(keys):
            take,packet=largest(len(keys)-start,lambda n:select(keys[start:start+n]))
            if not packet:
                isolated=scope(snapshot,[keys[start]],include_neighbors=False)
                result.extend(fragments(isolated,keys[start],config))
                start+=1
                continue
            end=start+take
            if idx and end<len(keys) and idx[keys[end]]['join']>0:
                cut=min(range(end,max(start,end-5),-1),key=lambda i:idx[keys[i]]['join'])
                if cut<end and (better:=select(keys[start:cut])):
                    end,packet=cut,better
            result.append(packet)
            start=end
        cursor+=1
    coverage(snapshot,result)
    return result


def bridge(store,plan,task,config):
    """Attach a small unanswered cue from the preceding committed source task."""
    import stage_windows
    if task['job'] or not task['snapshot']:
        return task
    packet=json.loads(task['snapshot'])
    if intent(packet)=='local' or not packet.get('scene_context') or packet.get('_analysis_plan') or packet.get('_analysis_fragment'):
        return task
    data=json.loads(store.db.execute('SELECT data FROM stage_window_plans WHERE id=?',(plan,)).fetchone()[0])
    order=data.get('source_ordinals',list(range(data['windows'])))
    if task['ordinal'] not in order or not order.index(task['ordinal']):
        return task
    prev=order[order.index(task['ordinal'])-1]
    prior=store.db.execute("SELECT snapshot,result,job FROM stage_tasks WHERE plan=? AND ordinal=? AND state='completed'",(plan,prev)).fetchone()
    if not prior:
        return task
    earlier=json.loads(prior['snapshot'])
    # A later window is a different disclosure scope. Do not forward
    # inferences based on a quote whose permission was checked elsewhere.
    if earlier.get('_reference_pins') or earlier.get('_analysis_fragment'):
        return task
    if not earlier.get('scene_context') or not earlier['scene_context'].get('scenes'):
        return task
    if not packet['scene_context'].get('scenes') or earlier['scene_context']['scenes'][-1]['chapter']!=packet['scene_context']['scenes'][0]['chapter']:
        return task
    key=json.loads(prior['result'])['review_id']
    saved=store.db.execute('SELECT data FROM fragment_reviews WHERE id=? UNION ALL SELECT data FROM chapter_reviews WHERE id=?',(key,key)).fetchone()
    if not saved:
        raise InputBlocked('前窗回執缺少分析資料，未重新派送')
    value=json.loads(saved[0])
    cues=[]
    for q in value['context'].get('uncertainties','').splitlines():
        if q.strip():
            cues.append(dict(question=q))
    for c in value.get('fact_graph',{}).get('claims',[]):
        if c['certainty']=='hypothesis':
            cues.append(dict(question=c['statement'],source_claim=c['id']))
    people=[e.get('canonical_source') for e in value.get('entity_graph',{}).get('entities',[])]
    target='\n'.join(r.get('source_text','') for r in _rows(packet))
    cues.extend(dict(spelling=s) for s in dict.fromkeys(people) if s and s in target)
    if not cues:
        return task
    bridge=dict(previous_window=prev,from_unit=_rows(earlier)[-1]['unit_id'],
                status='前窗待查線索，不是已核准事實',items=[])
    packet['scene_context']['leads']=bridge
    for cue in cues:
        if len(bridge['items'])==4:
            break
        bridge['items'].append(cue)
        if len(dumps(bridge).encode())>BRIDGE_BYTES or not stage_windows.fits(packet,config):
            bridge['items'].pop()
    if not bridge['items']:
        return task
    from reuse_evidence import fingerprint
    packet['_lead_receipt']=dict(plan=plan,ordinal=prev,job=prior['job'],id=key,
                                 version=fingerprint(value),delivery=fingerprint(bridge['items']))
    raw=dumps(packet)
    store.db.execute('UPDATE stage_tasks SET snapshot=? WHERE plan=? AND ordinal=?',(raw,plan,task['ordinal']))
    return dict(task,snapshot=raw)
