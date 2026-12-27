"""Read-only desktop chapter view. Scope counts durable work, never approval.

Rows in checks belong to the selected text only. A workspace copy has its own
watermark and cannot inherit votes. Actions describe a preview, never grant a
write or start a job. All branches use the same committed Store snapshot.
"""
from collections import defaultdict
import json

import audit_history
import book_pipeline
import chapter_review
import chapter_routes
import check_targets
import dispatch_state
import drafts
import hierarchy
import manual_review
import paragraph_drafts
import progress_cache
import reuse_plan
import review_state
import work_obligations
import workflow_policy
from reuse_evidence import fingerprint
from store import Conflict, dumps


def _scope(store, bid, body, units, blocks):
    chapter = body['chapter']
    run_id = body.get('run_id')
    stage = None
    if run_id is not None:
        if not isinstance(run_id, str) or not run_id:
            raise ValueError('工作識別碼無效')
        row = store.db.execute("""SELECT p.config,c.stage,b.language FROM book_pipelines p
            JOIN pipeline_chapters c ON c.run=p.id JOIN books b ON b.id=p.book
            WHERE p.id=? AND p.book=? AND c.chapter=?""", (run_id,bid,chapter)).fetchone()
        if not row:
            raise Conflict('工作不屬於這本書或未選取此章')
        config = json.loads(row['config'])
        stage = row['stage']
        # Pre-routing runs used the declared book language. Never read today's setup.
        language = config.get('chapter_languages', {}).get(str(chapter), row['language'])
    else:
        languages = chapter_routes.choices(store,bid,[chapter],chapter_routes._saved(store,bid))
        language = languages.get(str(chapter))
        config = dict(translation={}, chapter_languages=languages)

    scope = config.get('unit_scope', {})
    allowed = set(hierarchy.selected(scope, chapter, units))
    spec = scope.get(str(chapter), {})
    pieces = spec.get('pieces', {})
    wanted = {k for k,b in blocks if b.unit in allowed and
              (b.unit not in pieces or b.block in pieces[b.unit])}
    if 'paragraphs' in spec and len(wanted) != spec['paragraphs']:
        raise Conflict('原工作段落已變動，請重新選取範圍')
    if 'selection' in body:
        pick = hierarchy.for_book(store,bid,body['selection'])
        if pick['chapters'] != [chapter]:
            raise Conflict('選取須限於目前章節')
        selection = pick['selection']['paragraphs']
        subset = set(next(iter(selection.values()))) if selection else {k for k,b in blocks}
        if not subset <= wanted:
            raise Conflict('選取超出原工作範圍')
        wanted = subset
        if run_id is None:
            config['unit_scope'] = pick['unit_scope']
    return language, config, wanted, stage


def _history(store, bid, chapter, units, run_id):
    """A pinned run may never claim an unrelated run's votes."""
    result = {}
    rows = store.db.execute("""SELECT p.run,p.chapter,p.review,p.audit,p.recheck,
            json_extract(b.config,'$.workflow') AS workflow,
            json_extract(p.result,'$.unit_outcomes') AS outcomes
        FROM pipeline_chapters p JOIN book_pipelines b ON b.id=p.run
        WHERE b.book=? AND p.chapter=? AND (p.audit IS NOT NULL OR p.recheck IS NOT NULL)
        AND (? IS NULL OR p.run=?) ORDER BY b.created DESC,b.rowid DESC""", (bid,chapter,run_id,run_id))
    for row in rows:
        if len(result) == len(units):
            break
        pair = defaultdict(dict)
        for stage in ('audit','recheck'):
            if not row[stage]:
                continue
            saved = json.loads(row[stage])
            votes = {d['id'][5:]:d for d in saved['decisions'] if d['id'].startswith('unit:')
                     and d['id'][5:] in units and d['id'][5:] not in result}
            if not votes:
                continue
            # Old receipts have no content hash. Use only the matching request
            # (including a carried or reconciled window), never today's draft.
            detail = dict(row)
            detail[stage] = saved
            packet, archive, carried, _ = audit_history._snapshot(store, detail, stage)
            cache = {}
            for key, vote in votes.items():
                u = units[key]
                snap = packet or next((p for v,p in archive.get(vote['id'],[]) if vote == v), None)
                target_hash = vote.get('target_hash')
                kind = None
                if snap:
                    if id(snap) not in cache:
                        cache[id(snap)] = (chapter_review.units(snap),
                                           {i['id']:i.get('target_kind') for i in snap['check_items']})
                    texts, kinds = cache[id(snap)]
                    kind = kinds.get(vote['id'])
                    target = texts.get(key,{}).get('proposed_translation')
                    if target is not None:
                        actual = fingerprint(target)
                        target_hash = actual if not target_hash or actual==target_hash else None
                same = bool(target_hash and u['selected_text'] is not None and check_targets.matches(
                    dict(vote,target_hash=target_hash),stage,vote['id'],u['selected_text'],u['source_sha256']))
                pair[key][stage] = dict(run_id=row['run'], review=row['review'], carried=carried,
                                        target_hash=target_hash, target_version=vote.get('target_version'),
                                        target_kind=kind, verdict=vote['verdict'], matches_selected=same)
        if pair:
            # Each unit may come from a different partial job. The ledger
            # predicts a future run and must not redefine a saved verdict.
            required = workflow_policy.requirements(json.loads(row['workflow'] or '{}'))
            outcomes = json.loads(row['outcomes'] or '{}')
            repairs = {}
            if any(outcomes.get(k, {}).get('reason') == 'machine_resolved' for k in pair):
                import machine_resolution
                repairs = machine_resolution.checked_rounds(store, row['run'], chapter, applied_only=True)
            for key, votes in pair.items():
                # Do not mix the initial objection with a repaired version's votes.
                # A later edit cannot inherit either stamp, even in the same run.
                for repair in repairs.get(key, []):
                    u = units[key]
                    if (repair['after'] == u['selected_text'] and repair['source_sha256'] == u['source_sha256']
                            and set(repair['checks']) == set(required)):
                        votes.clear()
                        for stage, vote in repair['checks'].items():
                            votes[stage] = dict(run_id=row['run'], review=row['review'], carried=False,
                                target_hash=vote['target_hash'], target_version=vote['target_version'],
                                target_kind='repair', verdict=vote['verdict'], matches_selected=True)
                votes['required'] = required
                votes['awaiting'] = outcomes.get(key, {}).get('reason') == 'await_human'
            result.update(pair)
    return result


