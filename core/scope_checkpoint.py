"""Carry independent unit analysis across a change of selection.

Never put an old whole-book prompt, summary or out-of-selection lookup table in
a smaller job. The new review is a local view of immutable receipts. It neither
publishes a new chapter understanding nor changes its parents.
"""
import json

import chapter_review
import checkpoint_artifacts
import check_targets
import glossary_dependencies
import receipt_scope
import person_search
import workflow_policy
from store import Conflict


def _compatible(store, snap, data, keys, terms, review):
    candidates = {c['unit_id']: c['text'] for c in data['candidates']}
    drafts = chapter_review.units(snap)
    for key in keys:
        u = store.unit(key)
        if (key not in drafts or u['source_sha256'] != snap['_sources'][key]['source_sha256']
                or not glossary_dependencies.matches_unit(snap, terms, key)
                or not person_search.matches(store, snap, u)):
            continue
        selected = store.db.execute('SELECT text FROM revisions WHERE unit=? AND id=?',
                                    (key, u['selected'])).fetchone()
        if not selected or selected[0] not in (drafts[key]['editable_translation'], candidates.get(key)):
            continue
        if key in candidates and check_targets.withdrawn(store, review, key, candidates[key]):
            continue
        yield key


def find(store, run, chapter, plan, ids):
    # Never walk through a newer unsuccessful analysis to an older approval.
    remaining = set(plan['targets']) - set(plan['drafts']['translate'])
    if not remaining:
        return
    terms = store.terms(run['book'])
    links = []
    rows = store.db.execute("""SELECT p.*, r.snapshot,r.data FROM pipeline_chapters p
        JOIN book_pipelines b ON b.id=p.run JOIN chapter_reviews r ON r.id=p.review
        WHERE b.book=? AND p.chapter=? AND p.run!=? ORDER BY b.created DESC,p.rowid DESC""",
        (run['book'], chapter, run['id']))
    for record in rows:
        if not remaining:
            break
        row = dict(record)
        snap = json.loads(row['snapshot'])
        prior = set(chapter_review.units(snap))
        keys = remaining.intersection(prior)
        if not keys:
            continue
        result = json.loads(row['result'] or '{}')
        if prior <= set(result.get('reused_units', [])):
            continue
        remaining.difference_update(keys)
        # Only carry between distinct scopes. Failed checks in a repeated
        # identical scope keep the explicit retry semantics of the old pipeline.
        if set(snap['_sources']) == set(ids) and prior == set(plan['targets']):
            continue
        if not checkpoint_artifacts.has_receipt(store, row['review']):
            continue
        import reference_examples
        if not reference_examples.current_review(store,run['book'],row['review'],snapshot=snap):
            continue
        keys -= receipt_scope.invalid_units(store,run['book'],row['review'],snap,result)
        if not keys:
            continue
        data = json.loads(row['data'])
        # An omission or a negative vote cannot silently become an approval.
        blocked = set(result.get('pending_units', ())) | set(result.get('locked', ()))
        checked = {}
        approved = {i['unit_id']: i['text'] for i in data.get('candidates', [])}
        units = chapter_review.units(snap)
        for stage in ('audit','recheck'):
            for v in json.loads(row[stage] or '{}').get('decisions',[]):
                if v['id'].startswith('unit:'):
                    key = v['id'][5:]
                    if v['verdict'] != 'approved':
                        blocked.add(key)
                    elif key in keys and v.get('target_version'):
                        text = approved.get(key, units[key]['editable_translation'])
                        proof = v.get('evidence', {})
                        if (proof.get('unit_id') in ids and proof.get('quote')
                                and check_targets.matches(v,stage,v['id'],text,snap['_sources'][key]['source_sha256'])):
                            checked.setdefault(key, []).append(stage)
        # Do not project a counterexample away. Reanalyse if the new request
        # cannot carry all evidence for a disputed statement.
        for evidence in data.get('scene_evidence', []):
            evidence_ids = {e['unit_id'] for e in evidence.get('support', []) + evidence.get('counter', [])}
            if evidence.get('counter') and not evidence_ids <= set(ids):
                blocked.update(evidence_ids)
        chosen = set(_compatible(store,snap,data,keys-blocked,terms,row['review']))
        if chosen:
            links.append(dict(review=row['review'], run=row['run'],
                              units=[k for k in ids if k in chosen],
                              checked={k:checked[k] for k in sorted(chosen) if k in checked}))
    if not links:
        return
    covered = {key for link in links for key in link['units']}
    fresh = [key for key in plan['targets'] if key not in covered]
    plan.update(carry=links, fresh=fresh)
    if not fresh:
        policy = workflow_policy.normalize(json.loads(run['config']).get('workflow'))
        owed = [stage for stage in workflow_policy.requirements(policy)
                if any(stage not in link['checked'].get(k, ()) for link in links for k in link['units'])]
        plan['next_stage'] = owed[0] if owed else 'apply'
        plan['long_calls'] = len(owed)


