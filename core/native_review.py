"""Chapter review for the native client. Never infer approval from workflow progress."""
from collections import defaultdict
import json
import time

import audit_history
import book_pipeline
import chapter_review
import chapter_routes
import check_targets
import desktop_contract
import desktop_snapshot
import epub
import finalization
import machine_resolution
import manual_review
import progress_cache
import repair_groups
import review_state
from store import Conflict, dumps, uid


def _history(store, bid, chapter):
    """Only project historical, reader-facing fields. Don't expose request snapshots."""
    records = defaultdict(list)
    rows = store.rows("""SELECT p.run,p.chapter,p.review,p.audit,p.recheck,p.result,b.created
        FROM pipeline_chapters p JOIN book_pipelines b ON b.id=p.run
        WHERE b.book=? AND p.chapter=? ORDER BY b.created DESC,b.rowid DESC""", (bid, chapter))
    for row in rows:
        for k in ('audit', 'recheck', 'result'):
            row[k] = json.loads(row[k]) if row[k] else {}
        groups = repair_groups.archived(store, row)
        rounds_by_key = machine_resolution.checked_rounds(store, row['run'], chapter)
        audit_history.enrich(store, row, include_times=True, rounds=rounds_by_key)
        base = dict(run=row['run'], created=row['created'])
        # Resolution covers the run as a whole. Never attach its objections
        # to a particular audit, recheck or intermediate repair vote.
        for key, note in row.get('resolution_notes', {}).items():
            records[key].append(dict(run=row['run'], stage='resolution', created=None,
                                     adoption=note['title'], reason=note['reason'],
                                     open_issues=note['open_issues']))
        for key, rounds in rounds_by_key.items():
            for repair in rounds:
                adoption = ('已套用局部修正' if repair['applied'] else
                            '保留現稿，局部修正未採用' if repair['settled'] else '局部修正待核對')
                for stage, check in repair['checks'].items():
                    records[key].append(dict(run=row['run'], stage=stage, kind='repair',
                        created=repair['times'][stage], verdict=check['verdict'], reason=check.get('reason'),
                        quote=check.get('evidence', {}).get('quote'), target=check['target_version'],
                        before=audit_history.visible(repair['before']), after=audit_history.visible(repair['after']),
                        source=audit_history.visible(repair['source']), adoption=adoption))
                    if repair.get('groups') and stage == ('recheck' if 'recheck' in repair['checks'] else 'audit'):
                        records[key][-1]['groups'] = [dict(part=g['part'],state=g['state'],
                            reason=g['reason'],before=g['before'],after=g['after']) for g in repair['groups']]
        for key, prior in row['result'].get('reuse_provenance', {}).items():
            records[key].append(dict(base, stage='reuse', origin=prior.get('from_run'),
                                     reason='待套用' if prior.get('pending_candidate') else '沿用'))
        for stage in ('audit', 'recheck'):
            for vote in row[stage].get('decisions', []):
                if not vote['id'].startswith('unit:'):
                    continue
                comp = vote['comparison']
                key = vote['id'][5:]
                entry = dict(run=row['run'], created=comp.get('checked_at'),
                    stage=stage, verdict=vote['verdict'],
                    reason=vote.get('reason'), quote=(vote.get('evidence') or {}).get('quote'),
                    target=vote.get('target_version'), carried=comp.get('carried', False),
                    kind=comp.get('target_kind'), adoption=comp.get('adoption'),
                    source=comp.get('source'), before=comp.get('before'), after=comp.get('after'))
                if stage == 'audit' and key in groups and comp.get('available'):
                    detail = groups[key]
                    if detail.get('groups'):
                        entry['groups'] = [dict(part=g['part'], state=g['state'], reason=g['reason'],
                            before=audit_history.visible(g['before']), after=audit_history.visible(g['after']))
                            for g in detail['groups']]
                    else:
                        entry['group_reason'] = detail['group_reason']
                records[key].append(entry)
    for row in store.rows("""SELECT h.action,h.created,h.note,json_extract(h.item,'$.unit_id') AS unit,
            json_extract(h.item,'$.selected') AS selected
        FROM human_decisions h JOIN units u ON u.id=json_extract(h.item,'$.unit_id') AND u.book=h.book
        WHERE h.book=? AND u.chapter=? ORDER BY h.created DESC,h.rowid DESC""", (bid, chapter)):
        records[row['unit']].append(dict(stage='human', created=row['created'], verdict=row['action'],
                                          reason=row['note'], target=row['selected']))
    for row in store.rows("""SELECT created,data FROM events WHERE type='review.candidate_selected'
            AND json_extract(data,'$.book')=? AND json_extract(data,'$.chapter')=?
            ORDER BY id DESC""", (bid, chapter)):
        data = json.loads(row['data'])
        records[data['unit']].append(dict(stage='human', created=row['created'], verdict='adopt',
                                          reason=data.get('note'), target=data['candidate']))
    for entries in records.values():
        entries.sort(key=lambda x: (x['created'] is not None, x['created']), reverse=True)
    return records


