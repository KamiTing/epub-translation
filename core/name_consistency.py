"""Conservative approved-form gate shared by every model backend.

Missing forms are review findings, not permission to blindly replace prose.
Aliases identify a person but never imply a translation replacement.
"""
import re,time,json
from term_forms import mappings,complete_name
from store import uid,dumps

def conflicts(source,text,terms):
    forms={}
    for term in terms:
        if term.get('kind')!='人物':continue
        for original,target in mappings(term):
            if original:forms.setdefault(original,set()).add(target)
    if not forms:return []
    found=dict.fromkeys(_hits(source,forms))
    return [{'source':s,'targets':sorted(forms[s]),'reason':'登錄衝突' if len(forms[s])>1 else '譯稿缺少核准稱呼'}
            for s in found if len(forms[s])>1 or not any(t in text for t in forms[s])]

def observations(store,bid):
    """Reuse grounded historical observations without promoting them to terms."""
    import progress_cache
    key=progress_cache.name_token(store,bid)
    cache=getattr(store,'_name_observations',{})
    if cache.get(bid,())[0:1]!=(key,):
        forms={}
        def add(s,t):
            if isinstance(s,str) and s and isinstance(t,str) and t:forms.setdefault(s,set()).add(t)
        for r in store.rows("SELECT source,target FROM catalog_proposals WHERE book=? AND category='人物' AND state IN ('pending','observed') ORDER BY created",(bid,)):
            add(r['source'],r['target'])
        # Older projects saved entities only in chapter reviews. Read them as
        # unapproved observations as well, without rewriting any existing work.
        for row in store.rows('SELECT data FROM chapter_reviews WHERE book=?',(bid,)):
            graph=json.loads(row['data']).get('entity_graph',{})
            for e in graph.get('entities',[]):
                if e.get('kind')=='person':add(e.get('canonical_source'),e.get('target'))
        cache[bid]=(key,forms);store._name_observations=cache
    return cache[bid][1]

def ledger(store,bid,source):
    forms=observations(store,bid)
    return [{'source':s,'targets':sorted(ts),'status':'conflicting_candidates' if len(ts)>1 else 'unapproved_candidate'} for s,ts in sorted(forms.items()) if s in source]

def context(store,u,*,access=None):
    return {'instruction':'核准 terms 優先；以下只是未核准候選，不能當成姓名事實。相同原表記有分歧時不要擅選漢字本名，以中文暫譯並回報；不同全名、簡稱、小名不合併。',
            # The unapproved whole-book ledger has no release positions. It
            # remains a local diagnostic and must not become model context.
            'observed_forms':[] if access is not None else ledger(store,u['book'],u['source_text'])[:40]}

def _hits(source,forms):
    if not forms:return
    pattern='|'.join(re.escape(s) for s in sorted(forms,key=lambda s:(-len(s),s)))
    for m in re.finditer(pattern,source):
        if complete_name(source,m.group(),m.start()):
            yield m.group()


def matched_sources(source,forms):
    return set(_hits(source,forms))

class ProgressNames:
    """A read-only index owned by one progress snapshot. Keep all namesakes."""
    def __init__(self,store,bid,terms):
        self.people=[t for t in terms if t.get('kind')=='人物']
        self.sources={}
        for i,term in enumerate(self.people):
            for spelling,_ in mappings(term):
                if spelling:self.sources.setdefault(spelling,[]).append(i)
        self.observed=observations(store,bid)

    def applicable(self,raw,plain):
        # Include overlaps: a longer machine form or a different view can
        # change which spelling wins. The usual per-mention checks decide.
        indices={i for s,ids in self.sources.items() if s in raw or s in plain for i in ids}
        return [self.people[i] for i in sorted(indices)]


