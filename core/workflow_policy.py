"""Immutable run requirements, separate from evidence and adoption permission."""

DEFAULT = {'audit': True, 'recheck': True, 'adoption': 'automatic',
           'manual_scope': 'changes_and_issues', 'review_mode': 'human',
           'max_repair_rounds': 1, 'retry_unresolved': False}


def normalize(value=None):
    if value is None:
        return dict(DEFAULT)
    if not isinstance(value, dict) or set(value) - set(DEFAULT) - {'sampling','pause_at','human_confirmation'}:
        raise ValueError('流程設定包含不支援的欄位')
    policy = dict(DEFAULT, **value)
    # Keep the dormant choice on the workflow, never in a model profile.
    remembered = policy.pop('human_confirmation', None)
    if remembered is not None:
        if not isinstance(remembered, dict) or set(remembered) - {'adoption','manual_scope','pause_at'}:
            raise ValueError('先前的人工確認設定無效')
        remembered = normalize(remembered)
        if policy['review_mode'] == 'human':
            policy.update({k: remembered[k] for k in ('adoption','manual_scope','pause_at') if k in remembered})
    if any(type(policy[key]) is not bool for key in ('audit', 'recheck')):
        raise ValueError('審核與複查設定必須為布林值')
    spec=policy.pop('sampling',None)
    if spec is not None:
        if (not isinstance(spec,dict) or set(spec)-{'percent','extra'}
                or type(spec.get('percent')) is not int or not 1<=spec['percent']<=100):
            raise ValueError('抽查比例須為 1 到 100 的整數')
        extra=spec.get('extra',{})
        if (not isinstance(extra,dict) or len(extra)>256
                or any(not isinstance(k,str) or not 1<=len(k)<=128 or not isinstance(v,str)
                       or not 1<=len(v.strip())<=160 or len(v)>160 for k,v in extra.items())):
            raise ValueError('追加複查須指定段落和原因，原因最多 160 字')
        if policy['audit'] and policy['recheck']:
            policy['sampling']={'percent':spec['percent'],'extra':{k:v.strip() for k,v in extra.items()}}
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
    stops=policy.pop('pause_at',[])
    if not isinstance(stops,list) or any(k not in ('draft','names','volume') for k in stops):
        raise ValueError('人工停點設定無效')
    if stops and policy['review_mode']=='human':policy['pause_at']=sorted(set(stops))
    if policy['review_mode'] == 'machine':
        human = remembered or dict(policy, pause_at=sorted(set(stops)))
        if human['adoption'] == 'manual' or human.get('pause_at'):
            policy['human_confirmation'] = {k: human[k] for k in ('adoption','manual_scope','pause_at') if human.get(k)}
        policy.update(adoption='automatic', manual_scope='changes_and_issues')
    return policy


def switch(value, mode):
    policy = normalize(value)
    return normalize(dict(policy, review_mode=mode))


def stages(value=None):
    policy = normalize(value)
    return ('translate', 'understand', *[key for key in ('audit', 'recheck') if policy[key]],
            *(['resolve'] if policy['review_mode'] == 'machine' and (policy['audit'] or policy['recheck']) else []), 'apply')


def requirements(value=None):
    policy = normalize(value)
    return tuple(key for key in ('audit', 'recheck') if policy[key])


def adoption_decision(value, target_hash, checks, *, human_approved=False,
                      changed=True, open_issue=False, protected=False, waiver=None):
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
    if (missing==['recheck'] and not changed and policy.get('sampling') and waiver
            and waiver.get('bucket')=='skipped' and waiver.get('level',0)>policy['sampling']['percent']
            and current.get('audit',{}).get('verdict')=='approved' and 'recheck' not in checks):
        if policy['adoption']=='manual' and policy['manual_scope']=='all_units':
            return {'can_apply':False,'reason':'await_human','waiver':waiver}
        return {'can_apply':True,'reason':'audit_only_by_policy','waiver':waiver}
    if missing:
        return {'can_apply': False, 'reason': 'missing_checks', 'missing': missing}
    if policy['adoption'] == 'manual' and (changed or policy['manual_scope'] == 'all_units'):
        return {'can_apply': False, 'reason': 'await_human'}
    return {'can_apply': True, 'reason': 'machine_verified' if requirements(policy) else 'unchecked_by_policy'}
