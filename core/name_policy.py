"""K09. A scoped spelling permission is not a bilingual identity decision."""
import re
from review_context import digest

VERSION = 'name_policy.v2'
RULE = ('逐處對照 name_policy。pending 請用 provisional 中文音譯並保留稱呼語氣，無建議則依讀音暫譯。不得猜漢字、'
        '補親屬、當成已核准或留下未譯日文。conflict 留待確認。指定譯法只在標示處優先。'
        '照常檢查其餘正文漏譯、敬稱與語意。比對位置是字面線索，不是語意證明。')
# A katakana word in isolation might be an ordinary noun. Do not whitelist
# arbitrary katakana, a whole unit, or even the next occurrence of the name.
SUFFIXES = ('ちゃん','さん','くん','さま','様','殿','君','坊','副駅長','駅長','副船長','船長','副隊長','隊長')
ADDRESS = re.compile(r'(?<![ァ-ヺー])[ァ-ヺー]{2,32}?(?P<title>' + '|'.join(SUFFIXES) + ')')
KANA = re.compile(r'[ぁ-ゖァ-ヺー]{2,}')


# Working spelling only. Never infer identity, gender or kanji.
SYLLABLES = dict(zip('アイウエオカキクケコガギグゲゴサシスセソザジズゼゾタチツテトダヂヅデドナニヌネノハヒフヘホバビブベボパピプペポマミムメモヤユヨラリルレロワン',
                     '艾伊烏艾歐卡奇庫凱可加吉古格戈莎希斯瑟索札吉茲澤佐塔奇茲特托達吉茲德多娜妮努涅諾哈希芙赫霍巴比布貝波帕皮普佩波瑪米姆梅莫亞優尤拉莉露蕾羅瓦恩',strict=True))
TITLES={'ちゃん':'醬','さん':'桑','くん':'君','さま':'大人','様':'大人','殿':'閣下','君':'君',
        '坊':'坊','副駅長':'副站長','駅長':'站長','船長':'船長','副船長':'副船長','隊長':'隊長','副隊長':'副隊長'}


def guidance(assignment,text):
    items={r['source']:r.get('provisional') for group in policy(assignment).values()
           for r in group['positions'] if r['state']=='pending' and r['source'] in text}
    if not items:return ''
    return '未定称呼仅作中文音译，保留敬称，不猜本名或亲属，不留日文。'+ '、'.join(
        f'{s}→{t}' for s,t in items.items() if t)


def rules(source, uid, terms, decisions, machine, offset=0, *, series=()):
    forms = {}
    for t in terms:
        if t.get('kind') != '人物':
            continue
        for f in [t, *t.get('name_forms', [])]:
            if f.get('source') and f.get('target'):
                forms.setdefault(f['source'], []).append((f['target'], t.get('id'), t.get('version')))
    # Only compact spellings actually granted to this unit. No entity label,
    # quotation, alias or cross-chapter claim becomes an editorial registration.
    bound = {}
    for match in series:
        term, pin = match['term'], match['pin']
        if pin['unit']==uid and term['kind']=='人名':
            bound.setdefault(term['source'], []).append((term['target'], digest(pin)))
    for m in ADDRESS.finditer(source):
        a, b = offset + m.start(), offset + m.end()
        surface = m.group()
        base = surface[:-len(m['title'])]
        options = []
        mode = 'pending'
        # A registered stem authorizes that stem only, not a guessed title.
        for name in (surface, base):
            single = [(r['target'], r.get('review'), r.get('entity')) for r in decisions
                      if (r['unit_id'], r['start_cp'], r['end_cp'], r['source']) == (uid, a, a+len(name), name)]
            scoped = [(r['target'], r['id'], r.get('review_id')) for r in machine
                      if r['source'] == name and any(v['unit_id'] == uid and a >= v['minimum_cp']
                                                     for v in r['eligible_mentions'])]
            for priority, values in enumerate((single, forms.get(name, []), scoped, bound.get(name, []))):
                if values:
                    options.append((priority, -len(name), name, values))
        row = dict(unit_id=uid, start_cp=a, end_cp=b, source=surface)
        authority = []
        if options:
            priority, _, name, authority = min(options, key=lambda x: x[:2])
            mode = ('occurrence', 'registered', 'checked', 'series')[priority]
            if len(authority) != 1:
                mode = 'conflict'
            else:
                row.update(target=authority[0][0], applies_to=name)
        if mode=='pending' and all(c in SYLLABLES for c in base):
            row['provisional']=''.join(SYLLABLES[c] for c in base)+TITLES[surface[len(base):]]
        row['state'] = mode
        row['rule_id'] = digest([VERSION, row, authority])[:20]
        yield row


def assess(rows, text, source):
    """Consume each surface once, never turn a count match into approval."""
    cursor = 0
    checked = []
    from translation_coverage import kana
    for row in rows:
        expected = row.get('target', row['source'])
        start = text.find(expected, cursor)
        provisional_at = text.find(row['provisional'], cursor) if row.get('provisional') else -1
        item = dict(row, match='unverified')
        if provisional_at>=0 and (start<0 or provisional_at<start):
            cursor=provisional_at+len(row['provisional'])
            item.update(match='temporary',target_cp=[provisional_at,cursor])
            checked.append(item)
            continue
        if start >= 0:
            cursor = start + len(expected)
            item.update(match='literal', target_cp=[start, cursor])
        checked.append(item)
    residue = list(kana(text))
    return dict(target_hash=digest(text), positions=checked, residual_kana=residue)


