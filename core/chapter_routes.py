"""Host-only language sampling. The run freezes decisions, never the sample text."""
from contextlib import contextmanager
from contextvars import ContextVar
import json
import re

import model_routes
import series_source
from store import Conflict, dumps

LANGUAGES = ('ja','zh-Hans','zh-Hant')
LOCAL = ('zh-Hans','zh-Hant')
MASK = re.compile(r'\[\[[0-9a-f]{8}:\d+\]\]')


def validate_overrides(values):
    if (not isinstance(values,dict) or len(values)>10000 or
            any(not isinstance(k,str) or not re.fullmatch(r'0|[1-9][0-9]{0,7}',k)
                or v not in LANGUAGES for k,v in values.items())):
        raise ValueError('章節語言設定無效。')


def _classify(samples, declared):
    parts = [MASK.sub('',s).strip() for s in samples if s]
    if not parts:
        return 'und','low',[]
    # Compare the beginning, middle and end independently. A Japanese opening
    # must not silently route a Chinese afterword to the remote workflow.
    pieces = []
    for text in parts:
        if len(text)>360:
            start=len(text)//2-90
            pieces.extend((text[:180],text[start:start+180],text[-180:]))
        else:
            pieces.append(text)
    strong = {}
    for part in pieces:
        label,confidence,_=series_source.language([part])
        if confidence=='high':
            strong.setdefault(label,part)
    if len(strong)>1:
        return 'mixed','low',[t[:100] for t in strong.values()]
    label,confidence,examples=series_source.language(pieces)
    if label not in LANGUAGES or (declared in LANGUAGES and label!=declared):
        confidence='low'
    examples=examples or pieces
    return label,confidence,list(dict.fromkeys(x[:100] for x in (examples[0],examples[len(examples)//2],examples[-1])))


def catalog(store,bid,chosen=None):
    row=store.db.execute('SELECT language,chapters FROM books WHERE id=?',(bid,)).fetchone()
    if not row:
        raise ValueError('書籍不存在。')
    chapter_meta={c['id']:c for c in json.loads(row[1])}
    values={}
    selected='' if chosen is None else ' AND chapter IN (SELECT value FROM json_each(?))'
    args=(bid,) if chosen is None else (bid,dumps(chosen))
    for c in store.db.execute('''WITH ranked AS (
            SELECT id,chapter,row_number() OVER(PARTITION BY chapter ORDER BY ordinal) AS n,
                   count(*) OVER(PARTITION BY chapter) AS total
            FROM units WHERE book=? AND id NOT IN (SELECT member FROM unit_groups)'''+selected+''')
            SELECT ranked.chapter,json_extract(u.data,'$.source_text') FROM ranked
            JOIN units u ON u.id=ranked.id
            WHERE n<=3 OR abs(n-(total+1)/2)<=1 OR n>total-3 ORDER BY ranked.chapter,n''',args):
        values.setdefault(c[0],[]).append(c[1])
    out=[]
    for chapter,parts in values.items():
        meta=chapter_meta[chapter]
        declared=meta.get('language')
        if declared not in LANGUAGES:
            declared=row[0]
        label,confidence,examples=_classify(parts,declared)
        if row[0] in LANGUAGES and label!=row[0]:
            confidence='low'
        out.append(dict(chapter=chapter,declared=declared,detected=label,confidence=confidence,
                        samples=examples if confidence!='high' else []))
    return out


def resolve(store,bid,chosen,overrides):
    validate_overrides(overrides)
    routes={}
    for row in catalog(store,bid,chosen):
        k=str(row['chapter'])
        if k in overrides:
            routes[k]=overrides[k]
        elif row['confidence']=='high' and row['detected'] in LANGUAGES:
            routes[k]=row['detected']
        else:
            raise ValueError(f'第 {int(k)+1} 章語言混合、信心不足或與標示不同，請先查看樣本並指定語言。')
    if set(routes)!={str(c) for c in chosen}:
        raise Conflict('章節已變更，請重新核對語言。')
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


def excluded(store,bid,before):
    """Exclude local-only chapters before querying source-derived memories."""
    if not before:
        return set()
    hidden={r[0] for r in store.db.execute(
        'SELECT chapter FROM local_chapter_routes WHERE book=? AND chapter<?',(bid,before))}
    pending=_preview.get()
    if pending and pending[0]==bid:
        for k,v in pending[1].items():
            if v in LOCAL:
                hidden.add(int(k))
            else:
                hidden.discard(int(k))
    # A user's newly chosen local restriction also applies to earlier chapters
    # outside today's selection. Removing it alone cannot reauthorize an old job.
    for r in store.db.execute("""SELECT CAST(j.key AS INTEGER) FROM project_sessions s,
        json_each(s.data,'$.language_overrides') j WHERE s.book=? AND s.kind='setup'
        AND j.value IN ('zh-Hans','zh-Hant') AND CAST(j.key AS INTEGER)<?""",(bid,before)):
        hidden.add(r[0])
    return hidden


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
    missing=[u['id'] for u in rows if not u['selected']]
    basis=[{k:store.unit(u['id'])[k] for k in ('id','selected','version','source_sha256')} for u in rows]
    result=dict(local_language=language,local_basis=basis,workflow={'audit':False,'recheck':False},
                review_mode='human',machine_warnings=[],applied=[],reused_units=[],
                pending_units=missing,pending_relationships=[],locked=[u['id'] for u in rows if u['locked']],
                machine_reviewed_graph={},cross_chapter_conflict=False)
    store.db.execute("""UPDATE pipeline_chapters SET stage='done',state=?,result=?,error=NULL
                        WHERE run=? AND chapter=?""",
                    ('needs_attention' if missing else 'completed',dumps(result),run['id'],row['chapter']))
