"""Saved, occurrence-addressable rename plans. All offsets refer to the original text."""
from bisect import bisect_left
import json
import re
import time

import book_pipeline
import context_positions
import epub
import finalization
import manual_review
from store import Conflict, dumps, uid


REASONS = {
    'finalized': '已人工定案',
    'stale': '人工定案依據已變更，需先重新確認或解除定案',
    'locked': '已鎖定',
    'manual_edit': '受保護的人工修改',
    'working_copy': '有未保存的草稿',
    'manual_hold': '人工保留待判',
    'manual_reject': '人工駁回並保留現稿',
}


def _protection(store, unit, author, *, undo=False):
    status = finalization.status(store, unit)
    attention = manual_review.decision(store, unit)
    reasons = []
    if status['state'] in ('finalized', 'stale'):
        reasons.append(status['state'])
    if attention:
        reasons.append('manual_' + attention['action'])
    if store.db.execute('SELECT 1 FROM workspace_drafts WHERE unit=?', (unit['id'],)).fetchone():
        reasons.append('working_copy')
    # Undo is restricted to the exact locked revision written by this operation.
    if not undo:
        if unit['locked']:
            reasons.append('locked')
        if author in ('人工', '人工批次修改'):
            reasons.append('manual_edit')
    return dict(locked=bool(unit['locked']), finalization=status['state'],
                decision_id=status.get('decision', {}).get('id'), excluded_reasons=reasons)


def _occurrences(unit, text, old):
    parts = unit.get('parts') or [unit]
    for index, (offset, value) in enumerate(context_positions.split_unit(unit, text)):
        if not old.search(value):
            continue
        part = parts[index]
        visible, offsets = context_positions.inline_text(value, part['mapping'])
        edges = set(context_positions.cluster_edges(visible))
        # Avoid re-encoding a long paragraph prefix for every repeated hit.
        pairs = [i for i, ch in enumerate(visible) if ord(ch) > 0xffff]
        count = 0
        # Require a contiguous, visible match. A hit may not edit a marker,
        # ruby reading, part of a combining sequence or a cross-tag range.
        for match in old.finditer(value):
            start, end = match.span()
            left = bisect_left(offsets, start)
            right = left + end - start
            if (right > len(offsets) or left not in edges or right not in edges
                    or offsets[left] != start or offsets[right - 1] != end - 1):
                continue
            yield dict(id=uid(), part_index=index, part_id=part['id'], occurrence_index=count,
                       block=part.get('block_id', part['id']), cp=[left, right],
                       utf16=[i + bisect_left(pairs, i) for i in (left, right)],
                       start_cp=offset + start, end_cp=offset + end,
                       part_start_cp=start, part_end_cp=end, checked=False)
            count += 1


def _replace(text, hits, new):
    if len(text) + sum(len(new) - (h['end_cp'] - h['start_cp']) for h in hits) > 200000:
        raise epub.EpubError('替換後譯文過長，請縮小替換範圍')
    result = []
    cursor = 0
    for hit in hits:
        result.extend((text[cursor:hit['start_cp']], new))
        cursor = hit['end_cp']
    result.append(text[cursor:])
    return ''.join(result)


def preview(store, book, old, new, chapter):
    if not all(isinstance(s, str) and s for s in (old, new)) or old == new:
        raise ValueError('請提供不同的舊譯名與新譯名')
    needle = re.compile(re.escape(old))
    items = []
    with store.atomic_write():
        book_pipeline.block_manual(store, book)
        rows = store.db.execute('''SELECT u.id,r.text,r.author FROM units u
            JOIN revisions r ON r.id=u.selected AND r.unit=u.id
            WHERE u.book=? AND (? IS NULL OR u.chapter=?) AND instr(r.text,?)>0
            AND u.id NOT IN (SELECT member FROM unit_groups) ORDER BY u.ordinal''',
            (book, chapter, chapter, old))
        for row in rows:
            unit = store.unit(row['id'])
            text = row['text']
            hits = list(_occurrences(unit, text, needle))
            if not hits:
                continue
            after = _replace(text, hits, new)
            epub.validate_text(unit, after)
            items.append(dict(unit=unit['id'], chapter=unit['chapter'], ordinal=unit['ordinal'],
                              source=unit['source_text'], source_sha256=unit['source_sha256'],
                              mapping=unit['mapping'], boundaries=unit.get('boundaries', []),
                              base=unit['selected'], version=unit['version'], before=text, after=after,
                              hit_count=len(hits), occurrences=hits, checked=False,
                              **_protection(store, unit, row['author'])))
        plan = dict(old=old, new=new, items=items, unit_count=len(items),
                    hit_count=sum(p['hit_count'] for p in items),
                    excluded_count=sum(p['hit_count'] for p in items if p['excluded_reasons']))
        cid = uid()
        store.db.execute('INSERT INTO changes VALUES(?,?,?,?,?)', (cid, book, dumps(plan), '[]', 'preview'))
        return dict(id=cid, **plan)


