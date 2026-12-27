"""Read-only evidence for the saved manuscript. Never releases a candidate or a fact."""
import json

import check_targets
import epub


def unresolved(outcome):
    items = outcome.get('open_issues')
    if not isinstance(items, list) or not items or outcome.get('can_apply') is not False:
        return None
    lines = []
    for item in items:
        if not isinstance(item, dict) or not all(isinstance(item.get(k), str) for k in ('id','reason','quote')):
            return None
        part = item.get('part')
        location = f'區塊內第 {part} 段' if type(part) is int and part > 0 else '段落待定位'
        if isinstance(item.get('evidence_quote'), str):
            quote = f"　待核對「{item['quote']}」　跨段原證「{item['evidence_quote']}」"
        elif item.get('blocked_cross'):
            quote = f"　跨段原證「{item['quote']}」　無法唯一定位，請確認要修改的段落。"
        else:
            quote = '　原證「' + item['quote'] + '」' if item['quote'] else ''
        lines.append(f"{location}　{item['reason']}{quote}")
    status = partial_status(outcome) or '保留現稿'
    title = f'未解 {len(items)} 項，{status}'
    return dict(title=title, reason='\n'.join(lines), open_issues=items)


def unresolved_states(store, bid, chapter, result, review, units=None):
    """Bind a warning to its archived target and, for live views, the exact selected draft."""
    import chapter_review
    states = {}
    outcomes = result.get('unit_outcomes', {})
    candidates = {c['unit_id']:c['text'] for c in review['data'].get('candidates', [])} if review else {}
    drafts = chapter_review.units(review['snap']) if review else {}
    for key in result.get('pending_units', []):
        outcome = outcomes.get(key)
        if units is not None and not outcome:
            prior = result.get('reuse_provenance', {}).get(key, {})
            if prior.get('warning') and prior.get('machine_evidence') and all(
                    prior.get('basis', {}).get(k) == units.get(key, {}).get(k)
                    for k in ('id','selected','version','source_sha256')):
                saved = store.db.execute('''SELECT data FROM machine_unit_evidence
                    WHERE id=? AND book=? AND chapter=? AND unit=? AND run=?''',
                    (prior['machine_evidence'], bid, chapter, key, prior.get('from_run'))).fetchone()
                data = json.loads(saved[0]) if saved else {}
                if data.get('warning') == prior['warning'] and (note := unresolved(data.get('outcome', {}))):
                    states[key] = note
            continue
        if not outcome or not (note := unresolved(outcome)) or key not in drafts:
            continue
        draft = drafts[key]
        original = draft.get('editable_translation')
        target = candidates.get(key, original)
        source = review['snap'].get('_sources', {}).get(key, {}).get('source_sha256')
        if (not source or not original or not target or outcome.get('changed') != (target != original)
                or epub.digest(target.encode()) != outcome.get('coverage_target')):
            continue
        if units is not None:
            current = units.get(key, {})
            if (current.get('selected'),current.get('version'),current.get('source_sha256')) != (
                    draft.get('revision'),draft.get('version'),source):
                continue
        states[key] = note
    return states


def partial_status(outcome):
    partial = outcome.get('partial_repair')
    if not isinstance(partial,dict) or outcome.get('can_apply') is not False:
        return None
    kept, total = partial.get('kept'), partial.get('total')
    if type(kept) is int and type(total) is int and 0 < kept < total:
        return f'已保留 {kept}/{total} 處局修結果，整稿未採用'


def candidate_status(key, outcome, draft, proposal, source_hash, votes, repairs):
    """Describe unadopted versions without granting any coverage to the draft."""
    if (not outcome.get('changed') or outcome.get('can_apply') is not False
            or not draft or not proposal or draft == proposal or not source_hash
            or epub.digest(proposal.encode()) != outcome.get('coverage_target')):
        return None
    partial = partial_status(outcome)
    if partial:
        return partial
    for repair in repairs:
        if (repair['settled'] and not repair['applied'] and repair['before'] == draft
                and repair['source_sha256'] == source_hash
                and any(v['verdict']=='rejected' for v in repair['checks'].values())):
            return '局修遭退回，現稿待核對'
    verdicts = []
    for stage in ('audit','recheck'):
        matched = [v for v in votes[stage] if v['id']=='unit:'+key]
        if len(matched) != 1:
            continue
        vote = matched[0]
        if vote.get('target_version') and check_targets.matches(
                vote,stage,'unit:'+key,proposal,source_hash):
            verdicts.append(vote['verdict'])
    reason = outcome.get('checks_reason') if outcome.get('reason')=='await_claim' else outcome.get('reason')
    if 'rejected' in verdicts:
        return '候選遭退回，修正位置待確認' if reason=='position_required' else '候選遭退回，現稿待核對'
    if reason == 'position_required':
        return '候選未採用，修正位置待確認'
    if reason == 'name_conflict':
        return ('候選兩輪通過，稱呼待核對' if verdicts==['approved','approved']
                else '候選未採用，稱呼待核對')
    return None


