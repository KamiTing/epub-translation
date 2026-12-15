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
    # A grouped source stores LF + boundary token + LF. The normalized view
    # renders the token as two further LFs. Old marker-free views had two.
    gap=2
    if unit.get('boundaries'):
        separator='\n'+unit['boundaries'][0]+'\n'
        gap=len(plain(dict(unit,source_text=separator)))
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
            out+=len(text)+gap
        start=end+gap
    return result


def occurrence_details(line,word,a,b):
    """One origin in the visible preview span or the final wire row."""
    if not word or not 0<=a<b<=len(line) or line[a:b]!=word:
        from input_integrity import InputBlocked
        raise InputBlocked('逐處指定與原文位置不符，未派送。')
    return dict(ordinal=1+sum(line.startswith(word,i) for i in range(a)),
                context=line[max(0,a-10):b+10],left=line[max(0,a-10):a],right=line[b:b+10])


def positioned_rules(assignment, lines, origins, *, require_all=False):
    """Rebase normalized source offsets onto exactly the rows of this request."""
    from input_integrity import InputBlocked
    from review_context import digest
    rows=assignment.get('person_context',{}).get('confirmed_occurrences',[])
    selected=[]
    taken={}
    legacy=[]
    for row in rows:
        if 'start_cp' not in row or 'end_cp' not in row:
            legacy.append(row)
            continue
        found=False
        for number,(line,origin) in enumerate(zip(lines,origins,strict=True),1):
            a,b=row['start_cp']-origin,row['end_cp']-origin
            if not 0<=a<b<=len(line):
                continue
            if assignment.get('unit_id') and row.get('unit_id',assignment['unit_id'])!=assignment['unit_id']:
                raise InputBlocked('逐處指定不屬於目前區塊，未派送。')
            location=occurrence_details(line,row['source'],a,b)
            if (number,a,b) in taken and taken[number,a,b]!=row['target']:
                raise InputBlocked('同一位置有不同人工指定，請先核對譯名。')
            identity=[assignment.get('source_sha256'),row.get('unit_id'),row['start_cp'],row['end_cp']]
            if (number,a,b) not in taken:
                selected.append(dict(row,line=number,occurrence_id=digest(identity),**location))
                taken[number,a,b]=row['target']
            found=True
            break
        if require_all and not found:
            raise InputBlocked('稱呼指定跨越分段或已無法對位，請核對該處原文。')
    # Old snapshots had no coordinates. Never guess between duplicate contexts.
    for row in legacy:
        context=row.get('context','')
        if context and sum(s.count(context) for s in lines)==1 and context.count(row['source'])==1:
            line=next(i for i,s in enumerate(lines) if context in s)
            start=lines[line].index(context)+context.index(row['source'])
            selected.append(dict(row,line=line+1,ordinal=1+lines[line][:start].count(row['source'])))
    return selected


def draft_rules(assignment, text, *, scoped=None):
    """Build both the preview and wire from the same spelling decisions."""
    from term_forms import mappings,name_count
    overrides=[]
    dispositions=[]
    for row in scoped if scoped is not None else assignment.get('person_context',{}).get('confirmed_occurrences',[]):
        context=row.get('context')
        hit=scoped is not None or bool(context and row['source'] in context and text.count(context)==1)
        decision=route('translate','occurrence',hit=hit)
        dispositions.append(decision)
        if hit:
            overrides.append(row)
    targets={}
    name_hits={}
    for term in assignment.get('terms',[]):
        for source,target in mappings(term):
            if not source or not target:
                continue
            # A unit can contain a nickname and a full name. A fragment of
            # that unit may only contain the full name. Check the wire too.
            hit=source in text
            if hit and term.get('kind') in ('人名','人物'):
                name_hits[source]=name_count(text,source)
                hit=bool(name_hits[source])
            decision=route('translate','mapping',hit=hit)
            if decision[0]=='required':
                targets.setdefault(source,set()).add(target)
            else:
                dispositions.append(decision)
    selected=[]
    for source,values in targets.items():
        count=sum(r['source']==source for r in overrides)
        if count and (name_hits[source] if source in name_hits else text.count(source))==count:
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
