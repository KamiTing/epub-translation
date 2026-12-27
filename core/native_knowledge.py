"""Native views over the book glossary, series witnesses and batch rename ledger."""
import json
import unicodedata

import chapter_labels
import batch_rename
import context_positions
import hierarchy
import segmentation
import series_memory
import term_forms
import volume_plan
from desktop_contract import digest, fields, key, _receipt, _record
from store import Conflict, dumps, uid


def _chapter_plan(store, bid, chapter, old, new):
    # The existing API persists its preview. Keep the exact checks and offsets
    # but roll back that temporary row even on cancel. Only commit a confirmed plan.
    store.db.execute('SAVEPOINT knowledge_preview')
    try:
        return store.preview_change(bid, old, new, chapter)['items']
    finally:
        store.db.execute('ROLLBACK TO knowledge_preview')
        store.db.execute('RELEASE knowledge_preview')


def _plan(store, bid, spec):
    fields(spec, ('chapter', 'unit', 'paragraph', 'span', 'scope', 'old', 'new'))
    chapter, span, scope = spec['chapter'], spec['span'], spec['scope']
    old, new = spec['old'], spec['new']
    if (type(chapter) is not int or scope not in ('here', 'chapter', 'volume')
            or not isinstance(span, list) or len(span) != 2 or any(type(i) is not int for i in span)):
        raise ValueError('請重新選擇章節與選文')
    if (not all(isinstance(s, str) and s.strip() and len(s) <= 200 for s in (old, new))
            or any(unicodedata.category(c) in ('Cc', 'Cs', 'Zl', 'Zp') for c in old + new)
            or segmentation.MARKER.search(new) or old == new):
        raise ValueError('請填寫兩個不同的單行稱呼，各限 200 字')
    volumes = volume_plan.view(store, bid, include_signals=False, strict=True)
    volume = next((v for v in volumes if chapter in v['chapters']), None)
    if not volume:
        raise Conflict('找不到原章節，請回工作稿重新選擇')
    chapters = volume['chapters'] if scope == 'volume' else [chapter]
    items, matches = [], []
    for number in chapters:
        group = _chapter_plan(store, bid, number, old, new)
        if not group:
            continue
        _, units, blocks = hierarchy.blocks(store, bid, number)
        positions = {b.block: (i, pid, b) for i, (pid, b) in enumerate(blocks, 1)}
        ordinals = {k: i for i, k in enumerate(units, 1)}
        for item in group:
            reason = '、'.join(batch_rename.REASONS[r] for r in item['excluded_reasons'])
            kept = []
            for h in item['occurrences']:
                order, pid, block = positions[h['block']]
                original = (number == chapter and pid == spec['paragraph'] and
                            item['unit'] == spec['unit'] and h['utf16'] == span)
                if scope == 'here' and not original:
                    continue
                a, b = h['cp']
                text = block.target
                if not text or text[a:b] != old or block.unit != item['unit']:
                    raise Conflict('選文已無法對回譯稿，請重新選取')
                # Stable between the read-only preview and the writer's reread.
                h['id'] = digest([pid, item['unit'], h['utf16']])
                kept.append(h)
                matches.append(dict(id=h['id'], chapter=number, paragraph=pid, unit=item['unit'],
                                    order=order, ordinal=ordinals[item['unit']], original=original,
                                    reopened=item['finalization'] == 'reopened',
                                    index=h['occurrence_index'] + 1, offset=h['utf16'][0], reason=reason,
                                    prefix=text[max(a - 48, 0):a], suffix=text[b:b + 48],
                                    source=block.text[:1000], version=item['version']))
            if kept:
                item.update(occurrences=kept, hit_count=len(kept),
                            after=batch_rename._replace(item['before'], kept, new))
                items.append(item)
    if scope == 'here' and len(matches) != 1:
        raise Conflict('此處已變更或橫跨格式標記，請回工作稿重新框選')
    plan = dict(old=old, new=new, items=items, unit_count=len(items), hit_count=len(matches),
                excluded_count=sum(bool(m['reason']) for m in matches))
    return plan, dict(revision=digest([bid, spec, volume, plan]), matches=matches, volume=volume['title'])


