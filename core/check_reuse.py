"""Carry only version-bound decisions backed by original durable receipts."""
import json
import check_targets
import chapter_review
import receipt_scope
from store import dumps


def _origins(store, book, review, keys):
    """Follow host-created provenance, never service-supplied review identifiers."""
    pending = [(review, set(keys))]
    origins = {}
    while pending:
        current, allowed = pending.pop()
        needed = allowed - origins.get(current, set())
        if not needed:
            continue
        snap = receipt_scope.verify_packet(store, current, book)
        origins.setdefault(current, set()).update(needed)
        if snap.get('_unit_origins'):
            for link in snap['_unit_origins']:
                pending.append((link['review'], needed.intersection(link['units'])))
        elif snap.get('_derived_from'):
            pending.append((snap['_derived_from'], needed))
    return origins


def retained(store, run, chapter, stage, review, snapshot, items):
    """Window positions, models and budgets are not decision identities."""
    if not check_targets.modern(snapshot) or not items:
        return {}
    if not store.db.execute("SELECT 1 FROM sqlite_master WHERE name='book_pipelines'").fetchone():
        return {}
    config = store.db.execute('SELECT config FROM book_pipelines WHERE id=?', (run,)).fetchone()
    if not config or json.loads(config[0])['translation'].get('draft_policy', 'reuse') != 'reuse':
        return {}
    book = snapshot['_book']
    draft = chapter_review.units(snapshot)
    roots = _origins(store, book, review, draft)
    if not roots:
        return {}
    graph_origin = receipt_scope.verify_packet(store, review, book).get('_graph_origin', review)
    candidates = {item['id']: item for item in items}
    found = {}
    seen = set()
    records = store.db.execute("""SELECT c.request,c.data,r.snapshot,r.receipt FROM pipeline_checks c
        JOIN requests r ON r.id=c.request JOIN book_pipelines b ON b.id=c.run
        WHERE b.book=? AND c.chapter=? AND c.stage=? AND c.run!=? AND r.receipt IS NOT NULL
        AND json_extract(r.snapshot,'$._check_review') IN (SELECT value FROM json_each(?))
        ORDER BY c.created DESC,c.rowid DESC""", (book, chapter, stage, run, dumps(list(roots))))
    for rid, raw, packet, receipt in records:
        saved = json.loads(receipt)
        if not saved.get('saved') or saved.get('check_id') != rid:
            continue
        old = json.loads(packet)
        if old.get('_resolution') or old.get('_book') != book:
            continue
        origin = old['_check_review']
        prior = {i['id']: i for i in old['check_items']}
        old_units = chapter_review.units(old)
        for decision in json.loads(raw)['decisions']:
            key = decision['id']
            if key in seen or key not in candidates:
                continue
            seen.add(key)
            item = candidates[key]
            prev = prior.get(key)
            if (not prev or prev.get('target_version') != item.get('target_version')
                    or decision.get('target_version') != item.get('target_version')
                    or prev.get('prior_objection') != item.get('prior_objection')):
                continue
            if item['kind'] == 'unit':
                uid = item['unit_id']
                if uid not in roots[origin] or uid not in old_units:
                    continue
                target = old_units[uid]['proposed_translation']
                sha = snapshot['_sources'][uid]['source_sha256']
                if not check_targets.matches(decision, stage, key, target, sha):
                    continue
            elif origin not in (review,graph_origin) or not check_targets.matches(decision, stage, key, item['value']):
                continue
            evidence = decision.get('evidence', {})
            source = snapshot['_sources'].get(evidence.get('unit_id'))
            if not source or not evidence.get('quote') or evidence['quote'] not in source['text']:
                continue
            found[key] = dict(decision=decision, request=rid)
    return found


def pending_packets(packets, saved, scope):
    for packet in packets:
        todo = [i for i in packet['check_items'] if i['id'] not in saved]
        if todo:
            yield packet if len(todo) == len(packet['check_items']) else scope(packet, todo)
