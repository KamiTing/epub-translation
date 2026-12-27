"""P3d. Decide whether a proposed local change still needs arbitration."""
from reuse_evidence import fingerprint
from store import Conflict
import local_repair
import term_forms

CONTRACT=('僅對整段 rejected 且有唯一明確措辭錯誤，可加 repair_span 欄位 '
          '{"kind":"wording","before":"受驗稿唯一逐字片段","start_cp":0,"end_cp":2}。'
          '位置從 0 起，結尾不含。身分、發言者或原意不明時請勿填。')


def check_hint(item, decision, packet):
    if 'repair_span' not in decision:
        return
    import chapter_review
    span=decision['repair_span']
    if (not item['id'].startswith('unit:') or item['kind']!='unit' or decision['verdict']!='rejected'
            or not isinstance(span,dict) or set(span)!={'kind','before','start_cp','end_cp'}
            or span['kind']!='wording' or not isinstance(span['before'],str)
            or not 0<len(span['before'].strip())<=4000):
        raise ValueError('局部修補提示須為單一未通過譯稿的明確位置')
    proposed=chapter_review.units(packet)[item['unit_id']]['proposed_translation']
    try:
        local_repair.locate(proposed,span['before'],span)
    except Conflict as e:
        raise ValueError('修補提示與受驗稿的位置不符') from e


def _unique(text,quote):
    return bool(quote and text.find(quote)>=0 and text.find(quote)==text.rfind(quote))


def _blocked(reason):
    return dict(route='hold',reason=reason)


def _direct(context,quote,before,instruction,after=None,rule=None):
    base=context['current_translation']
    if not _unique(base,before):
        return _blocked('無法唯一定位待改文字，已保留現稿')
    try:
        spans=local_repair.bind(base,[dict(before=before,instruction=instruction)])
    except Conflict:
        return _blocked('局部範圍跨越格式或換行，已保留現稿')
    route=dict(route='term' if after else 'span',reason=instruction,spans=spans,
               evidence=dict(unit_id=context['unit_id'],quote=quote))
    if after:
        route.update(rule=rule,replacements=[dict(before=before,after=after,span_id=spans[0]['span_id'])])
    return route


def select(store,unit,context,stages,packet):
    """A judge remains the default. Free-text reasons alone never supply a range."""
    import check_targets,person_search
    if context.get('candidate') is not None or not stages:
        return None
    base=context['current_translation']
    uid=unit['id']
    source=packet['_sources'][uid]['text']
    rows=[]
    for stage in stages:
        found=context.get('prior_checks',{}).get(stage,[])
        if len(found)!=1:
            return None
        vote=found[0]
        if (vote.get('fragment_decisions') or not vote.get('target_version')
                or not check_targets.matches(vote,stage,'unit:'+uid,base,unit['source_sha256'])):
            return None
        if vote.get('needed_source_ids'):
            return _blocked('判定仍缺少原文證據，已保留現稿')
        if vote['verdict']=='uncertain':
            return None
        rows.append(vote)
    if (any(proof.get('counter') for proof in packet.get('proofs',{}).values())
            or context.get('problem',{}).get('missing')):
        return None
    problem=context['problem']
    if any(r.get('omissions') for r in rows):
        first=rows[0]
        if not all(r['verdict']=='rejected' and r.get('omissions')==first.get('omissions') for r in rows):
            return _blocked('漏譯範圍判定不一致，請人工核對')
        spans=[dict(before='',insertion=i,instruction='只補入漏譯原句「'+i['quote']+'」，勿重複左右文字')
               for i in first['omissions']]
        return dict(route='span',reason=first['reason'],spans=local_repair.bind(base,spans),
                    evidence=first['evidence'])
    conflicts=problem.get('name_conflicts',[])
    if conflicts:
        if len(conflicts)!=1 or any(r['verdict']!='approved' for r in rows):
            return None
        c=conflicts[0]
        form=c['source']
        if len(c.get('targets',[]))!=1 or person_search.current_choices(store,unit):
            return None
        target=c['targets'][0]
        old=c.get('observed') or form
        if ('／' in old or len(old)<2 or target in base or target==old
                or not _unique(source,form) or old not in base):
            return None
        # Require a single effective human registration for this exact form.
        matched=[(t,s,v) for t in store.terms(unit['book']) for s,v in term_forms.mappings(t)
                 if s and s in source and t['kind']=='人物']
        if len(matched)!=1 or matched[0][1:]!=(form,target):
            return None
        term=matched[0][0]
        # Never rewrite a substring inside a longer approved name.
        if any(old in v and old!=v and v in base for t in store.terms(unit['book'])
               for _,v in term_forms.mappings(t)):
            return None
        return _direct(context,form,old,'依本處唯一核准稱呼建立候選',target,
                       dict(id=term['id'],version=term['version'],form=form,target=target))
    if problem.get('reason')!='unresolved_findings':
        return None
    if not rows or any(r['verdict']!='rejected' or not r.get('repair_span') for r in rows):
        return None
    first=rows[0]
    span=first['repair_span']
    if any(r['repair_span']!=span or r['evidence']!=first['evidence'] for r in rows[1:]):
        return None
    ev=first['evidence']
    if ev['unit_id']!=uid or not _unique(source,ev['quote']):
        return _blocked('原文引句無法唯一定位，已保留現稿')
    # An adjudicator, not a prose rewrite, handles registered names.
    if any(s in ev['quote'] or v in span['before'] for t in store.terms(unit['book'])
           for s,v in term_forms.mappings(t)):
        return None
    return _direct(context,ev['quote'],span['before'],first['reason'])


def basis(context):
    identity=[context['unit_id'],context['current_translation'],context.get('candidate')]
    if context.get('_direct'):
        identity.extend([context['_direct'],context.get('prior_checks')])
    if 'integrity_version' in context:
        identity.extend([context['integrity_version'],context.get('obligations'),context.get('merge_plan')])
    return fingerprint(identity)
