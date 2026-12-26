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
    """Keep the stable glossary binding separate from its translated spelling."""
    return {term['source']: dict(forms=sorted(set(sources(term))),
                                 mapped=sorted(form for form,_ in mappings(term)),
                                 identity=term.get('id'),version=fingerprint(sorted(mappings(term))))
            for term in terms if term.get('kind') == '人物'
            and any(s and s in text for s in sources(term))}


def _registrations(terms):
    """Only approved forms create a dependency. Aliases alone are hints."""
    registrations = {}
    for term in terms:
        if term['kind'] == '人物':
            for form, target in mappings(term):
                registrations.setdefault(form, {})[term['id']] = target
    return registrations


def _uses(store, unit, registrations):
    """Longest registered form wins. Explicit occurrence choices have priority."""
    import re
    import person_search
    import understanding
    text = understanding.plain(unit)
    forms = [s for s in registrations if s and s in text]
    if not forms:
        return {}
    manual = {(x['start_cp'],x['end_cp']) for x in person_search.current_choices(store,unit)}
    names = {}
    for m in re.finditer('|'.join(map(re.escape,sorted(forms,key=lambda x:(-len(x),x)))), text):
        matches = registrations[m.group()]
        if m.span() not in manual and len(matches)==1:
            key, target = next(iter(matches.items()))
            names.setdefault(key, {})[m.group()] = target
    return names


def _disputed(store, unit, status, terms, registrations):
    if 'dependencies' not in status.get('changed', ()):
        return set()
    old = json.loads(status['decision']['item'])['_finalization'].get('identities', {})
    current = {t['id']: t for t in terms if t['kind']=='人物'}
    used = _uses(store,unit,registrations)
    if not used:
        return set()
    selected = store.db.execute('SELECT text FROM revisions WHERE id=? AND unit=?',
                                (unit['selected'], unit['id'])).fetchone()
    disputes = set()
    for identity, forms in used.items():
        term = current[identity]
        prior = old.get(term['source'])
        if prior and prior.get('identity',identity)==identity:
            # Renaming a known person does not invalidate that person's identity.
            already = prior.get('mapped',prior.get('forms',()))
            if all(form in already for form in forms):
                continue
        # New/reassigned binding in conflict with an explicit human choice.
        if not selected or any(target not in selected[0] for target in forms.values()):
            disputes.add(identity)
    return disputes


def _earlier_disputes(store, book, chapter, terms, registrations, candidates, decisions):
    """Look backwards within this work's permitted narrative scope only."""
    if not chapter or not candidates:
        return {}
    import context_access
    access=context_access.scope(store,book,[chapter])
    clause,params=context_access.sql(access,'u.chapter')
    # Limit the search to previous human decisions on relevant registered
    # forms. Do not expose the source passages to another chapter's prompt.
    forms=[k for k,v in registrations.items() if candidates.intersection(v)]
    rows=store.db.execute("""SELECT DISTINCT u.id FROM units u
        JOIN human_decisions h ON h.book=u.book AND h.issue='unit:'||u.id
        WHERE u.book=? AND """+clause+""" AND h.action='confirm'
        AND u.id NOT IN (SELECT member FROM unit_groups)
        AND EXISTS (SELECT 1 FROM json_each(?) f
                    WHERE instr(json_extract(u.data,'$.source_text'), f.value)>0)
        ORDER BY u.chapter,u.ordinal""",(book,*params,json.dumps(forms,ensure_ascii=False)))
    result={}
    for key, in rows:
        unit=store.unit(key)
        status=finalization.status(store,unit,decisions=decisions)
        if status['state']=='stale':
            disputed=_disputed(store,unit,status,terms,registrations)&candidates
            if disputed:
                result[key]=disputed
    return result