def _usage(store, bid, chapter):
    # Attempts and token reports have different cardinalities. Count separately.
    requests = """SELECT r.id FROM requests r JOIN jobs j ON j.id=r.job JOIN units u ON u.id=r.unit
        WHERE j.book=? AND u.book=j.book AND u.chapter=?"""
    args = (bid, chapter)
    attempts = store.db.execute('SELECT COUNT(*) FROM request_dispatches WHERE request IN (' +
                                requests + ')', args).fetchone()[0]
    values = [json.loads(r[0]) for r in store.db.execute(
        'SELECT data FROM model_usage WHERE request IN (' + requests + ')', args)]
    reported = [v for v in values if v.get('known')]
    return dict(attempts=attempts, reports=len(values), known=len(reported),
                input=sum(v['input_tokens'] for v in reported),
                output=sum(v['output_tokens'] for v in reported))


def _candidate(store, bid, card, issues):
    """Never offer an arbitrary recent revision as a pending proposal."""
    key = card['id']
    if not card['selected'] and card['candidate_basis'] == 'receipt':
        return card['candidate']
    for issue in issues:
        cid = issue.get('candidate')
        if (not cid or issue['kind'] != 'translation' or issue['source_stale']
                or cid == card['selected'] or issue['origin'][0] not in ('pipeline', 'finding')):
            continue
        row = store.db.execute("""SELECT f.id,f.review,r.snapshot FROM review_findings f
            JOIN chapter_reviews r ON r.id=f.review
            WHERE r.book=? AND f.unit=? AND f.candidate=? AND f.state='generated'""",
            (bid, key, cid)).fetchone()
        if not row:
            continue
        origin, source = issue['origin'][:2]
        if origin == 'finding' and row['id'] != source:
            continue
        if origin == 'pipeline' and not store.db.execute("""SELECT 1 FROM pipeline_chapters
                WHERE run=? AND chapter=? AND review=?""", (source, issue['chapter'], row['review'])).fetchone():
            continue
        snap = json.loads(row['snapshot'])
        draft = chapter_review.units(snap).get(key)
        if (draft and draft['revision'] == card['selected'] and draft['version'] == card['version']
                and snap['_sources'][key]['source_sha256'] == card['source_sha256']):
            return cid


