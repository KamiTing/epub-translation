"""Immutable run requirements, separate from evidence and adoption permission."""

DEFAULT = {'audit': True, 'recheck': True, 'adoption': 'automatic',
           'manual_scope': 'changes_and_issues', 'review_mode': 'human',
           'max_repair_rounds': 1, 'retry_unresolved': False}


def normalize(value=None):
    if value is None:
        return dict(DEFAULT)
    if not isinstance(value, dict) or set(value) - set(DEFAULT):
        raise ValueError('流程設定包含不支援的欄位')
    policy = dict(DEFAULT, **value)
    if any(type(policy[key]) is not bool for key in ('audit', 'recheck')):
        raise ValueError('審核與複查設定必須為布林值')
    if policy['adoption'] not in ('automatic', 'manual'):
        raise ValueError('採用方式無效')
    if policy['manual_scope'] not in ('changes_and_issues', 'all_units'):
        raise ValueError('人工確認範圍無效')
    if policy['adoption'] == 'automatic' and policy['manual_scope'] == 'all_units':
        raise ValueError('全部人工確認須搭配人工採用')
    if policy['review_mode'] not in ('human', 'machine'):
        raise ValueError('審查方式無效')
    if type(policy['max_repair_rounds']) is not int or not 1 <= policy['max_repair_rounds'] <= 2:
        raise ValueError('自動修正上限須為 1 或 2 輪')
    if type(policy['retry_unresolved']) is not bool:
        raise ValueError('重試疑點設定無效')
    if policy['review_mode'] == 'machine':
        policy.update(adoption='automatic', manual_scope='changes_and_issues')
    return policy


def stages(value=None):
    policy = normalize(value)
    return ('translate', 'understand', *[key for key in ('audit', 'recheck') if policy[key]],
            *(['resolve'] if policy['review_mode'] == 'machine' and (policy['audit'] or policy['recheck']) else []), 'apply')


def requirements(value=None):
    policy = normalize(value)
    return tuple(key for key in ('audit', 'recheck') if policy[key])


def adoption_decision(value, target_hash, checks, *, human_approved=False,
                      changed=True, open_issue=False, protected=False):
    """Checks supplied here must already have valid source/context dependencies.

    A disabled check is not approval. Known adverse evidence remains a blocker.
    Human approval settles this exact target, but never overrides write protection.
    """
    policy = normalize(value)
    if protected:
        return {'can_apply': False, 'reason': 'write_protected'}
    if human_approved:
        return {'can_apply': True, 'reason': 'human_verified'}
    current = {stage: check for stage, check in checks.items()
               if check.get('target_hash') == target_hash}
    if open_issue or any(c.get('verdict') in ('rejected', 'uncertain') for c in current.values()):
        return {'can_apply': False, 'reason': 'unresolved_findings'}
    missing = [stage for stage in requirements(policy)
               if current.get(stage, {}).get('verdict') != 'approved']
    if missing:
        return {'can_apply': False, 'reason': 'missing_checks', 'missing': missing}
    if policy['adoption'] == 'manual' and (changed or policy['manual_scope'] == 'all_units'):
        return {'can_apply': False, 'reason': 'await_human'}
    return {'can_apply': True, 'reason': 'machine_verified' if requirements(policy) else 'unchecked_by_policy'}