def _outcome(store, bid, results, success):
    count = units = 0
    conflicts = []
    titles = None
    for r in results:
        if r['status'] == success:
            count += len(r['selected_ids']) if 'selected_ids' in r else r.get('hit_count', 1)
            units += 1
        elif r['status'] == 'conflict':
            if titles is None:
                titles = chapter_labels.for_book(store, bid)
            conflicts.append(f"{titles.get(r['chapter'], '章名未載入')} · {r['reason']}")
    return dict(count=count, units=units, conflicts=conflicts)


def _apply(store, bid, body):
    fields(body, ('action', 'spec', 'revision', 'ids'))
    plan, view = _plan(store, bid, body['spec'])
    if view['revision'] != body['revision']:
        raise Conflict('預覽已過期，選稿、分卷或人工保護已變更。未寫入，請重新預覽。')
    allowed = {m['id'] for m in view['matches'] if not m['reason']}
    ids = body['ids']
    if not isinstance(ids, list) or any(not isinstance(i, str) or i not in allowed for i in ids):
        raise Conflict('勾選項目受保護或超出預覽範圍，未寫入')
    cid = uid()
    store.db.execute('INSERT INTO changes VALUES(?,?,?,?,?)', (cid, bid, dumps(plan), '[]', 'preview'))
    return _outcome(store, bid, store.apply_change(cid, ids), 'applied')


def _history(store, bid):
    batches = []
    for row in store.db.execute("""SELECT id,plan,result FROM changes
          WHERE book=? AND state='applied' ORDER BY rowid DESC""", (bid,)):
        plan = json.loads(row['plan'])
        items = [r for r in json.loads(row['result']) if r['status'] == 'applied']
        summary = _outcome(store, bid, items, 'applied')
        changes = []
        for item in items:
            def visible(k):
                return context_positions.inline_text(item[k], item['mapping'])[0]
            changes.append(dict(chapter=item['chapter'], unit=item['unit'],
                                before=visible('before'), after=visible('after')))
        batches.append(dict(id=row['id'], old=plan['old'], new=plan['new'],
                            count=summary['count'], changes=changes))
    return batches


def _examples(store, bid, tid):
    term = next((t for t in store.terms(bid) if t['id'] == tid), None)
    if not term:
        raise Conflict('詞條已變更，請重新讀取')
    sources = [s for s in term_forms.sources(term) if s]
    result = []
    chapters = json.loads(store.db.execute('SELECT chapters FROM books WHERE id=?', (bid,)).fetchone()[0])
    for row in store.db.execute("""SELECT u.id,u.chapter,u.data,r.text FROM units u
            LEFT JOIN revisions r ON r.id=u.selected AND r.unit=u.id
            WHERE u.book=? AND u.id NOT IN (SELECT member FROM unit_groups) ORDER BY u.ordinal""", (bid,)):
        unit = json.loads(row['data'])
        if not any(s in unit['source_text'] for s in sources):
            continue
        parts = unit.get('parts') or [unit]
        target = context_positions.split_unit(unit, row['text']) if row['text'] else None
        for i, part in enumerate(parts):
            source = context_positions.inline_text(part['source_text'], part['mapping'])[0]
            if not any(s in source for s in sources):
                continue
            chapter = row['chapter']
            pid = hierarchy.paragraph_id(bid, volume_plan.anchor(chapters[chapter]), part.get('block_id', part['id']))
            text = context_positions.inline_text(target[i][1], part['mapping'])[0] if target else ''
            result.append(dict(unit=row['id'], chapter=chapter, paragraph=pid, source=source, target=text))
            if len(result) == 12:
                return result
    return result


