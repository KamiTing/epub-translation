"""P4. Paired blind review forms and metrics, with no network or model code."""
import json
import secrets
from pathlib import Path

ERRORS = ('major','omitted','name','speaker')
COHORTS = ('mandatory','sampled','unsampled','expanded')
STAGES = ('understand','audit','recheck','resolve')
# Screening floor only. A single error-free short scene cannot establish quality.
MIN_EVALUATED_CHARS = 10000


def forms(output, scenes=None):
    """Create A/B templates separately from the key. Add actual translations before judging."""
    scenes=scenes or json.loads((Path(__file__).parent/'fixtures'/'review_scenes.json').read_text('utf8'))
    dest=Path(output)
    dest.mkdir(exist_ok=False)
    key, entries = {}, []
    for scene in scenes:
        for arm in ('A','B'):
            blind = secrets.token_hex(8)
            key[blind] = dict(group=arm, scene=scene['id'], positions=len(scene['pairs']))
            for n, (source,_) in enumerate(scene['pairs'],1):
                entries.append(dict(blind=blind,position=n,source=source,translation=None,
                                    **dict.fromkeys(ERRORS),fix_seconds=None,issues=None))
    entries.sort(key=lambda r:(r['blind'],r['position']))
    for name,data in (('key',key), ('review',entries)):
        (dest/(name+'.json')).write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    return key,entries


def metrics(rows):
    """Blanks are unjudged, never zero. Error types are reported separately."""
    if any(not isinstance(r.get('source'),str) or not r['source'].strip() for r in rows):
        raise ValueError('缺少原文')
    judged=[r for r in rows if all(r.get(k) is not None for k in (*ERRORS,'fix_seconds','translation'))]
    if any(not isinstance(r['translation'],str) for r in judged):
        raise ValueError('譯文須是文字，整段漏譯請填空字串並標記漏譯')
    if any(not r['translation'].strip() and not r['omitted'] for r in judged):
        raise ValueError('空譯文必須標記漏譯')
    if any(any(type(r[k]) is not int or r[k]<0 for k in ERRORS) or
           type(r['fix_seconds']) not in (float,int) or not 0<=r['fix_seconds']<float('inf') for r in judged):
        raise ValueError('錯誤件數或修正耗時不合理')
    chars=sum(len(r['source']) for r in judged)
    return dict(total=len(rows),judged=len(judged),chars=chars,
        errors={k:sum(r[k] for r in judged) if chars else None for k in ERRORS},
        per_10k={k:round(10000*sum(r[k] for r in judged)/chars,3) if chars else None for k in ERRORS},
        fix_seconds=sum(r['fix_seconds'] for r in judged) if chars else None)


def issue(row, kind, start, end, problem):
    """Pin a reviewer-confirmed issue to an exact blind entry, source and translation."""
    import hashlib
    stamp = json.dumps([row['blind'],row['position'],row['source'],row['translation']],
                       ensure_ascii=False,separators=(',',':')).encode()
    return dict(kind=kind,start_cp=start,end_cp=end,quote=row['source'][start:end],
                problem=problem,version=hashlib.sha256(stamp).hexdigest())


def _keys(row):
    items=row.get('issues')
    if items is None:
        return None
    if not isinstance(items,list):
        raise ValueError('個別錯誤應逐項列出')
    result={k:set() for k in ERRORS}
    for item in items:
        if not isinstance(item,dict):
            raise ValueError('缺少錯誤描述')
        k,a,b,p=(item.get(field) for field in ('kind','start_cp','end_cp','problem'))
        if (k not in ERRORS or type(a) is not int or type(b) is not int
                or not 0<=a<b<=len(row['source']) or not isinstance(p,str) or not p.strip()
                or item!=issue(row,k,a,b,p)):
            raise ValueError('錯誤的位置、引句、問題或受評版本不符')
        key=(a,b,p.strip())
        if key in result[k]:
            raise ValueError('重複登錄同一問題')
        result[k].add(key)
    if any(len(result[k])!=row[k] for k in ERRORS):
        raise ValueError('逐項錯誤與總件數不符')
    return result


def _changes(arms,cohorts,complete):
    changes={name:dict.fromkeys(ERRORS,0 if complete else None)
             for name in ('additional','fixed','persistent')}
    unknown=set()
    if complete:
        for pos in cohorts:
            a,b=arms['A'][pos],arms['B'][pos]
            left,right=_keys(a),_keys(b)
            for k in ERRORS:
                if left is not None and right is not None:
                    same=len(left[k]&right[k])
                elif a[k] and b[k]:
                    # Legacy counters cannot prove that both sides refer to the same fault.
                    unknown.add(k)
                    continue
                else:
                    same=0
                changes['additional'][k]+=b[k]-same
                changes['fixed'][k]+=a[k]-same
                changes['persistent'][k]+=same
    for k in unknown:
        for totals in changes.values():
            totals[k]=None
    return changes,sorted(unknown)


def compare(key, entries, cohorts):
    """cohorts[(scene,position)] is assigned AFTER unblinding, for both sides."""
    arms={arm:{} for arm in ('A','B')}
    for row in entries:
        item=key[row['blind']]
        scope=(item['scene'],row['position'])
        arm=arms[item['group']]
        if scope in arm:
            raise ValueError('同組重複登錄')
        arm[scope]=row
    planned={(v['scene'],n) for v in key.values() for n in range(1,v['positions']+1)}
    if (not cohorts or set(cohorts)!=planned or any(g not in COHORTS for g in cohorts.values()) or
            any(set(a)!=set(cohorts) for a in arms.values()) or
            any(arms['A'][p]['source']!=arms['B'][p]['source'] for p in cohorts)):
        raise ValueError('盲評分組不齊或原文不符')
    report={arm:{g:metrics([r for p,r in rows.items() if g=='all' or cohorts[p]==g])
                 for g in ('all',*COHORTS)} for arm,rows in arms.items()}
    complete=all(v['all']['judged']==len(cohorts) for v in report.values())
    changes,unknown=_changes(arms,cohorts,complete)
    blockers=[]
    if not complete:
        blockers.append('unjudged')
    if unknown:
        blockers.append('unmatched_issues')
    if any(changes['additional'].values()):
        blockers.append('new_errors')
    if set(cohorts.values()) != set(COHORTS):
        blockers.append('missing_cohort')
    if min(r['all']['chars'] for r in report.values()) < MIN_EVALUATED_CHARS:
        blockers.append('small_sample')
    return dict(metrics=report,complete=complete,**changes,uncertain_types=unknown,
                blockers=blockers,hold_full_check=bool(blockers))


def stage_metrics(rows):
    """Use after unblinding. Unobserved stages and unknown usage stay unknown."""
    report={}
    for stage in STAGES:
        items=[row for row in rows if row['stage']==stage]
        summary={'requests':len(items)}
        for field in ('seconds','input_tokens','output_tokens','recovered','introduced','resent_targets'):
            known=[r[field] for r in items if r.get(field) is not None]
            if any((type(v) is not int and not (field=='seconds' and type(v) is float))
                   or not 0<=v<float('inf') for v in known):
                raise ValueError('階段數值無效')
            summary[field]=dict(known_sum=sum(known) if known else None,unknown=len(items)-len(known))
        report[stage]=summary
    if len(rows)!=sum(r['requests'] for r in report.values()):
        raise ValueError('無效評估階段')
    return report


if __name__=='__main__':
    import sys
    forms(sys.argv[1])
