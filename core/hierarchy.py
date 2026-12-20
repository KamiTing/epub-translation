"""Four stable navigation levels over immutable TWBook and legacy anchors.

A work is a storage boundary, not an extra editorial level. Only fetch source
positions for the chapter being opened. Never copy book prose into tree state.
"""
import hashlib
import json
from collections import defaultdict

import context_positions
import progress_cache
import review_state
import volume_plan
from store import Conflict, dumps


def key(kind,*parts):
    return kind+'_'+hashlib.sha256(dumps(parts).encode()).hexdigest()[:32]


def chapter_id(book,section):
    return key('ch',book,section)


def paragraph_id(book,section,block):
    return key('p',book,section,block)


def parent_series(store,book):
    row=store.db.execute("""SELECT s.id,s.title,b.volume_order,b.kind FROM series_books b
        JOIN series s ON s.id=b.series WHERE b.book=?""",(book,)).fetchone()
    if row:
        return dict(row,standalone=False)
    row=store.db.execute('SELECT title FROM books WHERE id=?',(book,)).fetchone()
    if row is None:
        raise ValueError('找不到作品')
    return dict(id=key('work',book),title=row[0],volume_order=1,kind='main',standalone=True)


def open_issues(projection):
    return [i for i in projection['issues'] if i['state'] in ('open','stale')]


def _stats(chapters,pending):
    def count(k):
        return sum(c.get(k,0) for c in chapters)
    return dict(chapters=len(chapters),units=count('units'),paragraphs=count('paragraphs'),
                translated=count('translated'),human_verified=count('human_verified'),
                translated_paragraphs=count('translated_paragraphs'),partial_saved=count('partial_saved'),
                complete=sum(bool(c.get('workflow_complete')) for c in chapters),
                pending=len(pending),missing=count('missing'))


def _work(store,book):
    projection=review_state.projection(store,book)
    row=store.db.execute('SELECT title,chapters FROM books WHERE id=?',(book,)).fetchone()
    source=json.loads(row['chapters'])
    layout=volume_plan.view(store,book,chapters=source,include_signals=False)
    info={c['id']:c for c in projection['chapters']}
    sections={c['id']:volume_plan.anchor(c) for c in source}
    if len(set(sections.values()))!=len(source):
        raise Conflict('來源章節位置重複，請先確認目錄')
    issues=defaultdict(set)
    for item in open_issues(projection):
        for n in item.get('chapters',[item['chapter']]):
            issues[n].add(item['id'])
    parent=parent_series(store,book)
    volumes=[]
    ordered=[]
    for index,v in enumerate(layout,1):
        rows=[]
        pending=set()
        for n in v['chapters']:
            c=info[n]
            row_info={k:c.get(k,0) for k in ('title','units','translated','missing','human_verified',
                                             'workflow_complete','machine_warnings','pending',
                                             'translated_paragraphs','partial_saved')}
            rows.append(dict(row_info,id=chapter_id(book,sections[n]),section=sections[n],
                         volume=v['id'],number=n,order=len(rows)+1,paragraphs=c['paragraphs']))
            pending.update(issues[n])
        volumes.append(dict(id=v['id'],title=v['title'],book=book,work_title=row[0],order=index,
                            series=parent['id'],work_order=parent['volume_order'],kind=parent['kind'],
                            unassigned=v['title']=='未分卷',chapters=rows,progress=_stats(rows,pending)))
        ordered.extend(rows)
    # A display-only rename cannot change what the user selected.
    stamp=key('tree',book,parent['id'],parent['volume_order'],[(c['id'],c['number'],c['volume'],c['paragraphs']) for c in ordered])
    return dict(book=book,title=row[0],parent=parent,volumes=volumes,revision=stamp,
                progress=_stats(ordered,{i['id'] for i in open_issues(projection)}),
                status_revision=projection['status_revision'])