def _series(store, bid, action, body):
    owner = hierarchy.parent_series(store, bid)
    series = owner['id']
    if action == 'series':
        fields(body, ('action', 'query', 'offset'))
        if owner['standalone']:
            return dict(total=0, items=[], title='獨立書')
        page = series_memory.inventory(store, series, dict(query=body['query'], offset=body['offset']))
        return dict(total=page['total'], items=page['items'], title=owner['title'])
    if owner['standalone']:
        raise Conflict('此書不屬於系列')
    if action == 'evidence':
        fields(body, ('action', 'claim'))
        detail = series_memory.detail(store, series, body['claim'])
        return dict(proof=detail['proof'], flags=detail['flags'], issue=detail['issue'],
                    paired=len(detail['languages']) > 1)
    fields(body, ('action', 'claim', 'edits'))
    fields(body['edits'], ('surface', 'original', 'quote', 'original_quote', 'note'),
           ('speaker', 'listener', 'subject', 'predicate', 'object', 'form'))
    row = series_memory.get(store, series, body['claim'])
    if row['state'] != 'candidate':
        raise Conflict('只能修正尚未核准的系列候選')
    original = json.loads(row['item'])
    item = dict(original, **body['edits'])
    if item['kind'] not in ('name', 'address') and item['form'] != original['form']:
        raise Conflict('只有人名或稱呼能修改稱呼形式')
    update = dict(claim=body['claim'], decision='edit', item=item)
    if item['kind'] == 'relation' and any(item[k] != original[k] for k in ('subject', 'object')):
        # Reversing or replacing a relation cannot carry the old identity bindings.
        context = json.loads(row['context'])
        update['context'] = {k: v for k, v in context.items() if k not in ('subject_entity', 'object_entity')}
    return series_memory.decide(store, series, update)


def _write(store, bid, body):
    action = body['action']
    if action in ('assign_reference','withdraw_reference'):
        import manual_reference
        return manual_reference.decide(store, bid, body)
    if action == 'apply':
        return _apply(store, bid, body)
    if action == 'undo':
        fields(body, ('action', 'id'))
        cid = key(body['id'])
        row = store.db.execute("SELECT id FROM changes WHERE id=? AND book=? AND state='applied'",
                               (cid, bid)).fetchone()
        if not row:
            raise Conflict('找不到本書可撤回的批次，請重新載入')
        return _outcome(store, bid, store.undo_change(cid), 'reverted')
    if action == 'edit_claim':
        return _series(store, bid, action, body)
    fields(body, ('action', 'term'))
    term = body['term']
    fields(term, ('id', 'version', 'kind', 'source', 'target', 'aliases', 'note'))
    if (type(term['version']) is not int or term['version'] < 0
            or (term['id'] is None) != (term['version'] == 0)):
        raise Conflict('請重新核對詞條版本')
    if term['id'] is not None:
        key(term['id'])
    if (not isinstance(term['aliases'], list) or any(not isinstance(a, str) or not a.strip()
            for a in term['aliases']) or not all(isinstance(term[k], str) for k in ('source', 'target', 'note'))):
        raise ValueError('請核對表記、譯名、別名及備註格式')
    if any(t['source'] == term['source'].strip() and t['id'] != term['id'] for t in store.terms(bid)):
        raise Conflict('此表記已有對應詞條，請先開啟原詞條核對')
    return dict(id=store.save_term(bid, term), version=term['version'] + 1)


def execute(store, bid, body):
    action = body.get('action')
    write = action in ('apply', 'undo', 'edit_claim', 'save', 'assign_reference', 'withdraw_reference')
    with store.atomic_write() if write or action == 'preview' else store.lock:
        hierarchy.parent_series(store, bid)
        if write:
            command = key(body.get('command_id'))
            intent = digest(['native-knowledge', body])
            known = _receipt(store, bid, command, intent)
            if known:
                return dict(known, replayed=True)
            result = _write(store, bid, {k: v for k, v in body.items() if k != 'command_id'})
            return _record(store, bid, command, intent,
                           dict(action='knowledge_' + action, state='saved', result=result))
        if action == 'preview':
            fields(body, ('action', 'spec'))
            return _plan(store, bid, body['spec'])[1]
        if action == 'history':
            return _history(store, bid)
        if action == 'terms':
            return store.terms(bid)
        if action == 'examples':
            return _examples(store, bid, key(body.get('id')))
        if action in ('series', 'evidence'):
            return _series(store, bid, action, body)
        raise ValueError('不支援的知識操作')