def check(store,u,text,hints=(),*,access=None,progress=None,rules=None,choices=None,approvals=None):
    import person_search,understanding
    if choices is None:choices=person_search.current_choices(store,u)
    raw=u['source_text']
    plain=understanding.plain(u) if choices else raw
    terms=store.terms(u['book']) if progress is None else progress.applicable(raw,plain)
    result=conflicts(raw,text,terms)
    expected={}
    for term in terms:
        if term.get('kind')=='人物':
            for source,target in mappings(term):expected.setdefault(source,set()).add(target)
    # Apply only source-grounded machine forms whose scope/reveal/dependencies
    # remain valid. Human forms above take precedence; never mutate the catalog.
    import name_rules,person_context
    unit=dict(u,unit_id=u['id'],proposed_translation=text)
    machine_rules=name_rules.effective(store,u['book'],[unit]) if rules is None else rules
    projection=person_context.project([], [unit], 'verify', machine_rules=machine_rules) if machine_rules else None
    for form in projection['name_forms'] if projection else ():
        if form['source'] in expected:continue
        expected[form['source']]={form['target']}
        if form['target'] not in text:
            result.append({'source':form['source'],'targets':[form['target']],
                           'reason':'本位置適用的機器核准稱呼未出現，需依原文核對；不自動全域替換',
                           'mentions':[{'start_cp':m['start_cp'],'end_cp':m['end_cp']} for m in projection['mentions'] if form['id'] in m['form_refs']]})
    if access is not None:variants={}
    elif progress is not None:variants={s:set(ts) for s,ts in progress.observed.items() if s in raw}
    else:variants={r['source']:set(r['targets']) for r in ledger(store,u['book'],raw)}
    if not (terms or variants or hints or machine_rules or choices):return []
    for h in hints:
        if h.get('source') and h.get('target'):variants.setdefault(h['source'],set()).add(h['target'])
    relevant=matched_sources(u['source_text'],set(expected)|set(variants))
    # Do not count a shorter spelling inside an approved full name as a rogue name.
    allowed={t for s in relevant for t in expected.get(s,())}
    remainder=text
    if allowed:remainder=re.sub('|'.join(re.escape(t) for t in sorted(allowed,key=len,reverse=True)),lambda m:'\0'*len(m.group()),text)
    seen={r['source'] for r in result}
    for source in sorted(relevant):
        if source in seen:continue
        targets=variants.get(source,set())
        if source in expected:
            observed=[t for t in targets if len(t)>=2 and t not in allowed and t in remainder]
            if observed:result.append({'source':source,'targets':sorted(expected[source]),'observed':'／'.join(sorted(observed)),'reason':'譯稿含未核准的不同譯名'})
        elif len(targets)>1 and any(t in text for t in targets):
            result.append({'source':source,'targets':sorted(targets),'reason':'同一原表記出現多個未核准譯名，需確認對應，不能擅選本名'})
    import name_alignment
    if choices:
        unit=dict(unit,source_text=plain)
        # Effective rules use the raw EPUB view. Editorial choices use the
        # normalized view, so move the eligibility boundary along with it.
        def normalize(entry):
            if entry['unit_id']!=u['id']:return entry
            prefix=understanding.plain(dict(u,source_text=raw[:entry['minimum_cp']]))
            return dict(entry,minimum_cp=len(prefix))
        machine_rules=[dict(rule,eligible_mentions=[normalize(e) for e in rule['eligible_mentions']])
                       for rule in machine_rules]
    all_forms=person_context.project(terms,[unit],'verify',machine_rules=machine_rules)
    if choices:all_forms['confirmed_occurrences']=choices
    scope=None
    if u.get('boundaries') and (all_forms['mentions'] or choices):
        import scoped_names
        scope=scoped_names.context(store,u,text,machine_rules,bool(choices))
    alignment=name_alignment.inspect(all_forms,u['id'],text,unit['source_text'],scope=scope)
    if choices:
        # Replace spelling-wide warnings only if every use of that spelling
        # has its own editorial decision. Other homonyms still need review.
        explicit={(c['start_cp'],c['end_cp']) for c in choices}
        resolved={c['source'] for c in choices if all(m.span() in explicit for m in re.finditer(re.escape(c['source']),unit['source_text']))}
        result=[r for r in result if r['source'] not in resolved]
    existing={r['source'] for r in result}
    result.extend(r for r in name_alignment.findings(alignment)
                  if r['source'] not in existing or r['source'] in alignment.get('position_review',[]))
    return name_alignment.filter_saved(store,u['id'],u['source_text'],text,result,approvals=approvals)

def propose(store,u,request,signals,text,state='pending'):
    """Grounded initial names remain editable proposals, never approved terms."""
    for name in signals.get('names',[]):
        if name['target'] not in text:continue
        if any((name['source'],name['target']) in mappings(t) for t in store.terms(u['book'])):continue
        if store.db.execute('SELECT 1 FROM catalog_proposals WHERE book=? AND source=? AND target=?',(u['book'],name['source'],name['target'])).fetchone():continue
        store.db.execute('INSERT INTO catalog_proposals(id,book,unit,request,source,category,target,aliases,evidence,reason,created,state) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
            (uid(),u['book'],u['id'],request,name['source'],'人物',name['target'],dumps([]),name['evidence'],'模型辨識候選，身分與稱呼尚待確認',time.time(),state))


def introduced(store,u,before,after):
    old=check(store,u,before);new=check(store,u,after)
    def signature(c):return json.dumps(c,ensure_ascii=False,sort_keys=True)
    previous={signature(c) for c in old}
    result=[]
    for c in new:
        variants=c.get('observed','').split('／') if c.get('observed') else c['targets'] if '未核准譯名' in c['reason'] else []
        if signature(c) not in previous or any(after.count(v)>before.count(v) for v in variants):result.append(c)
    return result
