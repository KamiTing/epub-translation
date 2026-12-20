"""Book and chapter change tokens, committed and rolled back with the affected rows.

The summary joins decisions across chapters, so a changed chapter always refreshes
the aggregate.  The expensive unit / finalization / name checks stay per chapter.
Use non-repeating tokens: a rolled-back savepoint followed by a different write
could otherwise reuse the same integer revision.
"""
from contextlib import contextmanager
from functools import cache
import json


def setup(store):
    import fact_memory, name_rules, person_search, name_alignment
    for module in (fact_memory, name_rules, person_search, name_alignment):
        module.setup(store)
    db = store.db
    import translation_coverage
    translation_coverage.setup(db)
    db.execute("""CREATE TABLE IF NOT EXISTS progress_versions(
        book TEXT NOT NULL, scope TEXT NOT NULL, token BLOB NOT NULL,
        PRIMARY KEY(book,scope)) WITHOUT ROWID""")
    db.execute("CREATE INDEX IF NOT EXISTS progress_revisions ON revisions(unit,created)")
    db.execute("CREATE INDEX IF NOT EXISTS progress_decisions ON human_decisions(book,created)")

    # Expressions below are fixed SQL, never supplied by a book or the client.
    # '*' covers shared glossary / name evidence. '+' only affects aggregates.
    dependencies = {
        'books': ('{r}.id', "'*'"),
        'volume_edits': ('{r}.book', "'+'"),
        'volume_guidance': ('{r}.book', "'+'"),
        'series_books': ('{r}.book', "'+'"),
        'series_work_editions': ('{r}.book', "'+'"),
        'workshop_layouts': ('{r}.book', "'+'"),
        'series_bindings': ('{r}.book', "'+'"),
        'series_source_rules': ('{r}.book', "'+'"),
        'reference_modes': ('{r}.book', "'+'"),
        'units': ('{r}.book', "'c'||{r}.chapter"),
        'term_name_forms': ('(SELECT book FROM terms WHERE id={r}.term)', "'*'"),
        'pipeline_chapters': ('(SELECT book FROM book_pipelines WHERE id={r}.run)', "'c'||{r}.chapter"),
        'pipeline_memory': ('{r}.book', "'c'||{r}.chapter"),
        'machine_name_rules': ('{r}.book', "'c'||{r}.chapter"),
        'review_findings': ('(SELECT book FROM chapter_reviews WHERE id={r}.review)', "'+'"),
        'human_decisions': ('{r}.book', """(SELECT 'c'||chapter FROM units
            WHERE book={r}.book AND id=CASE WHEN substr({r}.issue,1,5)='unit:'
            THEN substr({r}.issue,6) ELSE json_extract({r}.item,'$.unit_id') END)"""),
    }
    for op,r in [('INSERT','NEW'),('UPDATE','NEW'),('DELETE','OLD')]:
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS tc_language_{op} AFTER {op} ON project_sessions
            WHEN {r}.kind='setup' BEGIN
            INSERT INTO progress_versions VALUES({r}.book,'*',randomblob(16))
            ON CONFLICT(book,scope) DO UPDATE SET token=excluded.token; END""")
    for table in ('terms','chapter_reviews','catalog_proposals','fact_memories'):
        dependencies[table] = ('{r}.book', "'*'")
    for table in ('book_pipelines','understandings'):
        dependencies[table] = ('{r}.book', "'+'")
    for table in ('tc_decisions','revisions','unit_groups','human_unit_checks','person_occurrence_choices','name_alignment_reviews','paragraph_drafts'):
        key = '{r}.' + ('member' if table == 'unit_groups' else 'unit')
        dependencies[table] = (f'(SELECT book FROM units WHERE id={key})',
                               f"(SELECT 'c'||chapter FROM units WHERE id={key})")
    # A source or approval may be withdrawn in a different work or window.
    # Invalidate only aggregates that can depend on the changed series.
    for table in ('series_sources','series_claims','parallel_chapters','reference_examples'):
        for op,rows in [('INSERT',['NEW']),('UPDATE',['OLD','NEW']),('DELETE',['OLD'])]:
            body=''.join(f"""INSERT INTO progress_versions(book,scope,token)
                SELECT DISTINCT book,'+',randomblob(16) FROM series_books WHERE series={row}.series
                ON CONFLICT(book,scope) DO UPDATE SET token=excluded.token;""" for row in rows)
            db.execute(f"CREATE TRIGGER IF NOT EXISTS progress_{table}_{op} AFTER {op} ON {table} BEGIN {body} END")
    for table, (book, scope) in dependencies.items():
        for op, rows in [('INSERT',['NEW']),('UPDATE',['OLD','NEW']),('DELETE',['OLD'])]:
            body = ''
            for row in rows:
                b, c = book.format(r=row), scope.format(r=row)
                body += f"""INSERT INTO progress_versions(book,scope,token)
                    SELECT {b},coalesce({c},'*'),randomblob(16) WHERE {b} IS NOT NULL
                    ON CONFLICT(book,scope) DO UPDATE SET token=excluded.token;"""
            db.execute(f"CREATE TRIGGER IF NOT EXISTS progress_{table}_{op} AFTER {op} ON {table} BEGIN {body} END")


@contextmanager
def snapshot(store):
    # Pin reads to one committed view even when another window saves mid-build.
    with store.lock:
        own = not store.db.in_transaction
        if own:
            store.db.execute('BEGIN')
        try:
            yield
        finally:
            if own:
                store.db.rollback()


def versions(store, bid):
    return dict(store.db.execute('SELECT scope,token FROM progress_versions WHERE book=?',(bid,)))


def name_token(store, bid):
    row=store.db.execute("SELECT token FROM progress_versions WHERE book=? AND scope='*'",(bid,)).fetchone()
    return row[0] if row else None


class _Inputs:
    """Never retain terms, occurrence choices or grants across read snapshots."""
    def __init__(self,store,bid,terms,decisions):
        import finalization, name_consistency
        self.terms=terms
        self.versions=[(t['id'],t['version']) for t in terms]
        self.decisions=finalization.DecisionIndex(decisions)
        self.names=name_consistency.ProgressNames(store,bid,terms)


def _chapter(store, bid, cid, inputs, digest):
    import finalization, name_consistency, name_rules, person_search
    # Only fall back to the latest draft when no revision is selected.
    # In particular a missing selected revision must never silently switch drafts.
    records=store.db.execute("""SELECT u.*,r.id AS rid,r.text AS draft
        FROM units u LEFT JOIN revisions r ON r.id=coalesce(nullif(u.selected,''),
            (SELECT id FROM revisions WHERE unit=u.id ORDER BY created DESC,rowid DESC LIMIT 1))
        WHERE u.book=? AND u.chapter=? AND u.id NOT IN (SELECT member FROM unit_groups)
        ORDER BY u.ordinal""",(bid,cid))
    rows, units, drafts = [], {}, {}
    chars=0
    for record in records:
        u=dict(record)
        key=u['id']
        rid,text=u.pop('rid'),u.pop('draft')
        if rid is not None:drafts[key]=(rid,text)
        u.update(json.loads(u.pop('data')))
        units[key]=u
        chars+=len(u.get('source_text') or '')
        # The ordered fields are the existing human approval basis.
        rows.append({k:u.get(k) for k in ('id','chapter','selected','version','locked','source_sha256')})
    choices=person_search.chapter_choices(store,bid,cid,units)
    states, bases, warnings = {}, {}, []
    to_check=[]
    for row in rows:
        key=row['id']
        bases[key]=digest([row,inputs.versions])
        u=units[key]
        selected=drafts[key][1] if u['selected'] and key in drafts else None
        states[key]=finalization.status(store,u,decisions=inputs.decisions,
            inputs=(inputs.terms,choices.get(key,[]),selected))['state']
        if states[key]!='finalized' and key in drafts:
            to_check.append(dict(u,unit_id=key))
    # Load proofs only for chapters needing occurrence-level adjudication.
    # The closure dies with this chapter and never outlives its read snapshot.
    @cache
    def approvals():
        return {(unit,basis):data for unit,basis,data in store.db.execute("""
            SELECT a.unit,a.basis,a.data FROM units u JOIN name_alignment_reviews a ON a.unit=u.id
            WHERE u.book=? AND u.chapter=? AND a.state='approved'""",(bid,cid))}

    by_unit={}
    for rule in name_rules.effective(store,bid,to_check,matching_only=True):
        for occurrence in rule['eligible_mentions']:
            by_unit.setdefault(occurrence['unit_id'],[]).append(dict(rule,eligible_mentions=[occurrence]))
    import translation_coverage as tc
    decisions=tc.decisions_for(store,bid,cid)
    import chapter_routes
    route=chapter_routes._index(store,bid).get(cid,{})
    language=chapter_routes._saved(store,bid).get(str(cid),route.get('detected') or route.get('declared'))
    coverage={}
    for key,u in units.items():
        text=drafts[key][1] if u['selected'] and key in drafts else None
        coverage[key]=dict(tc.inspect(u,text,inputs.terms,choices.get(key,[]),by_unit.get(key,[]),
                                      language,decisions),human_finalized=states[key]=='finalized',
                           protected=bool(u['locked'] or states[key] in ('finalized','stale')))
    for u in to_check:
        key=u['id']
        rid,text=drafts[key]
        for conflict in name_consistency.check(store,u,text,progress=inputs.names,
                rules=by_unit.get(key,[]),choices=choices.get(key,[]),approvals=approvals):
            warnings.append((key,cid,rid,bool(u['selected']),conflict))
    # Count original paragraphs separately from grouped units. Neither counts nor
    # partial receipts are part of the human approval or the chapter basis.
    sizes={key:len(u.get('parts') or [u]) for key,u in units.items()}
    saved=store.db.execute("""SELECT DISTINCT p.unit,p.block,p.source FROM units u JOIN paragraph_drafts p
        ON p.unit=u.id AND p.version=u.version
        WHERE u.book=? AND u.chapter=? AND coalesce(u.selected,'')=''""",(bid,cid))
    partial=sum(1 for key,block,source in saved if key in units and units[key]['source_sha256']==source)
    stats=dict(_tc=coverage,paragraphs=sum(sizes.values()),partial_saved=partial,
               translated_paragraphs=partial+sum(sizes[k] for k,u in units.items() if u['selected']))
    return rows, chars, states, bases, warnings, digest([rows,inputs.versions]), stats


def details(store, bid, terms, decisions, digest, stamp=None):
    inputs=None
    book=store.db.execute('SELECT chapters FROM books WHERE id=?',(bid,)).fetchone()
    if not book:
        raise ValueError('書籍不存在')
    chapters=json.loads(book[0])
    old=getattr(store,'_progress_details',{}).get(bid,{}) if stamp is not None else {}
    new, per_chapter, units, states, bases, warnings, chapter_basis = {}, {}, {}, {}, {}, [], {}
    for chapter in chapters:
        cid=chapter['id']
        token=(stamp.get('*'),stamp.get('c'+str(cid))) if stamp is not None else None
        entry=old.get(cid)
        if not entry or entry[0]!=token:
            if inputs is None:inputs=_Inputs(store,bid,terms,decisions)
            entry=(token,_chapter(store,bid,cid,inputs,digest))
        new[cid]=entry
        rows,chars,final,unit_versions,conflicts,chapter_basis[cid],counts=entry[1]
        chapter.update(units=len(rows),chars=chars,**counts)
        per_chapter[cid]=rows
        units.update((r['id'],r) for r in rows)
        states.update(final)
        bases.update(unit_versions)
        warnings.extend(conflicts)
    if stamp is not None:
        store.__dict__.setdefault('_progress_details',{})[bid]=new
    return chapters,per_chapter,units,states,bases,warnings,chapter_basis