def partition(store, book, chapter, ids, *, inputs=None):
    """Separate manual protection from runnable work, even in forced modes."""
    selected = set(ids)
    if inputs is None:
        from planning_inputs import BookInputs
        inputs = BookInputs(store,book).chapter(chapter)
    drafts = inputs.drafts
    waiting, settled, disputed = {}, {}, {}
    # Out-of-selection decisions are local blockers only.
    marked = {k for k in inputs.units if 'unit:'+k in inputs.book.decisions.latest}
    terms = inputs.book.terms
    registrations = _registrations(terms)
    for key in sorted(marked):
        u = inputs.units[key]
        status = inputs.status(key)
        if status['state'] == 'stale':
            if key in selected:
                waiting[key] = dict(reason='stale_finalization', changed=status['changed'])
            forms = _disputed(store, u, status, terms, registrations)
            if forms:
                disputed[key] = forms
        elif (status['state'] == 'finalized' and key in selected
              and u['selected'] and key not in drafts):
            settled[key] = finalization.verified_basis(u, status['decision'])
    relevant = {k:set(_uses(store,inputs.units[k],registrations)) for k in ids
                if registrations and k not in settled and k not in waiting and k not in drafts}
    if chapter and any(relevant.values()):
        disputed.update(_earlier_disputes(store,book,chapter,terms,registrations,
                                          set().union(*relevant.values()),inputs.book.decisions))
    for key in ids:
        if key in settled or key in waiting:
            continue
        if key in drafts:
            waiting[key] = dict(reason='working_copy')
            continue
        unit = inputs.units[key]
        dec = inputs.book.decisions.latest.get('attention:'+key)
        if dec and dec['action'] in ('hold','reject'):
            waiting[key]=dict(reason='manual_'+dec['action'],decision=dec['id'])
            continue
        if unit['locked'] and not unit['selected']:
            waiting[key] = dict(reason='locked_missing')
            continue
        needs = [origin for origin, people in disputed.items() if people.intersection(relevant.get(key,()))]
        if needs:
            waiting[key] = dict(reason='identity_dependency', depends_on=needs)
    return waiting, settled


def pending_candidate(store, unit):
    """A readable unselected draft can stop a retry, never grant adoption."""
    import epub, paragraph_drafts, reference_delivery, segmentation
    if unit['selected']:
        return None
    row = store.db.execute("""SELECT v.id,v.text,v.request,r.snapshot,r.receipt,j.book
        FROM revisions v LEFT JOIN requests r ON r.id=v.request AND r.unit=v.unit
        LEFT JOIN jobs j ON j.id=r.job WHERE v.unit=? ORDER BY v.created DESC,v.rowid DESC
        LIMIT 1""", (unit['id'],)).fetchone()
    if not row or store.db.execute("""SELECT 1 FROM review_findings
            WHERE unit=? AND candidate=? AND state='rejected'""", (unit['id'],row['id'])).fetchone():
        return None
    try:
        epub.validate_text(unit,row['text'])
        if (not all(segmentation.plain(t).strip() for t in segmentation.split_parts(unit,row['text']))
                or epub.digest(unit['source_text'].encode()) != unit['source_sha256']):
            return None
        waiting = dict(reason='unselected_candidate',candidate=row['id'],basis='missing_receipt')
        if not row['request']:
            return waiting
        if row['book'] != unit['book'] or not row['receipt']:
            return None
        snap, receipt = json.loads(row['snapshot']), json.loads(row['receipt'])
        if (not isinstance(snap,dict) or not isinstance(receipt,dict)
                or snap.get('task') != 'translate' or snap.get('unit_id') != unit['id']
                or snap.get('source_revision') != unit['book'] or receipt.get('saved') is not True
                or receipt.get('candidate_id') != row['id']):
            return None
        if snap.get('_paragraph_scope'):
            paragraph_drafts.verified(unit,snap)
        elif (snap.get('source_sha256') != unit['source_sha256']
              or snap.get('source_text') != unit['source_text']):
            return None
        reference_delivery.guard_candidate(store,row['request'],unit['id'])
        return dict(waiting,basis='receipt')
    except ValueError:
        return None


def scope(store, run, chapter, *, whole=False, inputs=None):
    config = json.loads(run['config'])
    ids = hierarchy.chapter_units(store, run['book'], chapter, config.get('unit_scope'), whole_only=whole)
    if inputs is None:
        from planning_inputs import BookInputs
        inputs = BookInputs(store,run['book']).chapter(chapter)
    waiting, settled = partition(store, run['book'], chapter, ids, inputs=inputs)
    if config.get('translation', {}).get('draft_policy', 'reuse') != 'retranslate':
        for key in ids:
            if key not in waiting and not inputs.units[key]['selected']:
                candidate = pending_candidate(store,inputs.units[key])
                if candidate:
                    waiting[key] = candidate
    if config.get('translation', {}).get('draft_policy', 'reuse') == 'reuse':
        import chapter_products
        waiting.update(chapter_products.holds(store,dict(run),chapter,inputs,set(ids)-waiting.keys()-settled.keys()))
    return ids, waiting, settled


