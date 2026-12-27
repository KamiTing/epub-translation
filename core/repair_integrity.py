"""Keep prior corrections and objections tied to one immutable resolution attempt."""
import repair_merge
import repair_obligations as issues
import repair_scope
import understanding
from reuse_evidence import fingerprint
from store import Conflict

VERSION = 'repair_integrity.1'


def prepare(unit, context, candidate):
    """Called once on a fresh plan. No re-derivation from a later live draft."""
    context['integrity_version'] = VERSION
    try:
        context['obligations'] = issues.build(unit, context)
    except (Conflict, ValueError, KeyError, TypeError, IndexError, AttributeError):
        context['integrity_error'] = '先前疑點無法對回原段，請核對手邊稿件'
        return
    if context.get('candidate') is not None:
        if not candidate or candidate.get('text') != context['candidate']:
            context['merge_plan'] = dict(conflicts=[dict(reason='找不到受驗版本的候選修改位置')])
        else:
            context['merge_plan'] = repair_merge.plan(
                unit, context['current_translation'], candidate, context['prior_checks'])


def legacy_hold(context):
    if (context.get('integrity_version') != VERSION and
            (context.get('candidate') or any(v.get('verdict')!='approved'
             for votes in context.get('prior_checks',{}).values() for v in votes))):
        reason = '先前局修工作缺少逐項核對依據，請另行核對未解疑點'
        return hold(context,reason,conflicts=[dict(reason=reason)])


def cross_targets(unit, context):
    """Give the judge the exact current paragraph, without changing sealed obligations."""
    base = context['current_translation']
    source = understanding.plain(unit)
    parts = repair_scope._parts(unit, base, source)
    targets = []
    if unit['id'] != context['unit_id']:
        raise ValueError('跨段疑點與工作區塊不符')
    for item in repair_scope.cross_anchors(context, source, parts):
        a, b = repair_scope.editable_part(unit, base, parts, item['part'])
        targets.append(dict(issue_id=item['issue_id'], part=item['part'],
                            current_cp=[a, b], current_text=base[a:b]))
    return targets


def matches_cross_target(context, span, quote):
    """Disambiguate a repeated judge quote only with its frozen cross-paragraph anchor."""
    by_id = {item['issue_id']:item for item in context.get('obligations',())}
    matches = set()
    for target in context.get('cross_targets',()):
        item = by_id[target['issue_id']]
        a, b = target['current_cp']
        text = target['current_text']
        if (a <= span['start_cp'] < span['end_cp'] <= b
                and text == context['current_translation'][a:b]
                and text.find(span['before']) == text.rfind(span['before'])
                and item['quote'] in quote and quote in item['evidence_quote']):
            matches.add((tuple(item['evidence_cp']), tuple(item['source_cp'])))
    return len(matches) == 1


def pending(context, items=None, conflicts=(), checks=None):
    """Expose the original objection rather than an unhelpful overall veto."""
    wanted = None if items is None else {i['issue_id'] for i in items}
    current = {}
    for stage, vote in (checks or {}).items():
        label = '審核' if stage=='audit' else '複查'
        for row in vote.get('issue_verdicts',[]):
            if row['verdict']!='approved':
                current.setdefault(row['issue_id'],[]).append(label+'　'+row['reason'])
    result = []
    for i in context.get('obligations', []):
        key = i['issue_id']
        if wanted is not None and key not in wanted:
            continue
        reason = '。'.join(current[key]) if key in current else i['reason']
        row = dict(id=key,part=i['part'],quote=i['quote'],reason=reason,stage=i['stage'])
        if 'evidence_quote' in i:
            row.update({field:i[field] for field in ('source_cp','evidence_cp','evidence_quote')})
        if i.get('blocked_cross'):
            row['blocked_cross'] = True
        result.append(row)
    for index, conflict in enumerate(conflicts):
        result.append(dict(id=fingerprint([context['unit_id'],index,conflict])[:24],
                           part=conflict.get('part'), quote=conflict.get('quote',''),
                           reason=conflict['reason']))
    return result


def hold(context, reason, *, items=None, conflicts=(), checks=None):
    unresolved = pending(context, items, conflicts, checks)
    warning = dict(status='warning', reason=reason)
    if unresolved:
        warning.update(open_issues=unresolved)
    return warning


def verification(unit, context, proposed):
    if 'integrity_error' in context:
        raise Conflict(context['integrity_error'])
    if context.get('integrity_version') != VERSION:
        return []
    return issues.project(unit, context, proposed)


def require_complete(unit, context, proposed, checks, stages):
    items = verification(unit, context, proposed)
    if not items:
        return
    for stage in stages:
        vote = checks.get(stage, {})
        if vote.get('issue_basis') != fingerprint(items):
            raise Conflict('疑點清單與核對回執的版本不同，未套用')
    if issues.remaining(items, checks, stages):
        raise Conflict('先前疑點尚無完整的逐項核對證據，未套用')


def merged(unit, context, judged, replacements):
    spans, updates, conflicts = repair_merge.combine(unit, context, judged, replacements)
    if conflicts:
        raise Conflict('舊候選補正與修正稿不一致，未套用')
    return spans, updates
