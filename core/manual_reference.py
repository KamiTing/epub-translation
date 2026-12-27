"""Local, human-designated spellings. A Chinese witness is not a bilingual pair."""


import json
import time

from store import Conflict, dumps, uid


def setup(db):
    # Independent of extraction and aligned evidence. No automatic migration of
    # earlier glossary decisions, no quote in the ledger or command receipt.
    db.execute("""CREATE TABLE IF NOT EXISTS manual_reference_v1(
        id TEXT PRIMARY KEY, series TEXT, binding TEXT, revision INTEGER,
        unit TEXT REFERENCES units(id) ON DELETE CASCADE, block TEXT, spelling TEXT,
        created REAL NOT NULL, withdrawn REAL,
        FOREIGN KEY(series,binding,revision) REFERENCES series_bindings(series,id,revision))""")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS manual_reference_position_v1
        ON manual_reference_v1(unit,block,spelling) WHERE withdrawn IS NULL""")


def _active(store, unit):
    if not store.db.execute("SELECT 1 FROM sqlite_master WHERE name='manual_reference_v1'").fetchone():
        return []
    return store.rows("SELECT * FROM manual_reference_v1 WHERE unit=? AND withdrawn IS NULL", (unit,))


def augment(store, unit, language, remote, rows):
    """Only the compact spelling can enter the ordinary claim and position gate.

    A grouped prompt must not carry this translation to a second occurrence.
    The normal gate reopens the claim, permissions and both ends of the group.
    """
    # Consider local homonyms on the remote path too, *only* as exclusions.
    # The delivery gate never emits a manual_id for a remote model.
    if language != 'ja':
        return rows
    choices = _active(store, unit['id'])
    if not choices:
        return rows
    import paragraph_drafts
    import reference_delivery as delivery
    from understanding import plain
    grants = {(r['id'], r['revision']): r for r in delivery._bindings(store, unit['book'], lookup=True)}
    original = store.unit(unit['id'])
    texts = {paragraph_drafts.block_id(p): plain(p) for p in original.get('parts') or [original]}
    selected = unit.get('_selected_blocks', texts)
    text = plain(unit)
    result = list(rows)
    for choice in choices:
        row = grants.get((choice['binding'], choice['revision']))
        word, block = choice['spelling'], choice['block']
        if (not row or block not in selected or word not in texts.get(block, '') or text.count(word) != 1):
            continue
        item = dict(json.loads(row['item']), original=word)
        if delivery._matches(item, 'ja', text):
            result.append(dict(row, item=dumps(item), manual_id=choice['id']))
    return result


def _position(store, bid, body):
    import hierarchy
    from native_lookup import _language
    if type(body['chapter']) is not int or body['chapter'] < 0:
        raise ValueError('請確認章節')
    section, units, blocks = hierarchy.blocks(store, bid, body['chapter'])
    block = next((b for pid,b in blocks if pid == body['paragraph'] and b.unit == body['unit']), None)
    if block is None:
        raise Conflict('原文位置已變動，請重新查找')
    if _language(store, bid, body['chapter'], block.text)[0] != 'ja':
        raise Conflict('只有日文原稿可以指定前卷的中文譯法，請先確認章節語言')
    return section, units[block.unit], block


def _visible(store, unit, section, block):
    """Return only approved, explicitly disclosed Chinese spellings and locators."""
    import reference_delivery as delivery
    import reference_examples
    import series_memory
    import source_catalog
    import source_visibility
    if reference_examples.mode(store, unit['book'])['mode'] == 'off':
        return
    cache = {}
    work = None
    for row in delivery._bindings(store, unit['book'], lookup=True):
        try:
            series = row['series']
            if work is None:
                work = source_catalog.work(store, series, unit['book'])
            at = dict(book=unit['book'], version=work['version'], section=section, block=block.block, offset=0)
            check = dict(id=row['rule'], revision=row['rule_revision'], at=at, remote=False, usage='plot')
            if not source_visibility.check(store, series, check)['eligible']:
                continue
            claim = series_memory.get(store, series, dict(id=row['claim'], revision=row['claim_revision']))
            data, item = series_memory.checked(store, series, claim, cache)
            if data['direction'] != 'zh-only' or delivery._grant(data, item, False) != 'zh-Hans':
                continue
            proof, = series_memory.proofs(store, claim)
            yield dict(id=row['id'], revision=row['revision'], series=series, word=item['surface'],
                       edition=proof['edition'], volume=proof['volume'], number=proof['number'])
        except (ValueError, OSError):
            continue


def search(store, bid, body):
    from desktop_contract import fields
    fields(body, ('action','chapter','paragraph','unit','query'))
    query = body['query']
    if not isinstance(query, str) or len(query) > 100:
        raise ValueError('請輸入 100 字以內的中文關鍵字')
    section, unit, block = _position(store, bid, body)
    visible = {(r['id'], r['revision']): r for r in _visible(store, unit, section, block)}
    found = [r for r in visible.values() if query.strip() in r['word']]
    choices = []
    for entry in _active(store, unit['id']):
        if entry['block'] == block.block:
            target = visible.get((entry['binding'], entry['revision']))
            choices.append(dict(id=entry['id'], spelling=entry['spelling'],
                                word=target['word'] if target else None))
    return dict(items=[{k:v for k,v in r.items() if k!='series'} for r in found[:40]],
                total=len(found), choices=choices, version=unit['version'], dispatched=False)


def decide(store, bid, body):
    """Called under native_knowledge's idempotent, atomic command transaction."""
    from desktop_contract import fields, key
    import finalization
    import reference_delivery as delivery
    import term_forms
    revoking = body['action'] == 'withdraw_reference'
    fields(body, ('action','chapter','paragraph','unit','version','id','confirmed'),
           () if revoking else ('spelling','revision'))
    if body['confirmed'] is not True:
        raise ValueError('請確認人工指定的範圍')
    section, unit, block = _position(store, bid, body)
    if type(body['version']) is not int or body['version'] != unit['version']:
        raise Conflict('稿件已變更，請重新查找')
    ident = key(body['id'])
    active = _active(store, unit['id'])
    if revoking:
        if not any(a['id']==ident and a['block']==block.block for a in active):
            raise Conflict('這項指定已撤回或不在此段')
        store.db.execute('UPDATE manual_reference_v1 SET withdrawn=? WHERE id=?', (time.time(), ident))
        return dict(id=ident, state='withdrawn')
    finalization.guard_model_edit(store, unit)
    word = body.get('spelling')
    if (unit['locked'] or not isinstance(word,str) or not 0 < len(word) <= 100 or not word.strip()
            or any(c in word for c in ('\n','\r','[[',']]')) or block.text.count(word)!=1
            or term_forms.name_count(block.text, word)!=1):
        raise Conflict('請指定此段唯一出現的完整原詞，鎖定稿不可新增指定')
    choice = next((r for r in _visible(store, unit, section, block)
                   if r['id']==ident and r['revision']==body.get('revision')), None)
    if not choice or type(body.get('revision')) is not int:
        raise Conflict('來源或授權範圍已變更，請重新查找')
    if any(a['spelling']==word and a['block']==block.block for a in active):
        raise Conflict('此段已有指定，請先撤回再指定')
    decision = uid()
    store.db.execute('INSERT INTO manual_reference_v1 VALUES(?,?,?,?,?,?,?,?,NULL)',
                     (decision, choice['series'], ident, choice['revision'], unit['id'], block.block, word, time.time()))
    # The assignment is made for the selected paragraph. Test the same
    # projection as a one-paragraph draft. A larger job must independently
    # prove that its entire span is visible before it may use this choice.
    view = unit
    if unit.get('parts'):
        import paragraph_drafts
        from understanding import plain
        if plain(unit).count(word) != 1:
            raise Conflict('同一區塊有多處相同原詞，請先核對不同位置的稱呼。')
        view = paragraph_drafts.project(unit, [block.block])
    matches = delivery.rules(store,view,'ja',False,store.terms(bid))
    if not any(m['pin'].get('manual_id') == decision for m in matches):
        raise Conflict('本段有重名、既有指定或超出範圍。已保留未知，沒有新增對應。')
    return dict(id=decision, state='assigned')