def _receipts(store, bid, chapter, units):
    """Never expose models, endpoint settings, prompt text or raw receipts."""
    saved = []
    pending, blocking_edits = set(), set()
    for row in store.db.execute(f"""SELECT r.id,r.job,r.unit,u.chapter,
           json_extract(j.config,'$._pipeline_id') AS run_id,
           coalesce(json_extract(j.config,'$._pipeline_stage'),json_extract(r.snapshot,'$.task')) AS stage,
           json_extract(r.snapshot,'$._paragraph_scope.blocks') AS blocks,
           json_extract(r.snapshot,'$.source_language') AS language,
           json_extract(r.receipt,'$.candidate_id') AS revision,
           json_extract(r.receipt,'$.partial') AS partial,
           r.receipt IS NOT NULL AS received,
           CASE WHEN r.receipt IS NULL THEN r.snapshot END AS packet,
           EXISTS(SELECT 1 FROM request_dispatches d WHERE d.request=r.id AND d.state IN {dispatch_state.OPEN}) AS unresolved
        FROM requests r JOIN jobs j ON j.id=r.job JOIN units u ON r.unit=u.id
        WHERE j.book=? AND u.book=j.book AND (u.chapter=? OR (r.receipt IS NULL AND unresolved))
        ORDER BY r.rowid""", (bid,chapter)):
        state = 'received' if row['received'] else 'unresolved' if row['unresolved'] else 'no_receipt'
        if state == 'unresolved':
            targets = dispatch_state.targets(json.loads(row['packet']),row['unit'])
            if row['chapter']!=chapter and targets.isdisjoint(units):
                continue
            pending.update(targets)
            # A scoped suggestion can never select its reply. Its merge checks
            # both the revision and the version. Let the reader correct the
            # sentence meanwhile, but still block every overlapping dispatch.
            if row['stage'] != 'rewrite_selection':
                blocking_edits.update(targets)
        saved.append(dict(request=row['id'], job=row['job'], run_id=row['run_id'], unit=row['unit'],
                          stage=row['stage'], state=state, source_language=row['language'],
                          blocks=json.loads(row['blocks'] or '[]'), partial=bool(row['partial']),
                          revision=row['revision']))
    return saved, pending.intersection(units), blocking_edits


def _action(reason):
    return dict(enabled=not reason, reason=reason)


