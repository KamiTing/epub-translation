"""R05 只在準備試讀本時讀取人工逐處判定。一般詞表、別名字面與候選譯名均不能指認人物。"""
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import asdict
import json
from pathlib import Path
import sqlite3

from context_positions import cluster_edges
from review_context import digest
from term_forms import complete_name


def _plain_units(doc, wanted):
    """僅接受一個原段、一個仍完整保留的選稿片段。前文移位不影響片段身分。"""
    counts = Counter(o.unit for o in doc.originals)
    originals = {o.source.block: o for o in doc.originals
                 if o.unit in wanted and counts[o.unit] == 1 and o.status == 'selected'
                 and o.revision and o.text == o.raw_source and not json.loads(o.mapping)}
    pieces = {}
    for start, _, piece in doc._spans():
        if piece.kind != 'text':
            continue
        for ref in piece.sources:
            o = originals.get(ref.block)
            if o is None:
                continue
            if (o.unit in pieces or piece.sources != (o.source,) or piece.offset != 0
                    or piece.text != o.raw_target):
                pieces[o.unit] = None
            else:
                pieces[o.unit] = o, start, digest([asdict(o), piece.id])
    return {unit: p for unit, p in pieces.items() if p}


def _unique(text, word):
    if not isinstance(word, str) or not word.strip() or len(word) > 200:
        return None
    i = text.find(word)
    if i < 0 or i != text.rfind(word) or not complete_name(text, word, i):
        return None
    if not {i, i+len(word)} <= set(cluster_edges(text)):
        return None
    return i


def _person(db, book, graphs, choice):
    review, entity, form = choice['review'], choice['entity'], choice['source']
    if not all(isinstance(s, str) and s.strip() for s in (review, entity, form)):
        return None
    if review not in graphs:
        row = db.execute('SELECT data FROM chapter_reviews WHERE book=? AND id=?',
                         (book, review)).fetchone()
        graphs[review] = json.loads(row[0])['entity_graph'] if row else None
    graph = graphs[review]
    if not graph:
        return None
    person, = (e for e in graph['entities'] if e['id'] == entity)
    name = person['canonical_source']
    if (person['kind'] != 'person' or not isinstance(name, str) or not name.strip()
            or len(name) > 200 or len(name.splitlines()) != 1
            or sum(e['canonical_source'] == name for e in graph['entities']) != 1):
        return None
    if form != name and sum(a['entity_id'] == entity and a['source'] == form
                            for a in graph['aliases']) != 1:
        return None
    # 人工指定的是哪一個人物及此處譯名。圖中的建議全名譯法尚未因此獲准。
    return review, entity, name


def _bindings(db, doc):
    from understanding import plain

    columns = {r[1] for r in db.execute('PRAGMA table_info(person_occurrence_choices)')}
    if not {'book', 'unit', 'view_hash', 'start', 'end', 'revision', 'data'} <= columns:
        return []
    if not {'id', 'book', 'data'} <= {r[1] for r in db.execute('PRAGMA table_info(chapter_reviews)')}:
        return []
    rows = list(db.execute('''SELECT p.unit,p.view_hash,p.start,p.end,p.revision,p.data,
            u.data AS source,u.version,u.selected,r.text
        FROM units u JOIN person_occurrence_choices p ON p.book=u.book AND p.unit=u.id
        JOIN revisions r ON r.unit=u.id AND r.id=u.selected
        WHERE u.book=? AND u.chapter=? AND p.revision>0''', (doc.book, doc.chapter)))
    if not rows:
        return []
    units = _plain_units(doc, {r['unit'] for r in rows})
    graphs, choices = {}, defaultdict(list)
    for row in rows:
        unit = row['unit']
        if unit not in units:
            continue
        o, _, proof = units[unit]
        if (row['version'], row['selected'], row['text']) != (o.version, o.revision, o.raw_target):
            continue
        try:
            raw = plain(json.loads(row['source']))
            if raw != o.text or row['view_hash'] != digest(raw):
                continue
            choice = json.loads(row['data'])
            if choice is None:  # 已解除判定
                continue
            word = choice['target']
            if _unique(o.raw_target, word) is None:
                continue
            hits = choices[unit, word]
            hits.append(None)  # 同一選稿位置有兩個可能來源時，兩者皆不採用。
            a, b = row['start'], row['end']
            if (any(type(n) is not int for n in (row['revision'], a, b, choice['start_cp'], choice['end_cp']))
                    or not 0 <= a < b <= len(raw)
                    or (unit, a, b) != (choice['unit_id'], choice['start_cp'], choice['end_cp'])
                    or raw[a:b] != choice['source'] or _unique(raw, choice['source']) != a
                    or choice['context'] != raw[max(0, a-18):b+18]):
                continue
            person = _person(db, doc.book, graphs, choice)
            if person:
                hits[-1] = (doc.book, doc.chapter, word, unit, proof, *person)
        except (KeyError, TypeError, ValueError):
            continue  # 舊版或不完整的選用資料不提供身分。
    return [hits[0] for hits in choices.values() if len(hits) == 1 and hits[0]]


def import_identities(history, source, doc):
    """prepare 專用。不在來源呼叫會建表的 person_search.choices，不帶回整份人物圖。"""
    from reader_document_sqlite import _closed

    path = Path(source).resolve(strict=True)
    if path.is_dir():
        path = (path / 'library.sqlite').resolve(strict=True)
    _closed(path)
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA query_only=ON')
        rows = _bindings(db, doc)
    if rows:
        with history._transaction(True):
            history._live(doc.book, doc.chapter, 0)
            history._db.execute('''CREATE TABLE IF NOT EXISTS term_identities(
                book TEXT, chapter INTEGER, word TEXT, unit TEXT, proof TEXT,
                review TEXT, entity TEXT, name TEXT, PRIMARY KEY(book,chapter,word,unit))''')
            history._db.executemany('INSERT INTO term_identities VALUES(?,?,?,?,?,?,?,?)', rows)
    return len(rows)


def identities(db, doc, word):
    """以本章、本次表記查隔離索引。舊試讀本不建立或補寫任何表。"""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='term_identities'").fetchone():
        return {}
    rows = list(db.execute('''SELECT unit,proof,review,entity,name FROM term_identities
                            WHERE book=? AND chapter=? AND word=?''', (doc.book, doc.chapter, word)))
    if not rows:
        return {}
    units = _plain_units(doc, {r['unit'] for r in rows})
    result = {}
    for unit, proof, review, entity, name in rows:
        if unit not in units or units[unit][2] != proof:
            continue
        o, start, _ = units[unit]
        offset = _unique(o.raw_target, word)
        if offset is not None:
            at = start + offset
            end = at + len(word)
            if doc._edge(at, 'left') == at and doc._edge(end, 'right') == end:
                result[doc.to_utf16(at), doc.to_utf16(end)] = review, entity, name
    return result
