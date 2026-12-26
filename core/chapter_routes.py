"""Host-only paragraph routing. The run freezes decisions, never the sample text."""
from contextlib import contextmanager
from contextvars import ContextVar
import json
import re

import chapter_labels
import model_routes
import language_signals
from store import Conflict, dumps

LANGUAGES = ('ja','zh-Hans','zh-Hant')
LOCAL = ('zh-Hans','zh-Hant')


def validate_overrides(values):
    if (not isinstance(values,dict) or len(values)>10000 or
            any(not isinstance(k,str) or not re.fullmatch(r'0|[1-9][0-9]{0,7}',k)
                or v not in LANGUAGES for k,v in values.items())):
        raise ValueError('章節語言設定無效。')


def _classify(samples, declared):
    verdict = language_signals.scan(samples)
    label, confidence = _decision(verdict, declared, declared)
    return label, confidence, [x['text'] for x in language_signals.excerpts(samples,verdict['hits'])]


def _decision(verdict, declared, book_language):
    label,confidence=verdict['detected'],verdict['confidence']
    if label not in LANGUAGES or any(lang in LANGUAGES and lang!=label
                                    for lang in (declared,book_language)):
        confidence='low'
    return label,confidence


def _paragraphs(store,bid,chapter):
    # 0.24.0 and earlier already retained the individual source texts.
    # Do not split on newlines: a single TXT/EPUB paragraph can contain them.
    for row in store.db.execute("""SELECT data FROM units WHERE book=? AND chapter=?
        AND id NOT IN (SELECT member FROM unit_groups) ORDER BY ordinal""",(bid,chapter)):
        unit=json.loads(row[0])
        for part in unit.get('parts') or [unit]:
            yield part['source_text']


def _index(store,bid):
    row=store.db.execute('SELECT language,chapters FROM books WHERE id=?',(bid,)).fetchone()
    if not row:
        raise ValueError('書籍不存在。')
    # Source text is immutable. A layout rebuild replaces the chapter metadata.
    # Cache only verdicts/positions, not prose or any user's routing choices.
    cache=vars(store).setdefault('_language_index',{})
    key=(row[0],row[1])
    if bid in cache and cache[bid][0]==key:
        return cache[bid][1]
    index={}
    for meta in json.loads(row[1]):
        chapter=meta['id']
        verdict=meta.get('route_scan',{})
        if verdict.get('version')!=language_signals.VERSION:
            verdict=language_signals.scan(_paragraphs(store,bid,chapter))
        if not verdict['paragraphs']:
            continue
        declared=meta.get('language')
        if declared not in LANGUAGES:
            declared=row[0]
        label,confidence=_decision(verdict,declared,row[0])
        index[chapter]=dict(chapter=chapter,declared=declared,detected=label,
                            confidence=confidence,hits=verdict['hits'])
    if len(cache)>=4:
        cache.pop(next(iter(cache)))
    cache[bid]=(key,index)
    return index


def catalog(store,bid,chosen=None):
    selected=None if chosen is None else set(chosen)
    out=[]
    for chapter,verdict in _index(store,bid).items():
        if selected is not None and chapter not in selected:
            continue
        row=dict(verdict)
        hits=row.pop('hits')
        evidence=[] if row['confidence']=='high' else list(language_signals.excerpts(
            _paragraphs(store,bid,chapter),hits))
        out.append(dict(row,samples=[x['text'] for x in evidence],evidence=evidence))
    return out


def choices(store,bid,chosen,overrides):
    validate_overrides(overrides)
    index=_index(store,bid)
    routes={}
    for chapter in chosen:
        if chapter not in index:
            raise Conflict('章節已變更，請重新核對語言。')
        row=index[chapter]
        k=str(chapter)
        if k in overrides:
            routes[k]=overrides[k]
        elif row['confidence']=='high' and row['detected'] in LANGUAGES:
            routes[k]=row['detected']
    return routes


