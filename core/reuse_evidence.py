"""Pure content-bound evidence helpers. Never changes selected revisions."""
import hashlib,json

def fingerprint(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def content_basis(source,text,format_contract=None):
    return {'source_hash':fingerprint(source),'target_hash':fingerprint(text),
            'format_hash':fingerprint(format_contract)}

def assess_reuse(current,evidence,dependencies):
    """Return explicit validity; absence of evidence is never approval."""
    if not evidence:return {'validity':'unknown','reasons':['missing_evidence']}
    reasons=[]
    for field,reason in [('source_hash','source_changed'),('target_hash','selected_text_changed'),('format_hash','format_changed')]:
        if evidence.get('basis',{}).get(field)!=current.get(field):reasons.append(reason)
    if evidence.get('dependencies')!=dependencies:reasons.append('dependencies_changed')
    return {'validity':'stale' if reasons else 'current','reasons':reasons}

def unit_plan(current,evidence,dependencies,working_copy=False,protected=False):
    """Select the earliest missing obligation without mutating evidence."""
    validity=assess_reuse(current,evidence,dependencies)
    result={'next_action':'understand','validity':validity['validity'],'reasons':validity['reasons'],
            'completion_basis':'incomplete','write_protected':protected}
    if working_copy:
        return dict(result,next_action='await_human',reasons=['working_copy_present'])
    if validity['validity']!='current':return result
    if evidence.get('human_unit_approved'):
        return dict(result,next_action='none',completion_basis='human_verified')
    # Decisions apply only to the explicitly enumerated findings of this target.
    findings=evidence.get('findings',[])
    unresolved=[i for i in findings if i.get('resolution') not in ('resolved','dismissed')]
    if unresolved:return dict(result,next_action='await_human',reasons=['unresolved_findings'])
    if evidence.get('target_covered') and findings:
        return dict(result,next_action='none',completion_basis='reviewed_with_human_dispositions')
    approved=lambda stage:evidence.get(stage,{}).get('verdict')=='approved' and evidence[stage].get('target_hash')==current['target_hash']
    if approved('audit') and approved('recheck'):
        return dict(result,next_action='none',completion_basis='machine_verified')
    if approved('audit'):return dict(result,next_action='recheck')
    if evidence.get('analysis_current'):return dict(result,next_action='audit')
    return result
