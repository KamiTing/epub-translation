"""E01. Resolve obligations by stable unit, not by chapter or transport window.

The ledger is a projection of the existing immutable review, votes, pipeline
configuration and human decisions. It is not an independent approval flag.
"""
import json

import finalization
import hierarchy
import workflow_policy
from reuse_evidence import fingerprint
from store import Conflict
from term_forms import mappings, sources

VERSION = 'work_obligations.v1'


def identities(terms, text):
    """Pin registered names, including their forms, separately from global guidance."""
    return {term['source']: dict(forms=sorted(set(sources(term))),
                                 version=fingerprint(sorted(mappings(term))))
            for term in terms if term.get('kind') == '人物'
            and any(s and s in text for s in sources(term))}


def _disputed(store, unit, status, terms):
    if 'dependencies' not in status.get('changed', ()):
        return set()
    # Only explicit changed identities, never a guess from a shared word or
    # a glossary-wide change. Legacy decisions may lack the old name map.
    current = identities(terms, unit['source_text'])
    old = json.loads(status['decision']['item'])['_finalization'].get('identities', {})
    return {word for source in current.keys() | old.keys()
            if old.get(source) != current.get(source)
            for refs in (old, current) for word in refs.get(source, {}).get('forms', ()) if word}


def partition(store, book, chapter, ids):
    """Separate manual protection from runnable work, even in forced modes."""
    selected = set(ids)
    drafts = {r[0] for r in store.db.execute(
        'SELECT d.unit FROM workspace_drafts d JOIN units u ON u.id=d.unit WHERE u.book=? AND u.chapter=?',
        (book, chapter))}
    waiting, settled, disputed = {}, {}, {}
    # Include out-of-selection decisions as *local* blockers, not model context.
    marked = {r[0] for r in store.db.execute("""SELECT DISTINCT u.id FROM units u
        JOIN human_decisions h ON h.book=u.book AND h.issue='unit:'||u.id
        WHERE u.book=? AND u.chapter=? AND u.id NOT IN (SELECT member FROM unit_groups)""",
        (book, chapter))}
    terms = None
    for key in sorted(marked):
        u = store.unit(key)
        status = finalization.status(store, u)
        if status['state'] == 'stale':
            if key in selected:
                waiting[key] = dict(reason='stale_finalization', changed=status['changed'])
            if terms is None:
                terms = store.terms(book)
            forms = _disputed(store, u, status, terms)
            if forms:
                disputed[key] = forms
        elif (status['state'] == 'finalized' and key in selected
              and u['selected'] and key not in drafts):
            settled[key] = finalization.verified_basis(u, status['decision'])
    for key in ids:
        if key in settled or key in waiting:
            continue
        if key in drafts:
            waiting[key] = dict(reason='working_copy')
            continue
        unit = store.unit(key)
        if unit['locked'] and not unit['selected']:
            waiting[key] = dict(reason='locked_missing')
            continue
        needs = [origin for origin, forms in disputed.items()
                 if any(word in unit['source_text'] for word in forms)]
        if needs:
            waiting[key] = dict(reason='identity_dependency', depends_on=needs)
    return waiting, settled


def scope(store, run, chapter, *, whole=False):
    config = json.loads(run['config'])
    ids = hierarchy.chapter_units(store, run['book'], chapter, config.get('unit_scope'), whole_only=whole)
    waiting, settled = partition(store, run['book'], chapter, ids)
    return ids, waiting, settled


def allowed(ids, waiting):
    return [k for k in ids if k not in waiting]


def review_config(store, book, chapter, profiles, config, waiting):
    limits = profiles.get('unit_scope', {})
    if waiting or str(chapter) in limits:
        ids = hierarchy.chapter_units(store, book, chapter, limits, whole_only=True)
        config['_only_units'] = allowed(ids, waiting)
    return config


