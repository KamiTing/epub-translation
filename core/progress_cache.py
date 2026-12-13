"""Book and chapter change tokens, committed and rolled back with the affected rows.

The summary joins decisions across chapters, so a changed chapter always refreshes
the aggregate.  The expensive unit / finalization / name checks stay per chapter.
Use non-repeating tokens: a rolled-back savepoint followed by a different write
could otherwise reuse the same integer revision.
"""
from contextlib import contextmanager
import json


def setup(store):
    import fact_memory, name_rules, person_search
    for module in (fact_memory, name_rules, person_search):
        module.setup(store)
    db = store.db
    db.execute("""CREATE TABLE IF NOT EXISTS progress_versions(
        book TEXT NOT NULL, scope TEXT NOT NULL, token BLOB NOT NULL,
        PRIMARY KEY(book,scope)) WITHOUT ROWID""")
    db.execute("CREATE INDEX IF NOT EXISTS progress_revisions ON revisions(unit,created)")
    db.execute("CREATE INDEX IF NOT EXISTS progress_decisions ON human_decisions(book,created)")

    # Expressions below are fixed SQL, never supplied by a book or the client.
    # '*' covers shared glossary / name evidence. '+' only affects aggregates.
    dependencies = {
        'books': ('{r}.id', "'*'"),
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
    for table in ('terms','chapter_reviews','catalog_proposals','fact_memories'):
        dependencies[table] = ('{r}.book', "'*'")
    for table in ('book_pipelines','understandings'):
        dependencies[table] = ('{r}.book', "'+'")
    for table in ('revisions','unit_groups','human_unit_checks','person_occurrence_choices'):
        key = '{r}.' + ('member' if table == 'unit_groups' else 'unit')
        dependencies[table] = (f'(SELECT book FROM units WHERE id={key})',
                               f"(SELECT 'c'||chapter FROM units WHERE id={key})")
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


def _chapter(store, bid, cid, terms, digest):
    import finalization, name_consistency
    rows=store.rows("""SELECT id,chapter,selected,version,locked,
        json_extract(data,'$.source_sha256') AS source_sha256,
        length(json_extract(data,'$.source_text')) AS chars
        FROM units WHERE book=? AND chapter=? AND id NOT IN (SELECT member FROM unit_groups)
        ORDER BY ordinal""",(bid,cid))
    chars=sum(r.pop('chars') or 0 for r in rows)
    states, bases, warnings = {}, {}, []
    for row in rows:
        key=row['id']
        bases[key]=digest([row,terms])
        u=store.unit(key)
        states[key]=finalization.status(store,u)['state']
        if states[key]=='finalized':
            continue
        revision=(store.db.execute('SELECT id,text FROM revisions WHERE id=?',(u['selected'],)).fetchone()
                  if u['selected'] else store.db.execute(
                      'SELECT id,text FROM revisions WHERE unit=? ORDER BY created DESC,rowid DESC LIMIT 1',(key,)).fetchone())
        if revision:
            for conflict in name_consistency.check(store,u,revision['text']):
                warnings.append((key,cid,revision['id'],bool(u['selected']),conflict))
    return rows, chars, states, bases, warnings, digest([rows,terms])


def details(store, bid, terms, digest, stamp=None):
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
            entry=(token,_chapter(store,bid,cid,terms,digest))
        new[cid]=entry
        rows,chars,final,unit_versions,conflicts,chapter_basis[cid]=entry[1]
        chapter.update(units=len(rows),chars=chars)
        per_chapter[cid]=rows
        units.update((r['id'],r) for r in rows)
        states.update(final)
        bases.update(unit_versions)
        warnings.extend(conflicts)
    if stamp is not None:
        store.__dict__.setdefault('_progress_details',{})[bid]=new
    return chapters,per_chapter,units,states,bases,warnings,chapter_basis
