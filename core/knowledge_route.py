"""Role projections over already authorized, position-checked inputs."""
from store import dumps


def size(value):
    return len(dumps(value).encode('utf8'))


def route(role, kind, *, authorized=True, current=True, visible=True,
          bound=True, hit=True, side=None):
    """Only narrow the caller's grant. An explanation never grants access."""
    for ok, reason in ((authorized,'permission'), (current,'version'),
                       (visible,'position'), (bound,'binding')):
        if not ok:
            return 'forbidden', reason
    if role == 'extract':
        return ('required','source_side') if side in ('ja','zh') and kind==side else ('forbidden','other_side')
    if role=='translate':
        if kind=='guidance':
            return 'required','book_or_volume'
        if kind not in ('mapping','occurrence'):
            return 'skip','not_a_draft_rule'
    elif role not in ('understand','audit','recheck','repair','verify','resolve'):
        return 'forbidden','role'
    if hit:
        return 'required','target'
    return ('skip','unrelated') if role=='translate' else ('lookup','outside_target')


def human_view(context, text, role='understand', limit=12000):
    def hits(item):
        value=item.get('value') or {}
        words=[value.get('source'),value.get('canonical_source'),item.get('evidence',{}).get('quote')]
        words.extend(e.get('canonical_source') for e in item.get('context_entities',[]))
        return sum(bool(w) and w in text for w in set(words))
    ranked=sorted(((hits(i),i) for i in context.get('items',[])),
                  key=lambda pair:(-pair[0],-pair[1].get('chapter',0),dumps(pair[1])))
    chosen=[]
    blocked=0
    for score,item in ranked:
        if route(role,'human',hit=score)[0]!='required':
            continue
        if size(chosen+[item])<=limit:
            chosen.append(item)
        else:
            blocked+=1
    result=dict(context,items=chosen)
    if context.get('omitted_required'):
        return result
    if blocked:
        result['omitted_required']=blocked
        result['warning']='必要人工依據超過容量，不可據缺項推定身分。'
    return result


def paragraph_choices(unit, blocks, decisions):
    """Map the original normalized coordinates without copying a neighbour."""
    from understanding import plain
    from paragraph_drafts import block_id
    start=out=0
    result=[]
    for part in unit['parts']:
        text=plain(part)
        end=start+len(text)
        if block_id(part) in blocks:
            for row in decisions:
                a,b=row['start_cp'],row['end_cp']
                if start<=a<b<=end and text[a-start:b-start]==row['source']:
                    result.append(dict(row,start_cp=out+a-start,end_cp=out+b-start,
                        context=text[max(0,a-start-18):b-start+18]))
            out+=len(text)+2
        start=end+2
    return result


def draft_rules(assignment, text):
    """Build both the preview and wire from the same spelling decisions."""
    from term_forms import mappings
    overrides=[]
    dispositions=[]
    for row in assignment.get('person_context',{}).get('confirmed_occurrences',[]):
        context=row.get('context')
        hit=bool(context and row['source'] in context and text.count(context)==1)
        decision=route('translate','occurrence',hit=hit)
        dispositions.append(decision)
        if hit:
            overrides.append(row)
    targets={}
    for term in assignment.get('terms',[]):
        for source,target in mappings(term):
            if not source or not target:
                continue
            decision=route('translate','mapping',hit=source in text)
            if decision[0]=='required':
                targets.setdefault(source,set()).add(target)
            else:
                dispositions.append(decision)
    selected=[]
    for source,values in targets.items():
        count=sum(r['source']==source for r in overrides)
        if count and text.count(source)==count:
            dispositions.append(('skip','occurrence_priority'))
        elif len(values)!=1:
            dispositions.append(('forbidden','conflicting_identity'))
        else:
            selected.append((source,next(iter(values))))
            dispositions.append(('required','target'))
    if assignment.get('book_guidance'):
        dispositions.append(route('translate','guidance'))
    if assignment.get('human_checked_context'):
        dispositions.append(route('translate','human'))
    return selected,overrides,dispositions


def summary(decisions):
    counts={}
    for disposition,reason in decisions:
        reasons=counts.setdefault(disposition,{})
        reasons[reason]=reasons.get(reason,0)+1
    return counts