def _row(store, page, card, parts, issues, coverage, number, summary):
    key, bid = card['id'], page['book']
    candidate = _candidate(store, bid, card, issues)
    proposed = store.db.execute('SELECT text FROM revisions WHERE unit=? AND id=?',
                                (key, candidate)).fetchone() if candidate else None
    if not proposed:
        candidate = None
    checks = card['checks']
    failed = any(vote and vote['verdict'] == 'rejected' and (
        vote['matches_selected'] or proposed and check_targets.matches(
            dict(vote, id='unit:'+key), stage, 'unit:'+key, proposed[0], card['source_sha256']))
        for stage, check in checks.items() for vote in [check['evidence']])
    final = card['finalization'] == 'finalized'
    plan = card['plan'] or {}
    pending = not final and (card['finalization'] == 'reopened' or any(i['state'] != 'warning' for i in issues)
                             or plan.get('next_action') == 'await_human'
                             or coverage.get('requires_human', False))
    # Finalized units leave the actionable queue. Preserve rejected votes in
    # their own stage fields and in history, even after a human confirmation.
    result = dict(failed=bool(failed) and not final, pending=bool(pending))
    if summary:
        return result
    unit = store.unit(key)
    hold = manual_review.decision(store, unit)
    # A hold followed by release restores the same visible state but still
    # invalidates an older window's intent. Pin the latest decision id as well.
    decisions = store.rows("""SELECT id,issue FROM human_decisions WHERE book=? AND issue IN (?,?,?)
        ORDER BY created DESC,rowid DESC LIMIT 1""",
        (bid, 'attention:' + key, 'unit:' + key, 'reopen:' + key))
    finding = store.rows("""SELECT id,state,version FROM review_findings
        WHERE unit=? AND candidate=? ORDER BY id""", (key, candidate)) if candidate else []
    basis = card['verification_basis']
    application = coverage.get('application')
    if final:
        application = None
    elif hold:
        application = '保留現稿'
    elif candidate and application in (None, '等待套用', '待確認'):
        application = '待套用'
    elif application == '等待套用':
        application = '尚未套用，需先核對受驗稿'
    reason = card['actions']['confirm']['reason']
    if card.get('draft_blocked') in ('pipeline_active','unresolved_request'):
        reason = card['draft_blocked']
    actions = []
    # A leftover working copy must not prevent the explicit, reasoned
    # reopening of a decision. Reopening never resolves a draft.
    if (card['finalization'] in ('finalized','stale') and
            card.get('draft_blocked') in (None,'finalized','stale_finalization') and
            reason in (None,'finalized','working_copy')):
        actions.append('reopen')
    if reason == 'working_copy' and hold and card['draft_blocked'] in ('manual_hold','manual_reject'):
        actions.append('release')
    if not reason:
        actions.append('finalize')
        if hold:
            actions.append('release')
        else:
            actions.extend(['hold', 'reject'])
    if (candidate and reason in (None, 'no_selection') and not hold and not card['locked']
            and card['finalization'] not in ('stale', 'finalized')):
        actions.append('apply')
    notes = [dict(title=i['title'], reason=i['reason'], evidence=i.get('evidence') or '',
                  state=i['state']) for i in issues]
    selected = store.db.execute('SELECT text FROM revisions WHERE unit=? AND id=?',
                                (key, card['selected'])).fetchone()
    # The preview covers the entire unit and paragraph order, the actual
    # proposed text, human protection, versioned decisions and current checks.
    revision = desktop_contract.digest([bid, page['chapter'], card, parts, issues, hold,
                                        decisions, finding, candidate,
                                        proposed[0] if proposed else None, actions])
    return dict(result, unit=key, number=number, parts=parts, version=card['version'],
                selected=card['selected'], locked=card['locked'], finalization=card['finalization'],
                held=hold and hold['action'], previous=hold and hold['id'], basis=basis,
                before=audit_history.visible(selected[0]) if selected else None,
                candidate=candidate, proposed=audit_history.visible(proposed[0]) if proposed else None,
                revision=revision, actions=actions, blocked=reason, issues=notes, checked=card['checked'],
                audit=checks['audit']['state'], recheck=checks['recheck']['state'],
                pending_approval=bool(pending and card.get('pending_approval')),
                application=application, receipt=plan.get('receipt'))


def _page(store, bid, chapter, summary=False, focus=None):
    page = desktop_snapshot.snapshot(store, bid, dict(chapter=chapter, include_text=not summary))
    view = review_state.projection(store, bid)
    parts, issues = defaultdict(list), defaultdict(list)
    for part in page['paragraphs']:
        parts[part['unit']].append(part)
    chapter_notes = []
    for i in view['issues']:
        if i['chapter'] != chapter or i['state'] not in ('open', 'warning', 'stale'):
            continue
        if i['kind'] == 'basis':
            targets = (i.get('payload') or {}).get('affected_units', [])
            if not targets:
                chapter_notes.append(i['reason'])
            for key in targets:
                issues[key].append(i)
        elif i['kind'] in ('translation', 'workflow', 'finalization'):
            issues[i.get('unit_id')].append(i)
    rows = []
    for number, card in enumerate(page['units'], 1):
        key = card['id']
        if focus is not None and key != focus:
            continue
        row = _row(store, page, card, parts[key], issues[key], view['_coverage'][key], number, summary)
        if focus is not None:
            return row
        rows.append(row)
    if focus is not None:
        raise Conflict('區塊不在本章，請重新載入')
    counts = dict(missing=len(page['missing']), failed=sum(r['failed'] for r in rows),
                  pending=sum(r['pending'] for r in rows))
    if summary:
        return counts
    records = _history(store, bid, chapter)
    for row in rows:
        row['history'] = records[row['unit']]
        if not row['application'] and row['selected'] and any(
                h['stage'] == 'human' and h['verdict'] == 'adopt' and h['target'] == row['selected']
                for h in row['history']):
            row['application'] = '已套用'
    return dict(counts, book=bid, chapter=chapter, counts=page['counts'], rows=rows, notices=chapter_notes,
                local=page['source_language'] in chapter_routes.LOCAL, usage=_usage(store, bid, chapter))


