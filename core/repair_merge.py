"""在同一份現稿座標上合併。舊回執僅能支持提出補正，不能核准新稿。"""
import check_targets
import local_repair
import repair_scope
from reuse_evidence import fingerprint
from store import Conflict


def _issue(reason, part=None):
    return dict(part=part, reason=reason)


def _receipts(unit, target, prior_checks):
    key = 'unit:' + unit['id']
    receipts = {}
    for stage in ('audit', 'recheck'):
        votes = prior_checks.get(stage, [])
        if len(votes) != 1:
            continue
        vote, = votes
        if (vote.get('verdict') == 'approved' and vote.get('target_version')
                and not vote.get('needed_source_ids')
                and check_targets.matches(vote, stage, key, target, unit['source_sha256'])):
            receipts[stage] = vote['target_version']
    return receipts


def _archive(unit, base, candidate):
    uid = unit['id']
    finding = candidate['finding']
    patches = finding['patches']
    positions = candidate.get('patch_positions')
    if (candidate['unit_id'] != uid or finding.get('unit_id', uid) != uid
            or not patches or positions is not None and len(positions) != len(patches)):
        raise Conflict('舊候選的修改位置或區塊不符')
    spans = []
    for i, patch in enumerate(patches):
        before = patch['before']
        if patch['unit_id'] != uid or len(before) > 4000 or not patch['reason'].strip():
            raise Conflict('舊候選缺少可核實的局部修正依據，或範圍超過上限')
        location = {k: patch[k] for k in ('start_cp', 'end_cp', 'occurrence') if k in patch}
        if positions is not None:
            start = positions[i]
            if type(start) is not int:
                raise Conflict('舊候選的修改位置無效')
            if ('start_cp' in location or 'end_cp' in location) and (
                    local_repair.locate(base, before, location) != (start, start + len(before))):
                raise Conflict('舊候選的修改位置不一致')
            location.update(start_cp=start, end_cp=start + len(before))
        spans.append(dict(location, before=before, instruction=patch['reason'],
                          evidence=dict(unit_id=uid, quote=patch['evidence'])))
    bound = local_repair.bind(base, spans)
    context = dict(unit_id=uid, current_translation=base)
    authorized = repair_scope.authorize(unit, context, {}, bound)
    edits = [dict(span=s, after=p['after']) for s, p in zip(authorized, patches, strict=True)]
    rebuilt, _ = local_repair.apply(base, authorized, [_replacement(e) for e in edits])
    if rebuilt != candidate['text']:
        raise Conflict('無法從現稿及舊修正位置重建完整候選')
    return [e for e in edits if e['span']['before'] != e['after']]


def _replacement(edit):
    span = edit['span']
    return dict(span_id=span['span_id'], before=span['before'], after=edit['after'])


def plan(unit, base, candidate, prior_checks):
    if candidate is None or candidate.get('text') == base:
        return None
    target = candidate.get('text')
    result = dict(base_hash=fingerprint(base), target_hash=fingerprint(target),
                  receipts={}, edits=[], conflicts=[])
    try:
        result['edits'] = _archive(unit, base, candidate)
        result['receipts'] = _receipts(unit, target, prior_checks)
    except Conflict as exc:
        result['conflicts'].append(_issue(str(exc)))
    except (KeyError, ValueError, TypeError, AttributeError, IndexError):
        result['conflicts'].append(_issue('舊候選缺少可核實的修改紀錄或回執'))
    return result


def keep_conflicts(context):
    saved = context.get('merge_plan')
    if saved is None:
        return []
    return saved['conflicts'] or [
        _issue('採用現稿會遺漏舊候選的補正，請逐處核對', e['span']['part'])
        for e in saved['edits']]


