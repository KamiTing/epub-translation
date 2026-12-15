"""Look up literal forms in the current book without assigning identity."""
import json
import re

import understanding
from review_context import digest
from store import Conflict, dumps


def setup(store):
    store.db.execute('''CREATE TABLE IF NOT EXISTS person_occurrence_choices(
        book TEXT, unit TEXT, view_hash TEXT, start INTEGER, end INTEGER, revision INTEGER, data TEXT,
        PRIMARY KEY(book,unit,view_hash,start,end))''')


def choices(store, book, unit, view_hash):
    setup(store)
    return {(row[0],row[1]): (row[2],json.loads(row[3])) for row in store.db.execute(
        'SELECT start,end,revision,data FROM person_occurrence_choices WHERE book=? AND unit=? AND view_hash=?',
        (book,unit,view_hash))}

def current_choices(store, unit):
    """Return semantic decisions in source order. Clearing restores the empty basis."""
    if not store.db.execute("SELECT 1 FROM sqlite_master WHERE name='person_occurrence_choices'").fetchone():
        return []
    raw=understanding.plain(unit)
    rows=choices(store,unit['book'],unit['id'],digest(raw))
    return [value for key,(_,value) in sorted(rows.items()) if value]

def chapter_choices(store,book,chapter,units):
    """Match the same normalized view and ordering as current_choices()."""
    result={};views={}
    for key,view,data in store.db.execute("""SELECT p.unit,p.view_hash,p.data
            FROM person_occurrence_choices p JOIN units u ON u.id=p.unit
            WHERE p.book=? AND u.book=? AND u.chapter=? ORDER BY p.unit,p.start,p.end""",
            (book,book,chapter)):
        if key not in units:continue
        if key not in views:views[key]=digest(understanding.plain(units[key]))
        if view==views[key]:
            value=json.loads(data)
            if value:result.setdefault(key,[]).append(value)
    return result


def matches(store,snapshot,unit):
    expected=[r for r in snapshot.get('_fragment_choices_basis',snapshot.get('_occurrence_choices',[])) if r['unit_id']==unit['id']]
    actual=current_choices(store,unit)
    if snapshot.get('_paragraph_scope'):
        from knowledge_route import paragraph_choices
        actual=paragraph_choices(unit,snapshot['_paragraph_scope']['blocks'],actual)
    return sorted(expected,key=lambda r:(r['start_cp'],r['end_cp']))==actual


def decide(store, book, review, entity_id, body):
    unit=store.unit(body['unit_id'])
    if unit['book']!=book:raise ValueError('段落不屬於這本書')
    raw=understanding.plain(unit)
    start,end=body['start_cp'],body['end_cp']
    if type(start)!=int or type(end)!=int or not 0<=start<end<=len(raw) or digest(raw)!=body['view_hash']:
        raise Conflict('原文位置已變更，請重新查找')
    source=raw[start:end]
    entity,forms=entity_forms(store,book,review,entity_id)
    if source not in forms:raise ValueError('該位置不是此人物的表記')
    revision,old=choices(store,book,unit['id'],body['view_hash']).get((start,end),(0,None))
    if body['revision']!=revision:raise Conflict('位置判定已變更，請重新查找')
    if body['action']=='clear':
        value=None
    elif body['action']=='confirm':
        target=body.get('target',forms[source])
        if not isinstance(target,str) or not 1<=len(target.strip())<=200 or any(c in target for c in ('\n','\r','[[',']]')):
            raise ValueError('此處稱呼須為 1 至 200 字的單行譯名')
        value={'review':review,'entity':entity_id,'source':source,'target':target.strip(),
               'unit_id':unit['id'],'start_cp':start,'end_cp':end,
               'context':raw[max(0,start-18):min(len(raw),end+18)]}
    else:raise ValueError('未知的位置判定')
    if value==old:return {'choice':old,'revision':revision}
    store.db.execute('INSERT OR REPLACE INTO person_occurrence_choices VALUES(?,?,?,?,?,?,?)',
                     (book,unit['id'],body['view_hash'],start,end,revision+1,dumps(value)))
    return {'choice':value,'revision':revision+1}


def entity_forms(store,book,review,entity_id):
    record = store.db.execute('SELECT data FROM chapter_reviews WHERE book=? AND id=?',
                              (book, review)).fetchone()
    graph = json.loads(record[0]).get('entity_graph') if record else None
    entity = next((e for e in (graph or {}).get('entities', []) if e['id'] == entity_id), None)
    if entity is None:
        raise ValueError('本書核對紀錄找不到這個人物')
    forms = {entity['canonical_source']:entity['target']}
    forms.update({a['source']:a['target'] for a in graph['aliases'] if a['entity_id'] == entity_id})
    return entity,forms


def occurrences(store, book, review, entity_id, ordinal=0, position=0, limit=30):
    if ordinal < 0 or position < 0 or not 1 <= limit <= 100:
        raise ValueError('查詢位置或頁面大小無效')
    _,forms=entity_forms(store,book,review,entity_id)
    pattern = re.compile('|'.join(re.escape(s) for s in sorted(filter(None, forms), key=lambda s: (-len(s), s))))
    rows = store.db.execute('''SELECT id, chapter, ordinal, data FROM units WHERE book=? AND ordinal>=?
        AND id NOT IN (SELECT member FROM unit_groups) ORDER BY ordinal''', (book, ordinal))
    items = []
    for unit in rows:
        raw = understanding.plain(json.loads(unit['data']))
        current=None;protected=False
        for match in pattern.finditer(raw, position if unit['ordinal'] == ordinal else 0):
            start, end = match.span()
            if len(items) == limit:
                return {'items': items, 'next': {'ordinal': unit['ordinal'], 'position': start}}
            if current is None:
                view_hash=digest(raw)
                current=choices(store,book,unit['id'],view_hash)
                import finalization
                saved=store.unit(unit['id'])
                protected=bool(saved['locked']) or finalization.status(store,saved)['state'] in ('finalized','stale')
            revision,choice=current.get((start,end),(0,None))
            items.append({'unit_id': unit['id'], 'chapter': unit['chapter'], 'source': match.group(),
                          'view_hash':view_hash,'revision':revision,'choice':choice,'protected':protected,
                          'start_cp': start, 'end_cp': end, 'before': raw[max(0,start-32):start],
                          'after': raw[end:end+32]})
    return {'items': items, 'next': None}
