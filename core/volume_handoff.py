"""E02. One workflow, one book. Editorial groups never change execution order."""
import json
import time

import context_access
import volume_plan
from store import Conflict, dumps


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS pipeline_volumes(
        run TEXT PRIMARY KEY, plan TEXT NOT NULL, pause_before INTEGER)""")
    db.execute("""CREATE TABLE IF NOT EXISTS pipeline_handoffs(
        run TEXT, first_chapter INTEGER, volume TEXT, chapter INTEGER,
        checks TEXT NOT NULL, checked REAL, PRIMARY KEY(run,first_chapter))""")


def plan(store, book, selected):
    """A,B,A is three visits, not permission to send the end of A first."""
    meta = json.loads(store.db.execute('SELECT chapters FROM books WHERE id=?', (book,)).fetchone()[0])
    volumes = volume_plan.view(store,book,include_signals=False,chapters=meta,strict=True)
    by_chapter = {n:v for v in volumes for n in v['chapters']}
    visits, sources = [], []
    for n in sorted(selected):
        if n not in by_chapter or meta[n]['id'] != n:
            raise Conflict('章節來源已變更，請重選工作範圍')
        v = by_chapter[n]
        sources.append([n,volume_plan.anchor(meta[n])])
        if not visits or visits[-1]['id'] != v['id']:
            visits.append(dict(id=v['id'],title=v['title'],chapters=[]))
        visits[-1]['chapters'].append(n)
    # Labels and unaccepted suggestions have no bearing on disclosure.
    # Reordering an earlier, unselected volume may change what the last
    # recipient can see even if every selected chapter kept its volume ID.
    through = sources[-1][0] if sources else -1
    boundaries = [[v['id'],[n for n in v['chapters'] if n <= through]] for v in volumes]
    revision = context_access.digest([book,sources,[b for b in boundaries if b[1]]])
    return dict(revision=revision,sources=sources,visits=visits)


def save(store, run, value):
    store.db.execute('INSERT INTO pipeline_volumes(run,plan) VALUES(?,?)', (run,dumps(value)))


def load(store, run):
    row = store.db.execute('SELECT plan,pause_before FROM pipeline_volumes WHERE run=?',(run,)).fetchone()
    return (json.loads(row[0]),row[1]) if row else (None,None)


def pending(store, run):
    return [r[0] for r in store.db.execute(
        "SELECT chapter FROM pipeline_chapters WHERE run=? AND stage!='done' ORDER BY chapter",(run,))]


def next_boundary(visits, remaining):
    if not remaining:
        return None
    here = next(v for v in visits if remaining[0] in v['chapters'])
    return next((n for n in remaining if n > here['chapters'][-1]),None)


def require_resolved(store, run):
    from repair_policy import blocked
    if blocked(store,run):
        raise Conflict('前一筆派送仍未確認。請先檢查派送紀錄並查回結果，未重新派送。')


def prepare(store, run, confirmation):
    """Called inside the launch transaction, after checking the saved profiles."""
    key = run['id']
    numbers = [r[0] for r in store.db.execute('SELECT chapter FROM pipeline_chapters WHERE run=?',(key,))]
    current = plan(store,run['book'],numbers)
    saved, stop = load(store,key)
    if saved and saved['sources'] != current['sources']:
        raise Conflict('來源章節已變更，請結束工作並重選範圍。已保存的譯稿會保留。')
    if len(current['visits']) > 1 or (saved and len(saved['visits']) > 1):
        require_resolved(store,key)
    if not saved:  # Pre-E02. Only the original chapter rows are authoritative.
        save(store,key,current)
    elif saved['revision'] != current['revision']:
        if confirmation != current['revision']:
            raise Conflict('分卷已變更，請確認最新分卷後再繼續。原章節及段落範圍不變。')
        store.db.execute('UPDATE pipeline_volumes SET plan=?,pause_before=NULL WHERE run=?',(dumps(current),key))
        store.db.execute('DELETE FROM pipeline_handoffs WHERE run=?',(key,))
        store.event('pipeline.volumes_confirmed',dict(run=key,chapters=sorted(numbers)))
    elif stop is not None:
        # A manual pause or restart exactly on the scheduled boundary already
        # achieved that stop. A restart earlier must preserve the pending stop.
        todo = pending(store,key)
        if not todo or todo[0] >= stop:
            store.db.execute('UPDATE pipeline_volumes SET pause_before=NULL WHERE run=?',(key,))
    if saved and saved['revision'] == current['revision'] and saved['visits'] != current['visits']:
        # Cosmetic renames refresh the display, leaving the cursor and stop intact.
        store.db.execute('UPDATE pipeline_volumes SET plan=? WHERE run=?',(dumps(current),key))
    return current['visits']


def set_pause(store, run, chapter):
    saved,_ = load(store,run)
    if not saved or len(saved['visits']) < 2:
        raise Conflict('此工作沒有下一卷')
    if chapter is not None and (type(chapter) is not int or
                               chapter != next_boundary(saved['visits'],pending(store,run))):
        raise Conflict('進度已改變，請確認目前所在卷次')
    store.db.execute('UPDATE pipeline_volumes SET pause_before=? WHERE run=?',(chapter,run))


def enter(store, run, chapter, profiles, visit):
    """Hold the cursor before any stage. No prompt, no grant or copied memory is reusable."""
    key,book = run['id'],run['book']
    require_resolved(store,key)
    stop = store.db.execute('SELECT pause_before FROM pipeline_volumes WHERE run=?',(key,)).fetchone()[0]
    if stop is not None and chapter >= stop:
        store.db.execute('UPDATE pipeline_volumes SET pause_before=NULL WHERE run=?',(key,))
        store.db.execute("UPDATE book_pipelines SET state='paused',error=NULL WHERE id=?",(key,))
        return False

    import book_pipeline, chapter_routes, hierarchy_context, reference_delivery
    local = chapter_routes.local(profiles,chapter)
    checks = dict(local=local,prior=0,memory_chapters=0,guidance=[])
    if not local:
        # Work obligations and each actual packet still authorize their own
        # targets. This check cannot make a local-only chapter model-visible.
        access = context_access.scope(store,book,[chapter])
        checks['prior'] = access['before'] - len(access['excluded'])
        if checks['prior']:
            active = book_pipeline.memory(store,book,access=access)
            checks['memory_chapters'] = sum(bool(book_pipeline.items(m['graph'])) for m in active)
        for stage in book_pipeline.workflow_policy.stages(profiles.get('workflow')):
            if stage == 'apply':
                continue
            cfg = book_pipeline.profile_for_stage(profiles,stage)
            remote = (reference_delivery.review_destination(store,book,dict(cfg,_pipeline_id=key))
                      if stage == 'understand' else reference_delivery.is_remote(cfg))
            if cfg.get('backend') != 'convert' and hierarchy_context.resolve(store,book,[chapter],remote):
                checks['guidance'].append(stage)
    store.db.execute('INSERT OR REPLACE INTO pipeline_handoffs VALUES(?,?,?,?,?,?)',
                     (key,visit['chapters'][0],visit['id'],chapter,dumps(checks),time.time()))
    return True


def describe(store, run):
    saved,stop = load(store,run['id'])
    if not saved:
        return None
    rows = {r['chapter']:r for r in run['chapters']}
    todo = [n for n,r in rows.items() if r['stage'] != 'done']
    changed = None
    value = saved
    if run['state'] == 'paused':
        try:
            current = plan(store,run['book'],rows)
            if current['sources'] != saved['sources']:
                raise Conflict('來源章節已變更，請結束工作並重選範圍。')
            if current['revision'] != saved['revision']:
                changed = current['revision']
            value = current
        except Conflict as e:
            return dict(error=str(e),visits=[])
    if len(value['visits']) < 2 and not changed:
        return None
    records = {r['first_chapter']:r for r in store.rows(
        'SELECT * FROM pipeline_handoffs WHERE run=?',(run['id'],))} if not changed else {}
    visits = []
    for group in value['visits']:
        numbers = group['chapters']
        finished = [rows[n] for n in numbers if rows[n]['stage'] == 'done']
        checked = records.get(numbers[0])
        visits.append(dict(group,done=len(finished),
                           attention=sum(r['state'] != 'completed' for r in finished),
                           current=bool(todo and todo[0] in numbers),
                           checked_at=checked['chapter'] if checked else None,
                           checks=json.loads(checked['checks']) if checked else None))
    return dict(visits=visits,confirmation=changed,pause_before=None if changed else stop,
                next_boundary=next_boundary(visits,todo))


def check_draft(store, request, snap):
    # Recovered draft answers can predate a revocation or an editorial move.
    # Recheck the material actually supplied, not unrelated newer chapters.
    previous = snap.get('previous_chapter_summary')
    human = snap.get('human_checked_context') or {}
    people = human.get('items',[]) if isinstance(human,dict) else human
    if not previous and not people:
        return
    row = store.db.execute('''SELECT j.book,u.chapter FROM requests r JOIN jobs j ON j.id=r.job
        JOIN units u ON u.id=r.unit AND u.book=j.book WHERE r.id=?''',(request,)).fetchone()
    if not row:
        raise Conflict('找不到原始章節，未套用舊回覆')
    book,chapter = row
    access = context_access.scope(store,book,[chapter])
    if previous:
        import understanding
        approved = understanding.approved_context(store,book,access=access)
        active = approved.get(str(previous['chapter']))
        if (not active or previous['summary'] != active['chapter_summary']
                or previous.get('scope_chapters') != active['scope_chapters']):
            raise Conflict('前情摘要已變更或不再可見，未套用舊回覆')
    if people:
        import review_state
        current = review_state.human_context(store,book,access['before']-1,access=access)
        if any(p not in current['items'] for p in people):
            raise Conflict('已確認的人物關係或可見範圍已變更，未套用舊回覆')
