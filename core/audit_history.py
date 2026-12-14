"""Describe the historical input, with no fallback to today's manuscript."""
import json
import re

import chapter_review
import stage_windows


def visible(text):
    return re.sub(r'\[\[[a-f0-9]{8}:\d+\]\]', '', text)


def _snapshot(store, detail, stage):
    """Locate original receipts for a checkpoint carried by a later run."""
    run = detail['run']
    review = detail.get('review')
    result = detail[stage]
    if review:
        visited = set()
        while review and review not in visited:
            visited.add(review)
            # Only a receipt for this review (or its explicit parent) in
            # the same book and chapter can supply a historical comparison.
            prior = store.rows(f"""SELECT p.run,p.{stage} AS decisions FROM pipeline_chapters p
                JOIN book_pipelines b ON p.run=b.id WHERE p.chapter=? AND p.review=?
                AND b.book=(SELECT book FROM book_pipelines WHERE id=?) AND p.{stage} IS NOT NULL
                AND EXISTS(SELECT 1 FROM pipeline_checks c WHERE c.run=p.run
                    AND c.chapter=p.chapter AND c.stage=?) ORDER BY b.created DESC,b.rowid DESC""",
                (detail['chapter'], review, detail['run'], stage))
            for row in prior:
                saved = json.loads(row['decisions'])
                if all(d in saved['decisions'] for d in result['decisions']):
                    run, result = row['run'], saved
                    break
            else:
                parent = store.db.execute("""SELECT json_extract(snapshot,'$._derived_from')
                       FROM chapter_reviews WHERE id=?""", (review,)).fetchone()
                review = parent[0] if parent else None
                continue
            break
    rows = store.rows("""SELECT c.data,r.snapshot FROM pipeline_checks c JOIN requests r ON r.id=c.request
         WHERE c.run=? AND c.chapter=? AND c.stage=? ORDER BY c.created DESC,c.rowid DESC""",
         (run, detail['chapter'], stage))
    row = next((r for r in rows if json.loads(r['data']) == result), None)
    snap = json.loads(row['snapshot']) if row else stage_windows.completed_input(store, run, detail['chapter'], stage, result)
    archived = {}
    if not snap:
        for saved in rows:
            packet = json.loads(saved['snapshot'])
            for entry in json.loads(saved['data'])['decisions']:
                archived.setdefault(entry['id'], []).append((entry, packet))
    return snap, archived, run != detail['run']


def _comparison(evidence, item, units):
    if not item:
        return {'available': False}
    if item['kind'] != 'unit':
        result = {'available': True, 'kind': item['kind'], 'value': item.get('value', {})}
    else:
        uid = item['unit_id']
        u = units.get(uid, {})
        before, after = u.get('editable_translation'), u.get('proposed_translation')
        if not isinstance(before, str) or not isinstance(after, str):
            return {'available': False}
        position = evidence.get('_check_anchors', {}).get(uid, {}).get('position')
        if position is None:
            position = list(units).index(uid)
        result = dict(available=True, kind='unit', title='區塊 ' + str(position + 1),
                      before=visible(before), after=visible(after), changed=before != after,
                      source=visible(u.get('source_text', '')))
        if item.get('target_kind'):
            result.update(target_kind=item['target_kind'], change_count=len(u.get('changes', [])))
        if item.get('prior_objection'):
            result['prior_objection'] = item['prior_objection']
    proofs = [evidence['proofs'][k] for k in item.get('proof_ids', [])]
    if proofs:
        result['evidence_groups'] = [{kind: p[kind] for kind in ('support', 'counter')} for p in proofs]
    return result


def enrich(store, detail):
    for stage in ('audit', 'recheck'):
        if not detail.get(stage):
            continue
        snap, archived, carried = _snapshot(store, detail, stage)
        cache = {}
        for decision in detail[stage]['decisions']:
            evidence = snap or next((packet for entry, packet in archived.get(decision['id'], [])
                                     if entry == decision), None)
            if not evidence:
                decision['comparison'] = {'available': False}
                continue
            if id(evidence) not in cache:
                cache[id(evidence)] = (chapter_review.units(evidence), {i['id']: i for i in evidence['check_items']})
            units, items = cache[id(evidence)]
            decision['comparison'] = _comparison(evidence, items.get(decision['id']), units)
            comparison = decision['comparison']
            result = detail.get('result') or {}
            key = decision['id']
            if key.startswith('unit:'):
                unit = key[5:]
                outcome = result.get('unit_outcomes', {}).get(unit, {})
                if outcome.get('reason') == 'machine_resolved':
                    comparison['adoption'] = '另有機器處理結果'
                elif unit in result.get('locked', []):
                    comparison['adoption'] = '保留鎖定稿'
                elif unit in result.get('pending_units', []):
                    comparison['adoption'] = '保留現稿，疑點未解' if outcome.get('reason') != 'await_human' else '待人工確認'
                elif unit in result.get('applied', []) and comparison.get('changed'):
                    comparison['adoption'] = '已套用'
            elif any(i.get('id') == key for i in result.get('pending_relationships', [])):
                comparison['adoption'] = '未採用，仍待確認'
            if carried:
                decision['comparison']['carried'] = True
    return detail