def _unit(store, u, view, parts, ledger, history, busy, pending, language, policy, blocking_edits,
          draft_items, job_active):
    key = u['id']
    active = [p for p in parts if p['in_scope']]
    final = view['_unit_states'][key]
    coverage = view['_coverage'][key]
    selected = bool(parts and u['selected_text'] is not None and all(p['saved'] for p in parts))
    draft = drafts.get(store,key)
    data = draft['data']
    working = None
    if data is not None:
        working = dict(base_version=data['version'], stale=data['version'] != u['version'],
                       text_hash=fingerprint(data['text']), check_state='unchecked')
    candidate = store.db.execute("""SELECT id FROM revisions WHERE unit=? AND id IS NOT ?
        ORDER BY created DESC,rowid DESC LIMIT 1""", (key,u['selected'])).fetchone()
    author = store.db.execute('SELECT author FROM revisions WHERE unit=? AND id=?',
                              (key,u['selected'])).fetchone()
    manual = bool(author and author[0] in ('人工','人工批次修改'))
    hold = manual_review.decision(store,u)
    # A pending verdict, a missing target and an explicit negative vote are distinct.
    required = history.get('required')
    if required is None:
        required = ledger['required'] if ledger else workflow_policy.requirements(policy)
    checks = {}
    for stage in ('audit','recheck'):
        vote = history.get(stage)
        if not selected:
            state = 'no_selection'
        elif not vote:
            state = 'unchecked'
        elif not vote['target_hash']:
            state = 'missing_evidence'
        elif not vote['matches_selected']:
            state = 'different_target'
        elif vote['carried']:
            state = 'carried_unverified'
        else:
            state = vote['verdict']
        due = stage in required and language not in chapter_routes.LOCAL
        checks[stage] = dict(required=due, state=state if due else 'not_required', evidence=vote)
    # Same-text votes alone never imply currently valid source/context dependencies.
    approved = bool(selected and any(c['required'] for c in checks.values())
                    and all(c['state']=='approved' for c in checks.values() if c['required']))
    checked = bool(approved and coverage.get('application') and coverage['semantic_verified'] is True)
    # A matching model verdict can be shown while the human decision is
    # pending. This never grants semantic verification or reuse permission.
    awaiting = (approved and history.get('awaiting') and coverage.get('requires_human')
                and coverage.get('application') == '待確認' and coverage['semantic_verified'] is None
                and coverage['translation_complete'] and not coverage.get('needs_check')
                and coverage.get('terminology_resolved') is not False and not hold
                and final == 'none' and not working and not draft_items)
    unavailable = ('outside_scope' if not active else 'pipeline_active' if busy else
                   'working_copy' if working else 'unresolved_request' if key in pending else None)
    protection = ('finalized' if final=='finalized' else 'stale_finalization' if final=='stale'
                  else 'manual_'+hold['action'] if hold else None)
    complete = len(active) == len(parts)
    missing = [p['id'] for p in active if not p['saved']]
    reason = unavailable or protection
    # Store.edit locks the new human revision against machines. Its author can
    # still correct it again or explicitly confirm the whole unit.
    edit_lock = 'locked_nonhuman' if u['locked'] and not manual else None
    # 'working_copy' masks other reasons for the ordinary editor. Resolving
    # a draft is a whole-unit action and must still honour each of those gates.
    draft_blocked = ('pipeline_active' if busy or job_active else
                     'unresolved_request' if key in pending else
                     'partial_draft' if any(p['partial_request'] for p in parts) else
                     protection or edit_lock)
    waiting = ledger['reason'] if ledger and ledger['next_action']=='await_human' else None
    edit_reason = reason
    if unavailable == 'unresolved_request' and key not in blocking_edits:
        edit_reason = protection
    actions = dict(
        edit=_action(edit_reason or edit_lock or (None if selected else 'no_selection')),
        confirm=_action(unavailable or ('partial_scope' if not complete else 'no_selection' if not selected
                                        else 'finalized' if final=='finalized' else None)),
        preview_missing=_action(reason or waiting or ('locked' if u['locked'] else
                                'language_required' if not language else 'no_missing' if not missing else
                                'plan_unavailable' if not ledger or ledger['next_action']!='translate' else None)))
    card = dict(id=key, version=u['version'], source_sha256=u['source_sha256'],
                selected=u['selected'], selected_hash=fingerprint(u['selected_text']) if selected else None,
                candidate=candidate[0] if candidate else None, locked=bool(u['locked']), manual=manual,
                draft_version=draft['version'], draft=working, finalization=final,
                verification_basis=view['_unit_basis'][key], checks=checks, checked=checked,
                plan=ledger, actions=actions)
    if awaiting:
        card['pending_approval'] = True
    # Leave v1 snapshots unchanged when there is nothing to recover.
    if draft_items:
        card.update(draft_items=draft_items,draft_blocked=draft_blocked)
    return card