def tree(store,book,*,series=False):
    with progress_cache.snapshot(store):
        owner=parent_series(store,book)
        bids=[book]
        if series and not owner['standalone']:
            bids=[r[0] for r in store.db.execute(
                'SELECT book FROM series_books WHERE series=? ORDER BY volume_order',(owner['id'],))]
        works=[_work(store,b) for b in bids]
        totals={k:sum(w['progress'][k] for w in works) for k in works[0]['progress']}
        volumes=[v for w in works for v in w['volumes']]
        for i,v in enumerate(volumes,1):
            v['sequence']=i
        return dict(version='hierarchy.v1',id=owner['id'],title=owner['title'],standalone=owner['standalone'],
                    progress=totals,volumes=volumes,works=[{k:w[k] for k in ('book','title','revision','status_revision','progress')} for w in works],
                    revision=key('tree',[(w['book'],w['revision']) for w in works]))


def blocks(store,book,chapter):
    source,units,items=context_positions.load(store,book,chapter)
    section=volume_plan.anchor(source)
    lookup={u['id']:u for u in units}
    return section,lookup,[(paragraph_id(book,section,b.block),b) for b in items]


def paragraphs(store,book,chapter,offset=0,limit=50,anchor=None,ids=False):
    """Resolve a durable paragraph or a legacy unit cursor to its current page."""
    if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=100:
        raise ValueError('段落頁次無效')
    with progress_cache.snapshot(store):
        section,units,items=blocks(store,book,chapter)
        if anchor:
            at=next((i for i,(k,b) in enumerate(items) if k==anchor or b.unit==anchor),None)
            if at is None:
                raise Conflict('此段落已不在目前章節')
            offset=at//limit*limit
        data=review_state.projection(store,book)
        pending=defaultdict(set)
        for p in open_issues(data):
            for unit in review_state.affected_units(p):
                pending[unit].add(p['id'])
        owner=parent_series(store,book)
        volume=next(v['id'] for v in volume_plan.view(store,book,include_signals=False) if chapter in v['chapters'])
        idx=chapter_id(book,section)
        import paragraph_drafts
        partial={}
        rows=[]
        for i,(k,b) in enumerate(items[offset:offset+limit],offset+1):
            u=units[b.unit]
            if b.unit not in partial:
                partial[b.unit]=paragraph_drafts.current(store,u)
            saved=partial[b.unit].get(b.block)
            rows.append(dict(id=k,chapter=idx,partial_text=saved[0] if saved else None,order=i,unit=b.unit,unit_order=b.ordinal+1,block=b.block,
                grouped=len(u.get('parts') or [u]),snippet=b.text[:72],selected=b.revision,
                alignment=b.alignment,protection=b.protection,pending=len(pending[b.unit]),
                location=b.locate(0,len(b.text)),draft_range=[b.target_offsets[0],b.target_offsets[-1]+1] if b.target_offsets else None))
        return dict(book=book,series=owner['id'],volume=volume,chapter=idx,section=section,
                    number=chapter,total=len(items),offset=offset,items=rows,ids=[k for k,_ in items] if ids else None)


def _strings(value):
    if not isinstance(value,list) or len(value)>500000 or any(not isinstance(v,str) or not v or len(v)>128 for v in value):
        raise ValueError('勾選範圍無效')
    return set(value)