def _groups(archived, local):
    # 兩組各自不重疊。依現稿位置掃描，僅相接的片段分組處理。
    # 零長度補句位於邊界時先插入，位於修改內部時則一起比對。
    rows = [(e['span']['start_cp'], e['span']['end_cp'], side, e)
            for side, edits in enumerate((archived, local)) for e in edits]
    start = end = None
    for left, right, side, edit in sorted(rows, key=lambda row: row[:2]):
        if end is None or left >= end:
            if end is not None:
                yield start, end, old, new
            start, end, old, new = left, right, [], []
        end = max(end, right)
        (old if side == 0 else new).append(edit)
    if end is not None:
        yield start, end, old, new


def _render(base, start, end, group):
    text = base[start:end]
    for edit in reversed(group):
        s = edit['span']
        text = text[:s['start_cp']-start] + edit['after'] + text[s['end_cp']-start:]
    return text


def _compare(base, archived, local, receipts):
    """以重疊範圍的聯集逐字比對，允許兩邊用不同長度的引句做相同替換。"""
    extra, conflicts = [], []
    for start, end, group, related in _groups(archived, local):
        if not group:
            continue
        part = group[0]['span']['part']
        if related:
            if _render(base, start, end, group) != _render(base, start, end, related):
                conflicts.append(_issue('舊候選與局修位置重疊，替換結果不同', part))
        elif receipts:
            extra.extend(group)
        else:
            conflicts.append(_issue('舊候選的補正缺少該版本通過核對的回執', part))
    return extra, conflicts


def lost_on_retry(context, spans, replacements):
    """A second-round replacement cannot silently undo a protected patch."""
    base = context['current_translation']
    _, edits = local_repair.apply(base, spans, replacements)
    changes = {(a,b): t for a,b,t in edits}
    local = [dict(span=s, after=changes[s['start_cp'],s['end_cp']]) for s in spans]
    plan = context['merge_plan']
    missing, conflicts = _compare(base, plan['edits'], local, plan['receipts'])
    return conflicts + [_issue('續修缺少舊候選的補正',x['span']['part']) for x in missing]


def combine(unit, context, judged, replacements):
    base = context['current_translation']
    saved = context.get('merge_plan')
    if saved is not None:
        if saved['conflicts']:
            return [], [], saved['conflicts']
        try:
            old = [e['span'] for e in saved['edits']]
            target, _ = local_repair.apply(base, old, [_replacement(e) for e in saved['edits']])
            if (saved['base_hash'] != fingerprint(base) or saved['target_hash'] != fingerprint(target)
                    or context.get('candidate', target) != target
                    or repair_scope.authorize(unit, context, {}, old) != old):
                return [], [], [_issue('舊候選或現稿版本已變更')]
            if ('prior_checks' in context
                    and _receipts(unit, target, context['prior_checks']) != saved['receipts']):
                return [], [], [_issue('舊候選的核對回執已變更')]
        except (Conflict, ValueError, KeyError, TypeError, AttributeError):
            return [], [], [_issue('無法重建舊候選或確認其原文依據')]
    bound = local_repair.bind(base, judged['spans'])
    spans = repair_scope.authorize(unit, context, judged, bound)
    if saved is None:
        return spans, replacements, []
    _, changes = local_repair.apply(base, spans, replacements)
    by_position = {(a, b): after for a, b, after in changes}
    local = [dict(span=s, after=by_position[s['start_cp'], s['end_cp']]) for s in spans]
    extra, conflicts = _compare(base, saved['edits'], local, saved['receipts'])
    if conflicts:
        return [], [], conflicts
    combined = sorted(local + extra, key=lambda e: (e['span']['start_cp'], e['span']['end_cp']))
    if len(combined) > 6:
        return [], [], [_issue('合併後超過六處局修上限，請逐處核對')]
    authorized = [e['span'] for e in combined]
    updates = [_replacement(e) for e in combined]
    try:
        local_repair.apply(base, authorized, updates)
    except (Conflict, ValueError) as exc:
        return [], [], [_issue(str(exc))]
    return authorized, updates, []