def snapshot(store, bid, body, *, positions=None):
    if not isinstance(body,dict) or type(body.get('chapter')) is not int or set(body)-{'chapter','selection','run_id','include_text'}:
        raise ValueError('請指定一章與有效範圍')
    with progress_cache.snapshot(store):
        chapter = body['chapter']
        # Only the in-process reader can supply positions pinned to this very
        # transaction. Avoid decoding the chapter and its source ledger twice.
        section, units, blocks = positions if positions is not None else hierarchy.blocks(store,bid,chapter)
        language, config, wanted, stage = _scope(store,bid,body,units,blocks)
        view = review_state.projection(store,bid)
        partial = {k:paragraph_drafts.current(store,u) for k,u in units.items()}
        paragraphs = []
        by_unit = defaultdict(list)
        for order,(pid,b) in enumerate(blocks,1):
            piece = partial[b.unit].get(b.block)
            row = dict(id=pid,unit=b.unit,block=b.block,order=order,in_scope=pid in wanted,
                       saved=bool(piece or b.target), partial_request=piece[1] if piece else None,
                       selected=b.revision, alignment='partial' if piece else b.alignment)
            if body.get('include_text') is True:
                row.update(source=b.text, target=b.target, partial_text=piece[0] if piece else None)
            by_unit[b.unit].append(row)
            paragraphs.append(row)

        # The ledger is an estimate of a new preview (or continuation). It does
        # not promote a pending candidate or mutate the current working copy.
        policy = workflow_policy.normalize(config.get('workflow'))
        run = dict(id=body.get('run_id') or 'preview', book=bid, config=dumps(config))
        plan = {}
        candidates = {}
        draft_actions = {}
        blocked = None
        if not language:
            blocked = 'language_required'
        elif stage in (None, 'translate', 'understand'):
            try:
                with chapter_routes.preview_scope(bid,config.get('chapter_languages',{})):
                    estimate = reuse_plan.build(store,run,chapter)
                plan = {r['unit']:r for r in estimate['obligations']['rows']}
                candidates = {k:w for k,w in estimate['waiting'].items() if w['reason']=='unselected_candidate'}
                draft_actions = {(key,block):action for action,group in estimate['draft_actions'].items()
                                 for key,ids in group.items() for block in ids}
            except Conflict:
                # Changed dependencies may forbid a new plan, never hide saved work.
                blocked = 'basis_conflict'
        receipts, pending, blocking_edits = _receipts(store,bid,chapter,units)
        history = _history(store,bid,chapter,units,body.get('run_id'))
        for key,u in units.items():
            if key in pending:
                candidates.pop(key,None)
            elif not u['selected'] and (key not in plan or plan[key]['next_action']!='await_human'):
                candidate = work_obligations.pending_candidate(store,u)
                if candidate:
                    candidates[key] = candidate
        for p in paragraphs:
            key = p['unit']
            candidate = candidates.get(key)
            if candidate and candidate['basis']=='receipt':
                p.update(saved=True,alignment='candidate')
            action = draft_actions.get((key,p['block'])) if p['in_scope'] else None
            if key in pending:
                action = 'unresolved_request' if p['in_scope'] else None
            p['draft_action'] = action
        busy = bool(book_pipeline.active(store,bid))
        items = drafts.chapter_items(store,bid,chapter)
        job_active = bool(items and store.db.execute("""SELECT 1 FROM jobs
            WHERE book=? AND state IN ('running','queued','pausing','paused') LIMIT 1""",(bid,)).fetchone())
        cards = [_unit(store,u,view,by_unit[k],plan.get(k),history.get(k,{}),busy,pending,language,policy,
                       blocking_edits,items.get(k,[]),job_active)
                 for k,u in units.items()]
        for card in cards:
            card['candidate_basis'] = candidates.get(card['id'],{}).get('basis')
        editable = {u['id'] for u in cards if u['actions']['edit']['enabled']}
        missing = [p['id'] for p in paragraphs if not p['saved']]
        affected = [i['payload'] for i in hierarchy.open_issues(view)
                    if i['chapter']==chapter and i['kind']=='basis' and i.get('payload')]
        selected = [p for p in paragraphs if p['in_scope']]
        saved = sum(p['saved'] for p in selected)
        if any(p['unit'] in pending for p in selected):
            blocked = 'unresolved_request'
        scope = dict(paragraph_ids=[p['id'] for p in selected],
                     editable_paragraph_ids=[p['id'] for p in selected if p['unit'] in editable],
                     translate_paragraph_ids=[p['id'] for p in selected if p['draft_action'] in ('new','redo')
                                              and stage in (None,'translate')],
                     paragraphs=len(selected), saved_paragraphs=saved,
                     complete=bool(selected and saved==len(selected)
                                   and not any(p['alignment']=='candidate' for p in selected)))
        counts = dict(paragraphs=len(paragraphs), saved_paragraphs=len(paragraphs)-len(missing),
                      units=len(cards), selected_units=sum(u['selected_hash'] is not None for u in cards),
                      finalized_units=sum(u['finalization']=='finalized' for u in cards),
                      checked_units=sum(u['checked'] for u in cards))
        return dict(book=bid, chapter=chapter, chapter_id=hierarchy.chapter_id(bid,section),
                    run_id=body.get('run_id'), run_stage=stage, source_language=language, scope=scope, counts=counts,
                    paragraphs=paragraphs, missing=missing, units=cards, receipts=receipts,
                    invalidations=[item for issue in affected for item in issue.get('invalidations',[])],
                    plan_blocked=blocked)