def select(store,tree_view,selection):
    """Resolve union, never expand an individual paragraph to its group.

    Cross-work selection returns one reviewed intent per work. Dispatch never
    obtains credentials for a different work through the hierarchy service.
    """
    if not isinstance(selection,dict) or set(selection)-{'revision','all','volumes','chapters','paragraphs'}:
        raise ValueError('選取內容無效')
    if selection.get('revision')!=tree_view['revision']:
        raise Conflict('目錄或分卷已變更，請重新選取範圍')
    whole=selection.get('all',False)
    if type(whole) is not bool:
        raise ValueError('系列選項無效')
    vids=_strings(selection.get('volumes',[]))
    chids=_strings(selection.get('chapters',[]))
    parts=selection.get('paragraphs',{})
    if not isinstance(parts,dict):
        raise ValueError('段落選項無效')
    parts={k:_strings(v) for k,v in parts.items()}
    lookup={c['id']:c for v in tree_view['volumes'] for c in v['chapters']}
    if not vids<={v['id'] for v in tree_view['volumes']} or not (chids|parts.keys())<=lookup.keys():
        raise Conflict('選取的章節或卷不屬於目前範圍')
    plans=[]
    for work in tree_view['works']:
        bid=work['book']
        chosen=set()
        limited={}
        target={}
        count=0
        for v in tree_view['volumes']:
            if v['book']!=bid:
                continue
            for c in v['chapters']:
                k,n=c['id'],c['number']
                pick_all=whole or v['id'] in vids or k in chids
                subset=parts.get(k)
                if not pick_all and not subset:
                    continue
                if not c['units']:
                    if subset:
                        raise Conflict('選取的段落已不存在')
                    continue
                if subset:
                    _,units,items=blocks(store,bid,n)
                    if not subset<={p for p,b in items}:
                        raise Conflict('段落不屬於指定章節')
                    if not pick_all and len(subset)<len(items):
                        picked=defaultdict(list)
                        for p,b in items:
                            if p in subset:
                                picked[b.unit].append(b.block)
                        groups={u:g for u,g in picked.items() if len(g)!=len(units[u].get('parts') or [u])}
                        limited[str(n)]=dict(units=list(picked),pieces=groups,paragraphs=len(subset))
                        target[k]=[p for p,b in items if p in subset]
                chosen.add(n)
                count+=limited.get(str(n),{}).get('paragraphs',c['paragraphs'])
        if chosen:
            own={v['id'] for v in tree_view['volumes'] if v['book']==bid}
            intent=dict(revision=work['revision'],chapters=[c['id'] for c in lookup.values()
                       if c['number'] in chosen and c['id'] not in target and c['volume'] in own],
                       paragraphs=target)
            plans.append(dict(book=bid,title=work['title'],chapters=sorted(chosen),unit_scope=limited,
                              paragraphs=count,selection=intent))
    if not plans:
        raise ValueError('請選擇至少一個有文字的段落')
    return plans


def for_book(store,book,selection):
    work=_work(store,book)
    return select(store,dict(revision=work['revision'],works=[work],volumes=work['volumes']),selection)[0]


def selected(scope,chapter,ids,*,whole_only=False):
    item=(scope or {}).get(str(chapter))
    if not item:
        return list(ids)
    wanted=set(item['units'])
    if not wanted<=set(ids):
        raise Conflict('儲存的段落已變更，請重新選取範圍')
    if whole_only:
        wanted.difference_update(item['pieces'])
    return [k for k in ids if k in wanted]


def chapter_units(store,book,chapter,scope=None,*,whole_only=False):
    ids=[r[0] for r in store.db.execute("""SELECT id FROM units WHERE book=? AND chapter=?
        AND id NOT IN (SELECT member FROM unit_groups) ORDER BY ordinal""",(book,chapter))]
    return selected(scope,chapter,ids,whole_only=whole_only)


def stats(store,bid,chapters,scope,value=None):
    projection=value or review_state.projection(store,bid)
    indices=set(chapters)
    ids=set()
    missing=0
    for n in indices:
        rows=dict(store.db.execute("""SELECT id,selected FROM units WHERE book=? AND chapter=?
            AND NOT EXISTS (SELECT 1 FROM unit_groups WHERE member=units.id)""",(bid,n)))
        pieces=scope.get(str(n),{}).get('pieces',{})
        for unit in selected(scope,n,rows):
            ids.add(unit)
            if rows[unit]:
                continue
            if unit in pieces:
                import paragraph_drafts
                if set(pieces[unit])<=paragraph_drafts.current(store,store.unit(unit)).keys():
                    continue
            missing+=1
    issues={i['id'] for i in open_issues(projection) if not ids.isdisjoint(review_state.affected_units(i)) or
            any(n in indices and str(n) not in scope for n in i.get('chapters',[i['chapter']]))}
    states=projection['_unit_states']
    return dict(units=len(ids),missing=missing,human_verified=sum(states[u]=='finalized' for u in ids),
                stale=sum(states[u]=='stale' for u in ids),pending=len(issues))


def selection_preview(store,book,body):
    with progress_cache.snapshot(store):
        view=tree(store,book,series=True)
        result=select(store,view,body)
        for item in result:
            item.update(stats(store,item['book'],item['chapters'],item.pop('unit_scope')))
        return dict(works=result,totals={k:sum(w[k] for w in result)
                    for k in ('paragraphs','units','missing','human_verified','stale','pending')})