def resolve(store,bid,chosen,overrides):
    routes=choices(store,bid,chosen,overrides)
    for chapter in chosen:
        if str(chapter) not in routes:
            raise ValueError(f'{chapter_labels.quoted(store,bid,chapter)}語言混合、信心不足或與標示不同，請先查看樣本並指定語言。')
    return routes


_preview = ContextVar('chapter_routes_preview', default=None)


def automatic(profile, body):
    # Only pre-0.24 callers can omit the language gate. Settings on a resumed
    # job always come from the immutable snapshot, never from this endpoint.
    return 'language_overrides' in body or profile.get('profile_role') == 'translation'


def remember(store,bid,routes):
    """Freeze local chapters in the same transaction as the work request."""
    for chapter,language in routes.items():
        if language in LOCAL:
            store.db.execute('INSERT OR IGNORE INTO local_chapter_routes VALUES(?,?)',(bid,int(chapter)))
        else:
            store.db.execute('DELETE FROM local_chapter_routes WHERE book=? AND chapter=?',(bid,int(chapter)))


@contextmanager
def preview_scope(bid,routes):
    token=_preview.set((bid,routes))
    try:
        yield
    finally:
        _preview.reset(token)


def _saved(store,bid):
    row=store.db.execute("""SELECT json_extract(data,'$.language_overrides') FROM project_sessions
        WHERE book=? AND kind='setup'""",(bid,)).fetchone()
    return json.loads(row[0]) if row and row[0] else {}


def record_choice(store,bid,routes,overrides):
    """The GUI normally saved these already. Preserve an explicit API choice
    too, never treating a legacy automatic snapshot as permission to share."""
    if not overrides:
        return
    saved=_saved(store,bid)
    changed={k:v for k,v in routes.items() if overrides.get(k)==v and saved.get(k)!=v}
    if not changed:
        return
    import time
    value=dumps({**saved,**changed})
    store.db.execute("""INSERT INTO project_sessions(book,kind,data,version,updated)
        VALUES(?,'setup',json_object('language_overrides',json(?)),1,?)
        ON CONFLICT(book,kind) DO UPDATE SET data=json_set(data,'$.language_overrides',json(?)),
        version=version+1,updated=excluded.updated""",(bid,value,time.time(),value))


def excluded(store,bid,before):
    """An unreviewed chapter cannot become background for another request."""
    if not before:
        return set()
    index=_index(store,bid)
    saved=_saved(store,bid)
    hidden={n for n,row in index.items() if n<before and
            (row['confidence']!='high' or row['detected']!='ja') and saved.get(str(n))!='ja'}
    hidden.update(r[0] for r in store.db.execute(
        'SELECT chapter FROM local_chapter_routes WHERE book=? AND chapter<?',(bid,before)))
    hidden.update(int(k) for k,v in saved.items() if v in LOCAL and int(k)<before)
    pending=_preview.get()
    if pending and pending[0]==bid:
        for k,v in pending[1].items():
            if int(k)<before:
                if v in LOCAL:
                    hidden.add(int(k))
                else:
                    hidden.discard(int(k))
    return hidden


def require_model(store,bid,chapters):
    targets=set(chapters)
    if not targets:
        return
    if any(type(c) is not int or c<0 for c in targets) or not targets.issubset(_index(store,bid)):
        raise Conflict('找不到派送章節，請重新確認範圍。')
    blocked=targets & excluded(store,bid,max(targets)+1)
    if blocked:
        raise Conflict(f'{chapter_labels.quoted(store,bid,min(blocked))}限本機或尚未確認語言。請在翻譯範圍逐章指定語言後再開始。')