def allowed(ids, waiting):
    return [k for k in ids if k not in waiting]


def review_config(store, book, chapter, profiles, config, waiting):
    limits = profiles.get('unit_scope', {})
    if waiting or str(chapter) in limits:
        ids = hierarchy.chapter_units(store, book, chapter, limits, whole_only=True)
        config['_only_units'] = allowed(ids, waiting)
    return config


def plan_rows(store, plan, ids, policy, *, inputs=None):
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
        unit = inputs.units[key] if inputs else store.unit(key)
        wait = plan['waiting'].get(key)
        previous = plan['reused'].get(key)
        checks = [] if plan.get('local') or key in partial else required
        waived=bool(previous and previous.get('waiver') and 'recheck' in checks)
        if waived:
            checks=[k for k in checks if k!='recheck']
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
        elif previous and (previous.get('coverage_hold') or previous.get('personal_required')):
            action='await_human'
        elif previous and previous.get('pending_candidate'):
            action = 'apply'
        else:
            action = 'reuse'
        basis = {k: unit[k] for k in ('source_sha256', 'selected', 'version', 'locked')}
        hold=(previous or {}).get('coverage_hold')
        rows.append(dict(unit=key, basis=basis, next_action=action,
                         reason=wait['reason'] if wait else 'possible_omission' if hold else (previous or {}).get('completion_basis', action),
                         required=checks, not_required=(['recheck'] if waived else []), blocks=plan['blocks'].get(key, []),
                         checked=checked, protected=bool(wait or hold or unit['locked'] or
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


def retain_coverage(result, reused, policy):
    """Receipts save model work, but a local veto still needs an explicit disposition."""
    holds={k:v['coverage_hold'] for k,v in reused.items() if v.get('coverage_hold')}
    if not holds:return
    result['coverage_holds']=holds
    pending=result['pending_units']
    known=set(pending)
    pending.extend(k for k in holds if k not in known)
    if policy['review_mode']=='machine':
        warnings=result.setdefault('machine_warnings',[])
        known={w['unit_id'] for w in warnings}
        warnings.extend(dict(unit_id=k,reason=v['detail']) for k,v in holds.items() if k not in known)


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
    retain_coverage(result,reused,policy)
    import manual_review
    if not local and manual_review.every(policy):
        personal=[key for key in ids if key not in partial and reused.get(key,{}).get('completion_basis')!='human_verified']
        result['personal_review']=personal
        result['personal_only']=[k for k in personal if k not in waiting and
            ((k in reused and not reused[k].get('warning') and not reused[k].get('coverage_hold')) or
             (outcomes.get(k,{}).get('reason')=='await_human' and not outcomes[k].get('changed')))]
        pending=result.setdefault('pending_units',[])
        known=set(pending)|set(waiting)
        pending.extend(k for k in personal if k not in known)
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
    import check_coverage
    check_coverage.attach(result,row,policy)
    return bool(waiting)


def waiting_text(reason):
    return {'unselected_candidate':'已有候選尚未選入，請先核對原文與回執，再決定選稿或重翻。',
            'manual_hold':'已標示保留待判，請人工定案或解除保留。',
            'manual_reject':'已人工駁回建議，請人工定案或解除保留。',
            'claim_dependency': '這段的譯法依賴待確認身分或關係，確認後可沿用已保存的檢查。',
            'working_copy': '這段有未儲存的修改，請先儲存或捨棄草稿。',
            'locked_missing': '這段已鎖定且尚無選稿，請先確認內容。',
            'identity_dependency': '這段使用的稱呼涉及待確認的人工定案。先確認相關段落，再沿用已完成的工作。',
            'stale_finalization': '這段的定案依據已變更，請確認現稿或重新開啟人工審查。'}[reason]