def handle(store, bid, body):
    """Confirm only the exact preview inside the same SQLite writer transaction."""
    if not isinstance(body, dict) or type(body.get('chapter')) is not int or body['chapter'] < 0:
        raise ValueError('請指定有效章節')
    chapter = body['chapter']
    if 'view' in body or body.get('action') == 'issue':
        import native_issues
        return native_issues.handle(store, bid, body)
    if 'action' not in body:
        desktop_contract.fields(body, ('chapter',), ('summary_only',))
        summary = body.get('summary_only', False)
        if type(summary) is not bool:
            raise ValueError('摘要選項無效')
        with progress_cache.snapshot(store):
            return _page(store, bid, chapter, summary)
    desktop_contract.fields(body, ('chapter', 'unit', 'action', 'revision', 'note', 'paragraphs', 'command_id'))
    command = desktop_contract.key(body['command_id'])
    intent = desktop_contract.digest(['native-review', body])
    key, action, note = body['unit'], body['action'], body['note']
    if not isinstance(key, str) or not key or not isinstance(note, str) or len(note) > 2000:
        raise ValueError('請指定有效區塊，備註最多 2000 字')
    with store.atomic_write():
        saved = desktop_contract._receipt(store, bid, command, intent)
        if saved:
            return dict(saved, replayed=True)
        book_pipeline.block_manual(store, bid)
        row = _page(store, bid, chapter, focus=key)
        if (body['revision'] != row['revision'] or action not in row['actions']
                or body['paragraphs'] != [p['id'] for p in row['parts']]):
            raise Conflict('範圍、稿件或人工決定已改變，未寫入。請重新載入並核對整個區塊。')
        if action == 'finalize':
            review_state.verify_unit(store, key, dict(basis=row['basis'], note=note))
        elif action == 'reopen':
            # Keep the preceding approval and its stamp intact. DecisionIndex
            # requires a distinct, later decision to invalidate only this unit.
            u = store.unit(key)
            current = finalization.status(store, u)
            if current['state'] not in ('finalized','stale') or not note.strip():
                raise Conflict('重新開啟前請確認定案版本並填寫原因。')
            item = dict(unit_id=key, chapter=chapter, selected=u['selected'],
                        title='重新開啟人工審查', previous=current['decision']['id'])
            store.db.execute('INSERT INTO human_decisions VALUES(?,?,?,?,?,?,?,?)',
                (uid(),bid,'reopen:'+key,row['basis'],'reopen',note,dumps(item),time.time()))
            store.event('unit.reopened',dict(book=bid,unit=key,previous=item['previous']))
        elif action == 'apply':
            u = store.unit(key)
            finalization.guard_model_edit(store, u)
            cid = row['candidate']
            text = store.db.execute('SELECT text FROM revisions WHERE id=? AND unit=?',
                                    (cid, key)).fetchone()[0]
            epub.validate_text(u, text)
            store.select(key, cid, row['version'], True)
            store.event('review.candidate_selected', dict(book=bid, chapter=chapter, unit=key,
                        candidate=cid, previous=row['selected'], note=note, whole_unit_finalized=False))
        else:
            manual_review.save(store, key, dict(action=action, basis=row['basis'],
                                                previous=row['previous'], note=note),
                               release_over_draft=action=='release' and row['blocked']=='working_copy')
        return desktop_contract._record(store, bid, command, intent,
            dict(saved=True, state='saved', unit=key, action=action, preview_revision=row['revision'],
                 whole_unit_finalized=action == 'finalize', shared=False))