def guard_packet(store,bid,snapshot,anchor):
    """Last gate for frozen, resumed and multi-chapter payloads and MCP reads."""
    import context_access,reference_delivery
    if snapshot.get('_volume_grant'):
        import hierarchy_context
        hierarchy_context.verify(store,snapshot)
    reference_delivery.guard(store,bid,snapshot,anchor)
    row=store.db.execute('SELECT chapter FROM units WHERE id=? AND book=?',(anchor,bid)).fetchone()
    if not row:
        raise Conflict('找不到派送章節。')
    targets={row[0]}
    for kind in ('source_chapters','draft_chapters','readonly_context'):
        targets.update(c['chapter'] for c in snapshot.get(kind,[]) if 'chapter' in c)
    # Older checkpoints can contain supplementary source IDs not listed in
    # the visible window. Resolve those against this book before any read.
    ids=set(snapshot.get('_sources',{}))
    ids.update(snapshot.get('source_hashes',{}))
    ids.update(snapshot.get('analysis_window',{}).get('recoverable_source_ids',[]))
    if ids:
        actual=store.rows('SELECT id,chapter FROM units WHERE book=? AND id IN (SELECT value FROM json_each(?))',
                          (bid,dumps(list(ids))))
        if len(actual)!=len(ids):
            raise Conflict('補讀原文不屬於這本書或來源已改變。')
        targets.update(r['chapter'] for r in actual)
    require_model(store,bid,targets)
    if 'draft_chapters' in snapshot:
        context_access.check_snapshot(store,bid,snapshot)
        return
    if 'source_chapters' in snapshot:
        return
    access=context_access.scope(store,bid,targets)
    previous=snapshot.get('previous_chapter_summary')
    if previous:
        context_access.require(access,[previous])
        context_access.require(access,[{'chapter':n} for n in previous.get('scope_chapters',[])])
    human=snapshot.get('human_checked_context',{})
    context_access.require(access,human.get('items',[]) if isinstance(human,dict) else human)
    if snapshot.get('name_consistency_context',{}).get('observed_forms'):
        raise Conflict('舊工作含沒有章節權限的稱呼，請重新準備上下文。')


def local(profiles,chapter):
    return profiles.get('chapter_languages',{}).get(str(chapter)) in LOCAL


def routed(profiles):
    return bool(profiles.get('chapter_languages'))


def local_only(profiles):
    return routed(profiles) and all(v in LOCAL for v in profiles['chapter_languages'].values())


def translation(original, language):
    if language not in LOCAL:
        return original
    # A local conversion does not inherit a URL, key, model, remote prompt, or effort.
    config=dict(backend='convert',model='',language=language,local_only=True,task='translate',
                conversion_policy=original.get('conversion_policy','taiwan_phrases'),
                draft_policy=original.get('draft_policy','reuse'),output_mode='legacy')
    config.update(model_routes.describe('translation',config))
    return config


def finish(store,run,row,language):
    """Local delivery is neither a machine verification nor human finalization."""
    rows=store.rows('''SELECT id,selected,version,locked FROM units WHERE book=? AND chapter=?
                        AND id NOT IN (SELECT member FROM unit_groups) ORDER BY ordinal''',
                    (run['book'],row['chapter']))
    spec=json.loads(run['config']).get('unit_scope',{}).get(str(row['chapter']))
    if spec:
        rows=[u for u in rows if u['id'] in spec['units']]
    import work_obligations
    _,waiting,_=work_obligations.scope(store,run,row['chapter'])
    rows=[u for u in rows if u['id'] not in waiting]
    missing=[u['id'] for u in rows if not u['selected'] and not (spec and u['id'] in spec['pieces'])]
    basis=[{k:store.unit(u['id'])[k] for k in ('id','selected','version','source_sha256')} for u in rows]
    result=dict(local_language=language,local_basis=basis,limited=bool(spec),workflow={'audit':False,'recheck':False},
                review_mode='human',machine_warnings=[],applied=[],reused_units=[],
                pending_units=missing,pending_relationships=[],locked=[u['id'] for u in rows if u['locked']],
                machine_reviewed_graph={},cross_chapter_conflict=False)
    work_obligations.attach(store,run,row,result)
    store.db.execute("""UPDATE pipeline_chapters SET stage='done',state=?,result=?,error=NULL
                        WHERE run=? AND chapter=?""",
                    ('needs_attention' if missing or waiting else 'completed',dumps(result),run['id'],row['chapter']))