def plan_rows(store, plan, ids, policy):
    """The public ledger exposes local IDs and versions, never prose or credentials."""
    required = list(workflow_policy.requirements(policy))
    processing = set(plan['targets'])
    translating = set(plan['drafts']['translate'])
    partial = set(plan['draft_only'])
    checkpoint = plan.get('checkpoint')
    carried = {k: link for link in plan.get('carry', ()) for k in link['units']}
    votes = {}
    for stage in required:
        saved = checkpoint and checkpoint.get(stage)
        votes[stage] = {v['id']: v['verdict'] for v in json.loads(saved)['decisions']} if saved else {}
    rows = []
    for key in ids:
        unit = store.unit(key)
        wait = plan['waiting'].get(key)
        previous = plan['reused'].get(key)
        checks = [] if plan.get('local') or key in partial else required
        origin = carried.get(key, {})
        checked = {s: votes[s]['unit:'+key] for s in checks if 'unit:'+key in votes[s]}
        checked.update({s: 'approved' for s in origin.get('checked', {}).get(key, ()) if s in checks})
        if wait:
            action = 'await_human'
        elif key in translating:
            action = 'translate'
        elif key in carried:
            action = next((s for s in checks if s not in checked), 'resolve' if
                          policy['review_mode']=='machine' and checks else 'apply')
        elif key in processing:
            action = plan['next_stage']
        elif previous and previous.get('pending_candidate'):
            action = 'apply'
        else:
            action = 'reuse'
        basis = {k: unit[k] for k in ('source_sha256', 'selected', 'version', 'locked')}
        rows.append(dict(unit=key, basis=basis, next_action=action,
                         reason=wait['reason'] if wait else (previous or {}).get('completion_basis', action),
                         required=checks, blocks=plan['blocks'].get(key, []),
                         checked=checked, protected=bool(wait or unit['locked'] or
                             (previous or {}).get('completion_basis')=='human_verified'),
                         receipt=origin.get('review') or (previous or {}).get('from_run') or
                             (checkpoint or {}).get('review'),
                         depends_on=wait.get('depends_on', []) if wait else []))
    return dict(version=VERSION, policy=policy, rows=rows)


def _claims(result, required, votes, review):
    """Keep independent claim identities even when their display ordinals change."""
    import book_pipeline
    pending = result.get('pending_relationships', [])
    approved = book_pipeline.items(result.get('machine_reviewed_graph') or
                                   dict(entities=[], aliases=[], relations=[]))
    rows = []
    for status, items in (('pending',pending), ('retained',approved)):
        for item in items:
            value = item.get('value', {})
            if not value:
                continue
            key = fingerprint([item['kind'], value])
            # Filtering the published graph may renumber it. Never join two
            # votes just because both happened to be "entities:0".
            matched = {stage:dict(data, target=target)
                       for target, decision in votes.items() for stage, data in decision.items()
                       if not target.startswith(('part:', 'unit:'))
                       and data.get('target_hash') == fingerprint(value)}
            rows.append(dict(claim=key, kind=item['kind'], review=review, state=status,
                             evidence_unit=value.get('evidence',{}).get('unit_id'),
                             required=required, checked=matched))
    return rows


def attach(store, run, row, result):
    """Write a local summary alongside the actual receipts in the same transaction."""
    row = dict(row)
    config = json.loads(run['config'])
    ids, waiting, _ = scope(store, run, row['chapter'])
    policy = workflow_policy.normalize(config.get('workflow'))
    reused = result.get('reuse_provenance', {})
    outcomes = result.get('unit_outcomes', {})
    if waiting.keys() & (outcomes.keys() | reused.keys()):
        raise Conflict('人工保護範圍已變更，未套用舊結果')
    local = 'local_basis' in result
    partial = config.get('unit_scope', {}).get(str(row['chapter']), {}).get('pieces', {})
    represented = set(reused) | set(outcomes) | set(waiting) | set(partial)
    if not local and set(ids) - represented:
        raise Conflict('處理清單尚有缺項，未將整章標為完成')
    result['awaiting_confirmation'] = [key for key in ids if key in waiting]
    result['waiting_reasons'] = waiting
    required = list(workflow_policy.requirements(policy)) if not local else []
    votes = {}
    for stage in required:
        for d in json.loads(row.get(stage) or '{}').get('decisions', []):
            votes.setdefault(d['id'], {})[stage] = {k: d[k] for k in
                ('target_version', 'target_hash', 'verdict') if k in d}
    result['obligations'] = dict(version=VERSION, required=required, checks=votes,
        targets=ids, pieces=partial, review=row.get('review'), policy=policy,
        claims=_claims(result,required,votes,row.get('review')),
        basis={key:{k:unit[k] for k in ('source_sha256','selected','version','locked')}
               for key in ids for unit in (store.unit(key),)})
    return bool(waiting)


def waiting_text(reason):
    return {'working_copy': '這段有未儲存的修改，請先儲存或捨棄草稿。',
            'locked_missing': '這段已鎖定且尚無選稿，請先確認內容。',
            'identity_dependency': '這段使用的稱呼涉及待確認的人工定案。先確認相關段落，再沿用已完成的工作。',
            'stale_finalization': '這段的定案依據已變更，請確認現稿或重新開啟人工審查。'}[reason]