def attach(snapshot, units, terms, stage):
    if snapshot.get('source_language', 'ja') != 'ja':
        return
    fragment = snapshot.get('_analysis_fragment') or snapshot.get('window_scope', {})
    offset = fragment.get('source_cp', [0])[0]
    result = {}
    series = snapshot.get('_series_references', []) if stage=='translate' else ()
    if stage=='understand' and snapshot.get('approved_series_forms'):
        import analysis_forms
        series = analysis_forms.address_rules(snapshot)
    for unit in units:
        uid, source = unit['unit_id'], unit['source_text']
        if stage=='translate' and '[[' in source:
            tokens=set(snapshot.get('boundary_tokens',snapshot.get('segmentation',{}).get('boundary_tokens',[])))
            source=re.sub(r'\[\[[a-f0-9]{8}:\d+\]\]',lambda m:'\n\n' if m[0] in tokens else '',source)
        rows = list(rules(source, uid, terms, snapshot.get('_occurrence_choices', []),
                          snapshot.get('_machine_name_rules', []), offset,
                          series=series))
        if not rows:
            continue
        ctx = snapshot.get('resolution_context', {})
        draft = ctx if ctx.get('unit_id') == uid else unit
        text = next((draft[k] for k in ('proposed_translation','current_translation','editable_translation','translation')
                     if isinstance(draft.get(k), str)), '')
        result[uid] = assess(rows, text, source)
    if result:
        person = snapshot['person_context']
        person['name_policy'] = dict(version=VERSION, instruction=RULE, units=result)
        person['semantic_hash'] = digest({k:v for k,v in person.items() if k!='semantic_hash'})


def policy(snapshot):
    return snapshot.get('person_context', {}).get('name_policy', {}).get('units', {})


def synthesis(parent, reports):
    # Only positions actually disclosed by these reports. No previous drafts.
    units = {}
    for report in reports:
        for ev in report['evidence']:
            uid = ev['unit_id']
            for row in policy(parent).get(uid, {}).get('positions', []):
                if row['state']=='series':
                    # The grant belongs to the source window, not to synthesis.
                    continue
                if ev['start_cp'] <= row['start_cp'] and row['end_cp'] <= ev['end_cp']:
                    units.setdefault(uid, {})[row['rule_id']] = {
                        k:v for k,v in row.items() if k not in ('target_cp','match')}
    return {'name_policy':dict(version=VERSION, instruction=RULE,
             units={k:{'positions':list(v.values())} for k,v in units.items()})} if units else {}


def pending_forms(snapshot):
    return [dict(unit_id=k, source=r['source'], start_cp=r['start_cp'], end_cp=r['end_cp'])
            for k,p in policy(snapshot).items() for r in p['positions']
            # A scoped spelling cannot authorize a shared identity.
            if r['state'] in ('pending', 'conflict', 'occurrence', 'series')]


def receipt(snapshot, uid):
    item = policy(snapshot).get(uid)
    if not item:
        return None
    return dict(version=VERSION, rules=[r['rule_id'] for r in item['positions']],
                target_hash=item['target_hash'])


def protect(snapshot, uid, target, outcome, checks=None, *, retained=False):
    basis = policy(snapshot).get(uid)
    if not basis or outcome['reason'] == 'write_protected':
        return outcome
    rows = [{k:v for k,v in r.items() if k not in ('match','target_cp')} for r in basis['positions']]
    audit = assess(rows, target, snapshot['_sources'][uid]['text'])
    unresolved = [r for r in audit['positions'] if r['state'] in ('pending','conflict')]
    expected = dict(version=VERSION, rules=[r['rule_id'] for r in rows], target_hash=audit['target_hash'])
    if any(d.get('name_policy') != expected for d in (checks or {}).values()):
        return dict(outcome, can_apply=False, reason='name_policy_missing',
                    detail='稱呼判準或受驗稿版本不一致，保留現稿待確認。')
    if any(r['state']=='occurrence' and r['match']!='literal' for r in audit['positions']):
        return dict(outcome, can_apply=False, reason='name_unverified', name_review=audit,
                    detail='逐處指定的譯名未對回該處受驗稿，請核對稱呼。')
    if audit['residual_kana'] and unresolved and not retained:
        return dict(outcome,can_apply=False,reason='possible_omission',name_pending=True,name_review=audit,
                    detail='未定稱呼或正文仍有日文，請補譯或核准逐處例外。')
    if audit['residual_kana'] and not retained:
        return dict(outcome, can_apply=False, reason='possible_omission', name_review=audit,
                    detail='稱呼以外仍有日文，請檢查正文漏譯。')
    if not unresolved:
        return outcome
    if any(r['match'] != 'temporary' or r['state']=='conflict' for r in unresolved):
        return dict(outcome, can_apply=False, reason='name_unverified', name_review=audit,
                    detail='未定稱呼缺少逐處依據，請核對是否猜名、漏稱或補入親屬。')
    # Do not overrule a negative vote: it can contain unrelated objections.
    return dict(outcome, name_review=audit, name_pending=True,
                detail='稱呼使用中文暫譯，尚待確認譯名。其他審核意見仍保留。')
