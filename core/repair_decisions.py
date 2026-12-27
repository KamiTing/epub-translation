"""Per-position evidence is useful for a retry, never a replacement for a whole-version vote."""
from reuse_evidence import fingerprint
from store import Conflict

VERSION = 'repair_decisions.1'
CONTRACT = """
本次允許修正的位置以 repair_scope 全部項目為準。舊疑點只供溯源，不限制本次指派。
整體 verdict、reason、evidence 仍必填。另回傳 span_verdicts 陣列，每個位置恰好一次，格式為
{"span_id":"照抄","verdict":"approved|rejected|uncertain","reason":"此處的具體理由","linked":["其他相依的 span_id"]}。
只依原文與實際修正結果逐處判斷。互相影響的稱呼、施受、重複句或因果須用 linked 指明，沒有則填 []。
無法確認時選 uncertain。只有每一處都通過且合併後的完整譯文也正確才可給整體 approved。
其他位置有誤仍須回報所有判斷，不可因某一處退回就忽略其他處。"""


def validate(scope, vote):
    """Validate on input and again before replaying a sealed decision."""
    ids = {p['span_id'] for p in scope}
    values = vote.get('span_verdicts')
    if (len(ids) != len(scope) or not isinstance(values, list) or len(values) != len(scope)):
        raise ValueError('局修須逐處判定，數量與本次修正範圍不符')
    seen = set()
    for d in values:
        if not isinstance(d, dict) or set(d) != {'span_id','verdict','reason','linked'}:
            raise ValueError('局修逐處判定欄位不完整')
        key, links = d['span_id'], d['linked']
        if (not isinstance(key, str) or key not in ids or key in seen
                or d['verdict'] not in ('approved','rejected','uncertain')
                or not isinstance(d['reason'],str) or not 0 < len(d['reason'].strip()) <= 1000
                or not isinstance(links,list) or len(links) >= len(scope)
                or not all(isinstance(x,str) and x in ids and x != key for x in links)
                or len(set(links)) != len(links)):
            raise ValueError('局修逐處判定重複、位置不符或相依項目無效')
        if vote['verdict'] == 'approved' and d['verdict'] != 'approved':
            raise ValueError('仍有修正未通過，不能核准整份稿件')
        seen.add(key)


def stamp(scope, vote):
    if len(scope) > 1:
        validate(scope, vote)
    return dict(vote, scope_basis=fingerprint(scope))


def checked(scope, vote):
    if not scope or vote.get('scope_basis') != fingerprint(scope):
        raise Conflict('局部核對範圍與回執不符')
    if len(scope) > 1:
        validate(scope, vote)


def group_results(scope, votes, stages):
    """Keep only independent unanimous positions. A unit veto is never waived."""
    if len(scope) < 2 or not stages or set(votes) != set(stages):
        return []
    ids = {x['span_id'] for x in scope}
    by_id = {k: [] for k in ids}
    edges = {k: set() for k in ids}
    veto = set()
    for stage in stages:
        vote = votes[stage]
        checked(scope, vote)
        failed = set()
        for row in vote['span_verdicts']:
            k = row['span_id']
            by_id[k].append(row)
            if row['verdict'] != 'approved':
                failed.add(k)
            for other in row['linked']:
                edges[k].add(other)
                edges[other].add(k)
        # No identified cause for a global failure. Never invent a safe subset.
        if vote['verdict'] != 'approved' and not failed:
            veto.update(ids)
        veto.update(failed)
    for x in scope:
        for y in scope:
            if x['part'] == y['part'] or (x['before'] and x['before'] == y['before']):
                edges[x['span_id']].add(y['span_id'])
    stack = list(veto)
    while stack:
        for k in edges[stack.pop()] - veto:
            veto.add(k)
            stack.append(k)
    result = []
    for edit in scope:
        k = edit['span_id']
        reasons = [d['reason'] for d in by_id[k] if d['verdict'] != 'approved']
        state = 'revise' if reasons else 'linked' if k in veto else 'preserve'
        reason = '。'.join(dict.fromkeys(reasons)) if reasons else (
            '相依位置或整稿仍有疑點' if k in veto else '此處已通過所選核對')
        result.append(dict(part=edit['part'], span_id=k, state=state, reason=reason,
                           before=edit['before'], after=edit['after']))
    return result


def retry(groups, authorized):
    """Freeze approved slices; an extra round may only rewrite the remainder."""
    keep = {g['span_id']:g for g in groups if g['state']=='preserve'}
    if not keep or len(keep)==len(authorized):
        return None
    pending = [s for s in authorized if s['span_id'] not in keep]
    fixed = [dict(span_id=k,before=g['before'],after=g['after']) for k,g in keep.items()]
    return pending,fixed


def combine(base, retry_plan, update):
    """Validate only the requested subset before joining it with sealed edits."""
    import local_repair
    pending, fixed = retry_plan
    local_repair.apply(base,pending,update['replacements'])
    return dict(replacements=fixed+update['replacements'])