def _read(store, book, link):
    row = store.db.execute("""SELECT r.snapshot,r.data,p.result FROM chapter_reviews r
        JOIN pipeline_chapters p ON p.review=r.id
        WHERE r.book=? AND r.id=? AND p.run=?""",
        (book, link['review'], link['run'])).fetchone()
    if not row or not checkpoint_artifacts.has_receipt(store, link['review']):
        raise Conflict('找不到已保存的理解回執')
    snap, data = json.loads(row['snapshot']),json.loads(row['data'])
    keys = set(link['units'])
    if (keys & receipt_scope.invalid_units(store,book,link['review'],snap,json.loads(row['result'] or '{}'))
            or keys != set(_compatible(store,snap,data,keys,store.terms(book),link['review']))):
        raise Conflict('原有核對依據已變更，未沿用舊結果')
    return snap,data


def combine(store, run, row, plan, fresh):
    """Reconstruct the exact current working view inside the execution transaction."""
    book = run['book']
    chapter = row['chapter']
    keys = set(plan['targets'])
    selected = chapter_review.prepare(store, book, [chapter], 400000, store.terms(book),
                                      mode='combined', for_windows=True, only=keys)
    if set(chapter_review.units(selected)) != keys:
        raise Conflict('原選區的人工定案狀態已變更')
    selected['_reused_units'] = plan['reused']
    links = list(plan['carry'])
    if fresh:
        links.insert(0, dict(review=fresh, run=run['id'], units=plan['fresh']))
    selected['_unit_origins'] = [dict(link) for link in links]
    selected['_derived_from'] = links[0]['review']
    chosen = chapter_review.units(selected)
    data = dict(candidates=[], issues=[], terms=[], uncertainties=[], scene_evidence=[],
                context=dict(overview='沿用已核對位置的理解結果，未建立新章節摘要。', chapters=[]),
                entity_graph=dict(entities=[], aliases=[], relations=[]))
    # A new source window can supply its own graph, but a partial selection
    # never republishes prior chapter-wide evidence under new permissions.
    deferred = []
    for link in links:
        if link['review'] == fresh:
            origin = store.db.execute('SELECT snapshot,data FROM chapter_reviews WHERE id=? AND book=?',
                                      (fresh,book)).fetchone()
            snap, values = json.loads(origin[0]),json.loads(origin[1])
            if set(chapter_review.units(snap)) != set(link['units']):
                raise Conflict('新理解回執不符合剩餘範圍')
            chapter_review.verify(store,snap)
            for field in ('entity_graph','fact_graph','counter_evidence','analysis_deferred'):
                if field in values:
                    data[field] = values[field]
        else:
            snap, values = _read(store, book, link)
            from book_pipeline import items
            graph = items(values['entity_graph'])
            support = {e['unit_id'] for e in values.get('fact_graph',{}).get('evidence',[])}
            support.update(item['value']['evidence']['unit_id'] for item in graph if item['value'].get('evidence'))
            if (graph and support and support <= set(link['units'])
                    and not any(data['entity_graph'].values()) and not data.get('fact_graph')):
                for field in ('entity_graph','fact_graph','counter_evidence'):
                    if field in values:
                        data[field] = values[field]
                selected['_graph_origin']=link['review']
                graph=[]
            for item in graph:
                if item['value'].get('evidence',{}).get('unit_id') in link['units']:
                    deferred.append(dict(item,id='carry:'+link['review']+':'+item['id']))
        import product_links
        detached = None if link['review'] in (fresh,selected.get('_graph_origin')) else link['review']
        data.setdefault('text_dependencies',[]).extend(product_links.project(values,link['units'],detached))
        for key in link['units']:
            if selected['_sources'][key]['source_sha256'] != snap['_sources'][key]['source_sha256']:
                raise Conflict('原文已改變，舊回執不適用')
        for c in values['candidates']:
            if c['unit_id'] in link['units'] and c['text'] != chosen[c['unit_id']]['editable_translation']:
                data['candidates'].append(c)
        data['issues'].extend(i for i in values.get('issues',[]) if i['unit_id'] in link['units'])
        for record in values.get('scene_evidence', []):
            proof = record.get('support',[]) + record.get('counter',[])
            if proof and all(e['unit_id'] in link['units'] for e in proof):
                data['scene_evidence'].append(record)
    data.setdefault('analysis_deferred', []).extend(deferred)
    return checkpoint_artifacts.materialize(store, dict(snapshot=selected,data=data,
                                                        from_review=links[0]['review']))