def candidate_states(store, row, result, review, *, rounds=None):
    """Use the archived review and the checked local rounds from this run only."""
    if not review:
        return {}
    import chapter_review
    import machine_resolution
    candidates = {c['unit_id']: c['text'] for c in review['data'].get('candidates', [])}
    if not candidates:
        return {}
    drafts = chapter_review.units(review['snap'])
    pending = {k:v for k,v in result.get('unit_outcomes',{}).items()
               if k in drafts and k in candidates and v.get('changed') and v.get('can_apply') is False}
    if not pending:
        return {}
    if rounds is None:
        rounds = machine_resolution.checked_rounds(store,row['run'],row['chapter'])
    votes = {}
    for stage in ('audit','recheck'):
        data = row.get(stage)
        if isinstance(data,str):
            data = json.loads(data)
        votes[stage] = (data or {}).get('decisions',[])
    states = {}
    for key,outcome in pending.items():
        source_hash = review['snap'].get('_sources',{}).get(key,{}).get('source_sha256')
        status = candidate_status(key,outcome,drafts[key].get('editable_translation'),candidates[key],
                                  source_hash,votes,rounds.get(key,()))
        if status:
            states[key] = status
    return states


LABELS = {
    'same_person_local': '這處稱呼有本章依據，別名分類仍待確認',
    'candidate_only_event': '具名的是另一份候選，現稿保留代詞',
    'qualified_relation': '現稿保留原文的比喻或稱謂，未認定人物關係',
}


def describe(positions):
    return '。'.join(dict.fromkeys(LABELS.get(p['reason'], '只適用於此處現稿') for p in positions)) + '。'


def checked_unchanged(store, row, result, key, unit, check):
    """Recover an existing pair only for unchanged prose held solely for a claim.

    This deliberately has no fallback to a same-word match, a prior round or
    a judgment on a different proposal. Independently checked by the caller:
    current receipt, scope, no outstanding dependencies and no human override.
    """
    outcome = result.get('unit_outcomes', {}).get(key, {})
    policy = result.get('workflow', {})
    if (row['stage'] != 'done' or policy.get('review_mode') != 'machine'
            or policy.get('adoption') != 'automatic' or not policy.get('audit') or not policy.get('recheck')
            or outcome.get('open_issues')
            or outcome.get('reason') != 'await_claim' or outcome.get('checks_reason') != 'machine_verified'
            or outcome.get('changed') is not False or outcome.get('coverage_target') != check['target_digest']
            or not check['selected'] or not check['translation_complete'] or check.get('decision')
            or check.get('terminology_resolved') is False or key in result.get('coverage_holds', {})
            or key in result.get('personal_review', ()) or key in result.get('reuse_provenance', {})):
        return False
    selected = store.db.execute('SELECT text FROM revisions WHERE unit=? AND id=?',
                                (key, check['selected'])).fetchone()
    if not selected:
        return False
    for stage in ('audit', 'recheck'):
        votes = [v for v in json.loads(row[stage] or '{}').get('decisions', ()) if v['id']=='unit:'+key]
        if len(votes) != 1:
            return False
        vote = votes[0]
        if (vote.get('verdict') != 'approved' or not vote.get('target_version') or vote.get('omissions')
                or vote.get('needed_source_ids') or not check_targets.matches(
                    vote, stage, 'unit:'+key, selected[0], unit['source_sha256'])):
            return False
    return True


def active_links(payload):
    """Historical dependencies stay attached for review and candidate protection."""
    if not payload:
        return ()
    if payload.get('local_dependencies') and 'selected_dependencies' in payload:
        return payload['selected_dependencies']
    return payload.get('dependencies', ())


def other_draft(review, key, outcome, check, objections):
    """Navigation only. A rejection on another target is not a verdict on this one."""
    if not review or not check or not check['selected'] or not outcome.get('changed'):
        return None
    reason = outcome.get('checks_reason') if outcome.get('reason') == 'await_claim' else outcome.get('reason')
    if reason not in ('unresolved_findings', 'name_conflict'):
        return None
    source = review['snap'].get('_sources', {}).get(key)
    if not source or not source.get('text'):
        return None
    candidate = next((c['text'] for c in review['data'].get('candidates', ()) if c['unit_id']==key), None)
    if not candidate:
        return None
    digest = epub.digest(candidate.encode())
    if digest == check['target_digest'] or digest != outcome.get('coverage_target'):
        return None
    if reason == 'name_conflict':
        return dict(kind='candidate_name')
    for vote in reversed(objections):
        if vote.get('verdict') != 'rejected' or not vote.get('target_version'):
            continue
        if not any(check_targets.matches(vote, stage, 'unit:'+key, candidate, source['source_sha256'])
                   for stage in ('recheck','audit')):
            continue
        proof = vote.get('evidence') or {}
        quote = proof.get('quote')
        text = source['text']
        if proof.get('unit_id') != key or not quote or text.count(quote) != 1:
            continue
        start = text.index(quote)
        if proof.get('start_cp',start) == start and proof.get('end_cp',start+len(quote)) == start+len(quote):
            return dict(kind='candidate_objection',start_cp=start,end_cp=start+len(quote))
    return None
