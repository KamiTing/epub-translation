"""Host-owned reading order, shared by planning, search and restored requests."""
import hashlib
import json

from store import Conflict, dumps


def digest(value):
    return hashlib.sha256(dumps(value).encode()).hexdigest()


def chapters(snapshot):
    return sorted({c['chapter'] for c in snapshot.get('draft_chapters',[])})


def scope(store, book, selected):
    """Cross-chapter background stops *before* the earliest recipient.

    A volume edit can exclude earlier material, never authorize later text.
    Extras, front matter and afterwords have no proven narrative ordering.
    """
    row = store.db.execute('SELECT language,chapters FROM books WHERE id=?',(book,)).fetchone()
    if not row or not selected:
        raise Conflict('找不到本次上下文的章節範圍')
    meta = json.loads(row[1])
    if any(type(n) is not int or n<0 or n>=len(meta) or meta[n]['id']!=n for n in selected):
        raise Conflict('章節順序與已存範圍不符')
    target = sorted(set(selected))
    def body(c):
        return c.get('role','body')=='body'
    before = target[0] if all(body(meta[n]) for n in target) else 0
    import chapter_routes
    local_only = chapter_routes.excluded(store,book,before)
    if before:
        import hierarchy_context,volume_plan
        volumes=volume_plan.view(store,book,include_signals=False,chapters=meta)
        local_only=set(local_only)|hierarchy_context.visible_background(meta,target,volumes)
    excluded = [c['id'] for c in meta[:before] if not body(c) or c['id'] in local_only]
    branch = [[c['id'],c.get('source_section',c.get('path')),c.get('role'),c.get('language')]
              for c in meta[:max(target)+1]]
    return dict(version='reading_scope.v1',book=book,language=row[0],targets=target,
                before=before,excluded=excluded,branch=digest(branch))


def allowed(access, chapter):
    return (type(chapter) is int and 0<=chapter<access['before']
            and chapter not in access['excluded'])


def sql(access, column='chapter'):
    """Only trusted application column names are supplied to this helper."""
    clause = f'{column}>=0 AND {column}<?'
    args = [access['before']]
    if access['excluded']:
        clause += f' AND {column} NOT IN (SELECT value FROM json_each(?))'
        args.append(dumps(access['excluded']))
    return clause,args


def require(access, items):
    if any(not isinstance(item,dict) or not allowed(access,item.get('chapter')) for item in items):
        raise Conflict('舊資料含目前不可見的章節，請重新準備上下文')


def approved_summaries(contexts, access):
    # Per-chapter summaries embedded in multi-chapter analyses may have been
    # written with information from the last chapter in that analysis.
    return {int(k):v for k,v in contexts.items() if allowed(access,int(k))
            and all(allowed(access,n) for n in v.get('scope_chapters',[int(k)]))}


def check_snapshot(store, book, snapshot, *, history=False):
    """Share visibility rules with historical votes without rebuilding their own projections.

    Live delivery also checks the current memory contents. Those projections call
    current_review themselves, so history must check frozen scope, not recurse.
    """
    if snapshot.get('_volume_grant'):
        import hierarchy_context
        hierarchy_context.verify(store,snapshot)
    if 'draft_chapters' not in snapshot:
        return
    if snapshot.get('_book',book)!=book:
        raise Conflict('上下文不屬於本次工作')
    human = snapshot.get('human_checked_context',{})
    confirmed = human.get('items',[]) if isinstance(human,dict) else human
    # An isolated review has no cross-chapter dependencies. In particular
    # do not rebuild language and volume indexes for each legacy suggestion.
    from memory_events import directory_chapters
    offered=directory_chapters(snapshot.get('machine_context_coverage'))
    if history and not (confirmed or offered or snapshot.get('machine_reviewed_context') or snapshot.get('_memory_catalog')):
        return
    access = scope(store,book,chapters(snapshot))
    require(access,snapshot.get('machine_reviewed_context',[]))
    require(access,confirmed)
    require(access,[{'chapter':n} for n in offered])
    if confirmed and not history:
        import review_state
        active = review_state.human_context(store,book,access['before']-1,access=access,uncapped=True)
        if any(item not in active['items'] for item in confirmed):
            raise Conflict('人工核准資料已更新，請重新準備上下文')
    # Legacy queued packets may predate the scoped name ledger.
    for group in ('draft_chapters','readonly_context'):
        if any(u.get('name_consistency_context',{}).get('observed_forms')
               for c in snapshot.get(group,[]) for u in c.get('units',[])):
            raise Conflict('舊工作含沒有揭露位置的稱呼，請重新準備上下文')
    ref = snapshot.get('_memory_catalog')
    if ref and ref.get('scope')!=digest(access):
        raise Conflict('本次記憶目錄缺少相符的閱讀權限，請重新準備上下文')
    if history:
        if (offered or snapshot.get('machine_reviewed_context')) and not ref:
            raise Conflict('記憶無可驗證的目錄，請重新準備上下文')
        return
    if ref and (offered or snapshot.get('machine_reviewed_context') or snapshot.get('_read_memory_chapters')):
        import memory_pages
        _,entries = memory_pages.catalog(store,snapshot)
        selected = offered|{m['chapter'] for m in snapshot.get('machine_reviewed_context',[])}|set(snapshot.get('_read_memory_chapters',[]))
        originals = [m for m in entries if m['chapter'] in selected]
        if {m['chapter'] for m in originals}!=selected:
            raise Conflict('記憶缺少來源版本')
        memory_pages.validate_current(store,snapshot,originals)
    elif offered or snapshot.get('machine_reviewed_context'):
        raise Conflict('記憶無可驗證的目錄，請重新準備上下文')
