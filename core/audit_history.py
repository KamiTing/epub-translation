"""Describe the historical input, with no fallback to today's manuscript."""
import json
import re

import chapter_review
import epub
import selection_evidence
import stage_windows


def visible(text):
    return re.sub(r'\[\[[a-f0-9]{8}:\d+\]\]', '', text)


def _decision_times(store, detail, stage, rows, plan):
    """Bind each displayed verdict to its own receipt, never the run's start."""
    by_id = {}
    for row in rows:
        for vote in json.loads(row['data'])['decisions']:
            by_id.setdefault(vote['id'], []).append((vote, row.get('created')))
    # A reconciled plan can reuse just one vote from a different run. Only
    # follow its explicit request link, scoped to the original book and stage.
    if plan:
        retained = json.loads(store.db.execute(
            "SELECT json_extract(data,'$.retained') FROM stage_window_plans WHERE id=?", (plan,)
        ).fetchone()[0] or '{}')
        refs = {v['request'] for v in retained.values() if v.get('request')}
        for key in retained:
            by_id.pop(key, None)
        linked = store.rows("""SELECT c.request,c.data,c.created FROM pipeline_checks c
            JOIN book_pipelines b ON b.id=c.run
            WHERE c.request IN (SELECT value FROM json_each(?)) AND c.chapter=? AND c.stage=?
            AND b.book=(SELECT book FROM book_pipelines WHERE id=?)""",
            (json.dumps(list(refs)), detail['chapter'], stage, detail['run']))
        for row in linked:
            for vote in json.loads(row['data'])['decisions']:
                pin = retained.get(vote['id'])
                if pin and pin.get('request') == row['request'] and pin['decision'] == vote:
                    by_id[vote['id']] = [(vote, row['created'])]

    def saved_at(vote):
        parts = vote.get('fragment_decisions')
        if parts:
            times = [saved_at(part) for part in parts]
            return max(times) if None not in times else None
        # Equality includes version, target hash, verdict, reason and evidence.
        dates = {t for original, t in by_id.get(vote['id'], ()) if original == vote}
        return dates.pop() if len(dates) == 1 else None

    return {v['id']: saved_at(v) for v in detail[stage]['decisions']}


def _snapshot(store, detail, stage, *, include_times=False):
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
                AND b.rowid <= (SELECT rowid FROM book_pipelines WHERE id=?)
                AND EXISTS(SELECT 1 FROM pipeline_checks c WHERE c.run=p.run
                    AND c.chapter=p.chapter AND c.stage=?) ORDER BY (p.run=?) DESC,b.created DESC,b.rowid DESC""",
                (detail['chapter'], review, detail['run'], detail['run'], stage, detail['run']))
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
    rows = store.rows("""SELECT c.data,c.created,r.snapshot FROM pipeline_checks c JOIN requests r ON r.id=c.request
         WHERE c.run=? AND c.chapter=? AND c.stage=? ORDER BY c.created DESC,c.rowid DESC""",
         (run, detail['chapter'], stage))
    row = next((r for r in rows if json.loads(r['data']) == result), None)
    snap, plan = (json.loads(row['snapshot']), None) if row else stage_windows.completed_plan(
        store, run, detail['chapter'], stage, result)
    times = _decision_times(store, detail, stage, rows, plan) if include_times else {}
    archived = {}
    if not snap:
        for saved in rows:
            packet = json.loads(saved['snapshot'])
            for entry in json.loads(saved['data'])['decisions']:
                archived.setdefault(entry['id'], []).append((entry, packet))
    return snap, archived, run != detail['run'], times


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


def enrich(store, detail, *, include_times=False, rounds=None):
    states = {}
    result = detail.get('result') or {}
    if result.get('pending_units') and detail.get('review'):
        saved = store.db.execute('SELECT snapshot,data FROM chapter_reviews WHERE id=?',
                                 (detail['review'],)).fetchone()
        if saved:
            review = dict(snap=json.loads(saved['snapshot']), data=json.loads(saved['data']))
            states = selection_evidence.candidate_states(store,detail,result,review,rounds=rounds)
            notes = selection_evidence.unresolved_states(store,None,detail['chapter'],result,review)
            if notes:
                detail['resolution_notes'] = notes
    for stage in ('audit', 'recheck'):
        if not detail.get(stage):
            continue
        snap, archived, carried, times = _snapshot(store, detail, stage, include_times=include_times)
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
            if include_times:
                comparison['checked_at'] = times.get(decision['id'])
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
                    if unit in states and comparison.get('target_kind') == 'candidate':
                        comparison['adoption'] = states[unit]
                    note = detail.get('resolution_notes', {}).get(unit)
                    if note and comparison.get('available'):
                        import check_targets
                        target = units[unit].get('proposed_translation')
                        source = review['snap']['_sources'][unit]['source_sha256']
                        if (target and decision.get('target_version')
                                and check_targets.matches(decision,stage,key,target,source)
                                and epub.digest(target.encode()) == outcome['coverage_target']):
                            comparison['adoption'] = note['title']
                elif unit in result.get('applied', []) and comparison.get('changed'):
                    comparison['adoption'] = '已套用'
            elif any(i.get('id') == key for i in result.get('pending_relationships', [])):
                comparison['adoption'] = '未採用，仍待確認'
            if carried:
                decision['comparison']['carried'] = True
    return detail