def _selected(plan, ids):
    if not isinstance(ids, list) or not ids or not all(isinstance(k, str) for k in ids):
        raise ValueError('請勾選要修改的位置')
    if len(ids) > 500:
        raise ValueError('每次最多勾選 500 項，請縮小範圍')
    remaining = set(ids)
    if len(remaining) != len(ids):
        raise ValueError('不可重複勾選同一位置')
    selected = []
    for item in plan['items']:
        if 'occurrences' not in item:
            raise Conflict('舊預覽沒有逐處位置與定案依據，請重新預覽')
        if item['unit'] in remaining:
            # Older clients explicitly select a whole unit. Never allow a
            # second, narrower selection of the same unit in that request.
            remaining.remove(item['unit'])
            hits = item['occurrences']
        else:
            hits = [h for h in item['occurrences'] if h['id'] in remaining]
            remaining.difference_update(h['id'] for h in hits)
        if hits:
            selected.append(dict(item, after=_replace(item['before'], hits, plan['new']),
                                 selected_ids=[h['id'] for h in hits]))
    if remaining:
        raise ValueError('勾選範圍與預覽不符')
    return selected


def _validate(store, book, item, *, undo=False):
    key = item['unit']
    row = store.db.execute('''SELECT r.text,r.author FROM units u
        LEFT JOIN revisions r ON r.id=u.selected AND r.unit=u.id
        WHERE u.id=? AND u.book=? AND u.id NOT IN (SELECT member FROM unit_groups)''',
        (key, book)).fetchone()
    if not row:
        raise Conflict('區塊已不存在或不在本書範圍')
    unit = store.unit(key)
    current = _protection(store, unit, row['author'], undo=undo)
    current.update(version=unit['version'], selected=unit['selected'])
    item['current'] = current
    reasons = current['excluded_reasons'] or (item.get('excluded_reasons') if not undo else [])
    if reasons:
        raise Conflict('、'.join(REASONS[r] for r in reasons) + '，請先處理後重新預覽')
    if ('decision_id' in item and (current['decision_id'] != item['decision_id']
                                   or current['finalization'] != item['finalization'])):
        raise Conflict('人工定案狀態已變更，請重新確認')
    if (unit['chapter'] != item['chapter'] or unit['source_text'] != item['source']
            or unit['source_sha256'] != item.get('source_sha256', unit['source_sha256'])
            or unit['mapping'] != item['mapping'] or unit.get('boundaries', []) != item.get('boundaries', [])
            or unit['version'] != item['result_version' if undo else 'version']
            or unit['selected'] != item['result' if undo else 'base']
            or row['text'] != item['after' if undo else 'before']):
        raise Conflict('原文、選稿或版本已變更')
    if undo:
        if not current['locked'] or row['author'] != '人工批次修改':
            raise Conflict('批次稿或鎖定狀態已變更')
        if not store.db.execute('SELECT 1 FROM revisions WHERE id=? AND unit=? AND text=?',
                                (item['base'], key, item['before'])).fetchone():
            raise Conflict('找不到原選稿')
    epub.validate_text(unit, item['before' if undo else 'after'])
    return current


def _write(store, book, item, *, undo=False):
    with store.atomic_write():
        current = _validate(store, book, item, undo=undo)
        if undo:
            rid = item['base']
        else:
            rid = uid()
            store.db.execute('INSERT INTO revisions VALUES(?,?,?,?,?,NULL)',
                             (rid, item['unit'], item['after'], '人工批次修改', time.time()))
        changed = store.db.execute('''UPDATE units SET selected=?,version=version+1,locked=?
            WHERE id=? AND book=? AND version=? AND selected IS ? AND locked=?
            AND NOT EXISTS(SELECT 1 FROM workspace_drafts WHERE unit=units.id)
            AND id NOT IN (SELECT member FROM unit_groups)''',
            (rid, int(item['locked']) if undo else 1, item['unit'], book,
             current['version'], current['selected'], int(undo)))
        if changed.rowcount != 1:
            raise Conflict('選稿或鎖定狀態已變更，請重新確認')
        if undo:
            return dict(item, status='reverted', reverted_version=current['version'] + 1)
        return dict(item, status='applied', result=rid, result_version=current['version'] + 1)


def commit(store, cid, ids=None, *, undo=False):
    expected = 'applied' if undo else 'preview'
    with store.atomic_write():
        row = store.db.execute('SELECT * FROM changes WHERE id=?', (cid,)).fetchone()
        if not row or row['state'] != expected:
            raise Conflict('找不到可撤回的修改' if undo else '預覽已套用或不存在')
        book_pipeline.block_manual(store, row['book'])
        items = json.loads(row['result']) if undo else _selected(json.loads(row['plan']), ids)
        results = []
        for item in items:
            if undo and item['status'] != 'applied':
                results.append(item)
                continue
            try:
                results.append(_write(store, row['book'], item, undo=undo))
            except Conflict as exc:
                results.append(dict(item, status='conflict', reason=str(exc)))
        state = 'reverted' if undo else 'applied' if any(p['status'] == 'applied' for p in results) else 'conflict'
        changed = store.db.execute('UPDATE changes SET result=?,state=? WHERE id=? AND state=?',
                                   (dumps(results), state, cid, expected))
        if changed.rowcount != 1:
            raise Conflict('修改狀態已變更，整批未寫入')
        return results
