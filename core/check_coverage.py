"""P3a/b. Freeze a second-pass population and grow only its unmet obligations.

No model may declare a target exempt. A waiver is valid only for the exact
unchanged source/draft with a durable independent first-pass approval.
"""
from collections import defaultdict
import json
import re

import chapter_review
import check_targets
import workflow_policy
from reuse_evidence import fingerprint
from store import Conflict, dumps

VERSION='recheck_selection.v1'
NEGATION=re.compile(r'ない|なかっ|なく|ません|ぬ[。、「」]|ず[に、。]|否定|じゃな|違う|決して|まい[。、]|無い|[不沒没未無无非別别莫勿]')
SPEAKER=re.compile(r'あの人|彼女|あいつ|そいつ|誰|どちら|お前|きみ|あなた|彼[はがのにを]|俺[はが]|私[はが]|と言[っう]|答え|叫ん|囁い|他[們的說]|她[們的說]')
QUOTES=re.compile('[「『“‘]')
NAME=re.compile(r'[ァ-ヶー]{3,}|さん|ちゃん|くん|様|殿|先輩|先生|師匠|陛下')
NUMBER=re.compile(r'[０-９0-9]+')
BREAKS=re.compile('[！？。!?]+')


def active(policy):
    return bool(policy['audit'] and policy['recheck'] and policy.get('sampling'))


def _earlier(store,book,chapter,run):
    """The old rank remains pinned even if only the delta is sent in a later run."""
    known={}
    for record in store.db.execute("""SELECT c.recheck,c.run FROM pipeline_chapters c
            JOIN book_pipelines b ON b.id=c.run
            WHERE b.book=? AND c.chapter=? AND c.run!=? AND c.recheck IS NOT NULL
            ORDER BY b.created DESC,c.rowid DESC""",(book,chapter,run)):
        result=json.loads(record[0])
        coverage=result.get('coverage',{})
        for decision in result.get('decisions',()):
            if decision.get('target_version'):
                known.setdefault((decision['id'],decision['target_version']),dict(verdict=decision['verdict'],run=record[1]))
        if coverage.get('version')==VERSION:
            for uid,entry in coverage.get('follow_up',{}).items():
                known.setdefault(('unit:'+uid,entry['version']),dict(bucket='due',run=record[1]))
            for key,item in coverage['entries'].items():
                known.setdefault((key,item['version']),dict(item,run=record[1]))
    return known


def _risk(info, row, item, original, data, flags, terms, people, concerns, prior):
    uid=row['unit_id']
    source=row['source_text']
    raw=row['proposed_translation']
    # Read the manuscript, never count numeric indices in protected layout markers.
    target=row['translation'] if raw==row['editable_translation'] else raw
    scene=info.get(uid,{})
    reasons=[]
    if not source.strip() or not target.strip() or not scene or scene.get('inside') or scene.get('disclosure'):
        reasons.append('unclear_boundary')
    if item['target_kind']!='current' or row.get('changes') or row['editable_translation']!=raw:
        reasons.append('changed')
    if prior.get('bucket')=='due':
        reasons.append('previous_expansion')
    if item.get('prior_objection') or prior.get('verdict') in ('uncertain','rejected'):
        reasons.append('dispute')
    if uid in concerns or uid in flags:
        reasons.append('flag')
    if item.get('proof_ids'):
        reasons.append('evidence')
    if uid in people or NAME.search(source) or any(s in source for s in terms):
        reasons.append('name_or_term')
    signals=original.get('draft_signals') or {}
    if signals.get('doubts') or signals.get('names'):
        reasons.append('draft_signal')
    if NEGATION.search(source) or NEGATION.search(target):
        reasons.append('negation')
    if (SPEAKER.search(source) or SPEAKER.search(target) or
            source.count('「')!=source.count('」') or source.count('『')!=source.count('』') or
            len(QUOTES.findall(source))>1 or bool(QUOTES.search(source))!=bool(QUOTES.search(target))):
        reasons.append('speaker')
    if (len(source)>1200 or len(target)*2<len(source) or len(target)>len(source)*2+10
            or len(BREAKS.findall(source))>len(BREAKS.findall(target))+1
            or NUMBER.findall(source)!=NUMBER.findall(target)
            or source.count('\n')!=target.count('\n') or any(c in target for c in ('[[','�','□'))
            or re.search('[ぁ-ん]',target)):
        reasons.append('possible_loss')
    if (prior.get('bucket')=='skipped' and prior.get('level',101)<=data['percent']):
        reasons.append('higher_sample')
    return reasons


def _first_pass(store, run, chapter, review, snapshot, audit, original, data):
    """A partial, unmatched or missing first pass cannot qualify for sampling."""
    import book_pipeline
    if not audit or audit.get('remaining_ids'):
        raise Conflict('首查未完成，不能縮小複查範圍')
    verified={d['id']:d for d in audit['decisions']}
    graph=book_pipeline.items(data['entity_graph'])
    drafts=chapter_review.units(original)
    candidates={c['unit_id']:c['text'] for c in data['candidates']}
    expected={'unit:'+k for k in drafts}|{i['id'] for i in graph}
    if set(verified)!=expected or len(verified)!=len(audit['decisions']):
        raise Conflict('首查範圍缺漏或重複，未放行選擇性複查')
    for key,v in verified.items():
        if key.startswith('unit:'):
            uid=key[5:]
            text=candidates.get(uid,drafts[uid]['editable_translation'])
            source=original['_sources'][uid]['source_sha256']
        else:
            source=None
            text=next(i['value'] for i in graph if i['id']==key)
        if (not v.get('target_version') or not check_targets.matches(v,'audit',key,text,source)
                or v['verdict'] not in ('approved','rejected','uncertain')):
            raise Conflict('首查判定與本次受驗版本不同，未放行選擇性複查')
    return verified


def _durable(store, run, chapter, review, audit, *, expected=None):
    """Check the original signed result and all required delivered pages, including retained windows."""
    import review_transport,stage_windows
    rows=store.db.execute("""SELECT p.id,p.data FROM stage_window_plans p
        JOIN book_pipelines b ON b.id=p.run WHERE p.review=? AND p.chapter=? AND p.stage='audit'
        AND b.book=? ORDER BY p.rowid DESC""",(review,chapter,run['book']))
    for pid,raw in rows:
        if expected is not None and expected!=pid:
            continue
        from input_integrity import InputBlocked
        try:
            merged=stage_windows.merged(store,pid)
        except InputBlocked:
            continue
        if merged!=audit:
            continue
        stored=json.loads(raw)
        requests={v['request'] for v in stored.get('retained',{}).values()}
        for job,result in store.db.execute(
                "SELECT job,result FROM stage_tasks WHERE plan=? AND state='completed'",(pid,)):
            match=store.db.execute("""SELECT c.request FROM pipeline_checks c JOIN requests r ON r.id=c.request
                    WHERE r.job=? AND c.stage='audit' AND c.data=? AND r.receipt IS NOT NULL""",(job,result)).fetchone()
            if not match:
                raise Conflict('首查缺少已保存的交付回執')
            requests.add(match[0])
        if not requests:
            raise Conflict('首查沒有已保存的交付回執')
        for rid in requests:
            row=store.db.execute("""SELECT r.receipt,r.snapshot,c.data FROM requests r
                JOIN pipeline_checks c ON c.request=r.id WHERE r.id=? AND c.stage='audit'""",(rid,)).fetchone()
            proof=json.loads(row[0] or '{}') if row else {}
            if not proof.get('saved') or proof.get('check_id')!=rid:
                raise Conflict('首查回執不完整，不能縮小複查範圍')
            packet=json.loads(row[1])
            if review_transport.enabled(packet) and not review_transport.complete(store,rid,packet):
                raise Conflict('首查尚有必讀頁，未放行選擇性複查')
            for v in stored.get('retained',{}).values():
                if v['request']==rid and v['decision'] not in json.loads(row[2])['decisions']:
                    raise Conflict('沿用的首查回執與原始判定不符')
        return pid
    # Derived / old results may have independent approvals but no complete
    # matching receipt set. A full second pass is still allowed.
    return None


def _prior_waivers(store, book, chapter, previous, excluded):
    """Host-only. Read the latest *applied*, same-version waivers outside this selection.

    A recheck plan can be frozen before the corresponding draft is applied.
    Require both the historical exemption and a matching current text, and
    never put other units in the dispatch population or allow writes to them.
    """
    from planning_inputs import BookInputs
    candidates = {key[5:] for (key,_),item in previous.items()
                  if key.startswith('unit:') and item.get('bucket')=='skipped'} - excluded
    if not candidates:
        return
    grants = {}
    inputs = BookInputs(store,book).chapter(chapter)
    for pos,(uid,unit) in enumerate(inputs.units.items(),1):
        text,source=inputs.texts[uid],unit['source_sha256']
        if uid not in candidates or text is None:
            continue
        key = 'unit:'+uid
        version = check_targets.version('recheck',key,text,source)
        item = previous.get((key,version),{})
        if item.get('bucket')!='skipped':
            continue
        source_run = item['run']
        if source_run not in grants:
            saved = store.db.execute("""SELECT json_extract(c.result,'$.obligations.not_required.recheck')
                FROM pipeline_chapters c JOIN book_pipelines b ON b.id=c.run
                WHERE c.run=? AND c.chapter=? AND b.book=?""",(source_run,chapter,book)).fetchone()
            grants[source_run] = json.loads(saved[0]) if saved and saved[0] else {}
        waiver = grants[source_run].get(uid)
        if not waiver or waiver != {k:v for k,v in item.items() if k!='run'}:
            continue
        state = inputs.status(uid)['state']
        yield uid, dict(version=version,zone=item.get('zone'),kind=item.get('kind'),
                        source_run=source_run,position=pos,outside=True), state in ('finalized','stale')


def select(store, run, chapter, review, snapshot, policy, audit, retained, *, compare_only=False):
    """Compute once, before splitting windows. This structure is never part of a prompt."""
    import term_forms
    spec=dict(percent=20,extra={}) if compare_only else policy['sampling']
    raw=store.db.execute('SELECT snapshot,data FROM chapter_reviews WHERE id=? AND book=?',
                         (review,run['book'])).fetchone()
    if not raw:
        raise Conflict('缺少長篇理解的原始回執')
    original,data=map(json.loads,raw)
    if compare_only:
        # This diagnostic never grants an exemption and cannot change the task set.
        verified={v['id']:v for v in audit.get('decisions',[])}
        if any(i['id'] not in verified for i in snapshot['check_items']):return None
        receipt=None
    else:
        verified=_first_pass(store,run,chapter,review,snapshot,audit,original,data)
        receipt=_durable(store,run,chapter,review,audit)
    drafts=chapter_review.units(original)
    units=chapter_review.units(snapshot)
    previous=_earlier(store,run['book'],chapter,run['id'])
    index=snapshot.get('_scene_index',{})
    flags={r.get('unit_id') for s in (original,snapshot) for r in s.get('automatic_flags',())}
    people={m.get('unit_id') for m in snapshot.get('person_context',{}).get('mentions',())}
    # A legacy graph claim can point to a prose unit even though its proof
    # belongs to a separate graph target. Keep *both* sides in scope.
    cited={e.get('unit_id') for proof in snapshot.get('proofs',{}).values()
           for e in proof.get('support',[])+proof.get('counter',[])}
    concerns={e.get('unit_id') for e in data.get('issues',())}
    concerns.update(k for k in original.get('_machine_evidence',{}))
    terms={s for t in snapshot.get('_glossary',[]) if t.get('kind') in ('人物','術語')
           for s in term_forms.sources(t) if s}
    terms.update(t['source'] for t in snapshot.get('person_context',{}).get('name_forms',[]) if t.get('source'))
    terms.update(value[k] for i in snapshot['check_items'] if i['kind']!='unit'
                 for value in [i['value']] for k in ('canonical_source','source','alias_source')
                 if isinstance(value.get(k),str) and value[k])
    import risk_locations,book_pipeline
    risk_map=risk_locations.dependents(data,snapshot,verified,book_pipeline.items(data['entity_graph']))
    name_map=risk_locations.names(snapshot)
    linked=set(risk_map['affected'])
    uncertain=(None in cited or data.get('context',{}).get('uncertainties') or data.get('analysis_deferred') or
               any(not k.startswith('unit:') and v['verdict']!='approved' for k,v in verified.items()))
    seed=fingerprint([VERSION,run['book'],chapter])[:20]
    entries={}
    groups=defaultdict(list)
    for item in snapshot['check_items']:
        key=item['id']
        prior=verified[key]
        entry=entries[key]=dict(version=item['target_version'],audit=fingerprint(prior),
                                bucket='mandatory',reasons=[])
        reasons=entry['reasons']
        if item['kind']!='unit':
            reasons.append('graph')
            continue
        uid=item['unit_id']
        row=units[uid]
        zone=snapshot.get('_check_zones',{}).get(uid)
        entry.update(zone=zone,kind='dialogue' if QUOTES.search(row['source_text']) else 'narration')
        reasons.extend(_risk(index,row,item,drafts[uid],spec,flags,terms,people,concerns,
                             previous.get((key,item['target_version']),{})))
        if item.get('coverage_cues'):
            reasons.append('translation_coverage')
        if uid in cited and 'evidence' not in reasons:
            reasons.append('evidence')
        if prior['verdict']!='approved':
            reasons.append('first_objection')
        if risk_map['whole'] or None in cited or not zone or None in flags or None in concerns:
            reasons.append('unlocated_risk')
        elif uid in linked:
            reasons.append('located_claim')
            entry['claim_refs']=risk_map['references'][uid]
        if not receipt and not compare_only:
            reasons.append('no_sealed_first_pass')
        if uid in spec.get('extra',{}):
            reasons.append('manual')
            entry['manual_reason']=spec['extra'][uid]
        if key in retained:
            reasons.append('prior_receipt')
        entry['old_required']=bool(uncertain or set(reasons)-{'located_claim'})
        # Compare sentence-level signals without ever waiving a mandatory
        # finding on the strength of a language heuristic.
        entry['comparison']=risk_locations.locate(row,item,name_map,reasons,
            risk_map['positions'].get(uid,()),snapshot['_sources'][uid]['source_sha256'])
        if any(set(hit['mandatory']) & {'name_conflict','speaker_conflict','polarity','quantity'}
               for hit in entry['comparison']['locations']):
            reasons.append('location_guard')
        if compare_only:
            entry['bucket']='full'
        elif not reasons:
            groups[(zone,entry['kind'])].append(key)
    if compare_only:
        report=dict(entries=entries,risk_map=risk_map,population=list(entries),comparison_only=True)
        report['stats']=risk_locations.summary(report)
        return report
    strata=[]
    for (zone,kind),keys in sorted(groups.items()):
        keys.sort(key=lambda key:fingerprint([seed,zone,kind,key,entries[key]['version']]))
        count=len(keys)
        for rank,key in enumerate(keys):
            level=rank*100//count+1
            bucket='sampled' if level<=spec['percent'] else 'skipped'
            entries[key].update(bucket=bucket,rank=rank+1,level=level,
                                reasons=['stratified' if bucket=='sampled' else 'not_selected'])
        strata.append(dict(zone=zone,kind=kind,ordered=keys,count=count))
    # No text and no new write permission for items outside this pass.
    reused=original.get('_reused_units',{})
    carried={k:{field:v['waiver'].get(field) for field in ('version','zone','kind')}
             for k,v in reused.items() if v.get('waiver')}
    protected=[k for k,v in reused.items() if v.get('completion_basis')=='human_verified']
    positions={}
    scope=json.loads(run['config']).get('unit_scope',{}).get(str(chapter))
    if scope:
        # Waiting and partial units are still part of the user's selection,
        # even when they are excluded from the model's writable units.
        selected=set(scope['units'])|set(units)|set(reused)
        positions={k:i for i,(k,) in enumerate(store.db.execute(
            """SELECT id FROM units WHERE book=? AND chapter=?
               AND id NOT IN (SELECT member FROM unit_groups) ORDER BY ordinal""",
            (run['book'],chapter)),1) if k in selected}
        for uid,entry,locked in _prior_waivers(store,run['book'],chapter,previous,selected):
            positions[uid]=entry['position']
            if locked:
                protected.append(uid)
            else:
                carried[uid]=entry
    outside=linked-set(units)
    risk_map['outside_pending']=sorted(outside-set(protected)-set(carried))
    due={k:dict(carried.get(k,{}),triggers=risk_map['references'][k],outside=True)
         for k in sorted(outside) if k not in protected and k in carried}
    return dict(version=VERSION,seed=seed,percent=spec['percent'],total=len(entries),
                chapter_positions=positions,risk_map=risk_map,
                carried=carried,protected=protected,follow_up=due,notices=sorted(outside.intersection(protected)),
                population=list(entries),entries=entries,strata=strata,audit_plan=receipt,
                first_pass=fingerprint(audit),events=[])


def promote(coverage,decisions):
    """Append failures in waves. Original ranks remain frozen, including after a restart."""
    entries=coverage['entries']
    known={key for e in coverage['events'] for key in e['triggers']}
    bad=[d for d in decisions if d['verdict']!='approved']
    fresh=[v['id'] for v in bad if v['id'] not in known]
    if not fresh:
        return []
    routes=coverage.get('risk_map',{}).get('graph_routes',{})
    localized={d['id']:routes[d['id']] for d in bad if d['id'] in routes
               and routes[d['id']]['scope']!='chapter' and not d.get('needed_source_ids')}
    direct={uid for route in localized.values() for uid in route['units']}
    broad=[d for d in bad if d['id'] not in localized]
    zones={entries[d['id']].get('zone') for d in broad}
    kinds={entries[d['id']].get('kind') for d in broad}
    whole=(None in zones or len(broad)>=2 or len(zones)>1
           or any(d.get('needed_source_ids') or d['verdict']=='uncertain' for d in broad))
    added=[]
    for key,entry in entries.items():
        if entry['bucket']!='skipped':
            continue
        reasons=[]
        if key.startswith('unit:') and key[5:] in direct:
            reasons.append('located_claim')
        if entry.get('zone') in zones:
            reasons.append('same_scene')
        if entry.get('kind') in kinds:
            reasons.append('same_kind')
        if whole:
            reasons.append('full_expansion')
        if reasons:
            entry['bucket']='expanded'
            entry['reasons'].extend(reasons)
            added.append(key)
    # Never re-dispatch already applied work within the current plan. If
    # scene identities no longer line up, defer the entire waived cohort.
    affected=[]
    for uid,previous in coverage.get('carried',{}).items():
        if uid in coverage['follow_up']:
            continue
        if (whole or uid in direct or previous.get('zone') in zones or previous.get('kind') in kinds
                or (broad and previous.get('zone') not in {v.get('zone') for v in entries.values()})):
            coverage['follow_up'][uid]=dict(previous,triggers=fresh)
            affected.append(uid)
    coverage['notices']=[uid for uid in coverage.get('protected',()) if broad or uid in direct or uid in coverage.get('notices',())]
    increase=sum(entries[k].get('comparison',{}).get('source_chars',0) for k in added)
    coverage['events'].append(dict(triggers=fresh,full=whole,added=added,follow_up=affected,
                                   **({'additional_chars':increase,'scoped':bool(localized and not broad)} if 'risk_map' in coverage else {})))
    return added


def summary(coverage,decisions):
    by_id={d['id']:d['verdict'] for d in decisions}
    totals=dict(mandatory=0,sampled=0,expanded=0,skipped=0,passed=0,failed=0,pending=0)
    for key,item in coverage['entries'].items():
        if not key.startswith('unit:'):
            continue
        b=item['bucket']
        totals[b]+=1
        if b!='skipped':
            totals['pending' if key not in by_id else 'passed' if by_id[key]=='approved' else 'failed']+=1
    totals['total']=sum(totals[k] for k in ('mandatory','sampled','expanded','skipped'))
    totals['required']=totals['total']-totals['skipped']
    totals['graph']=coverage['total']-totals['total']
    totals['recheck_due']=len(coverage.get('follow_up',{}))
    totals['outside_due']=sum(bool(v.get('outside')) for v in coverage.get('follow_up',{}).values())
    totals['protected_notices']=len(coverage.get('notices',[]))
    if 'risk_map' in coverage:
        from risk_locations import summary as locations
        totals['location_stats']=locations(coverage)
    return totals


def waived(policy, item, uid):
    return bool(active(policy) and item and item.get('bucket')=='skipped'
                and uid not in policy['sampling'].get('extra',{})
                and 1<=item.get('level',0)<=100 and item['level']>policy['sampling']['percent'])


def validate(store,row,policy,*,reuse=False):
    """Project waivers from the durable plan only, never from user or provider input."""
    if not active(policy) or not row['recheck']:
        return {}
    result=json.loads(row['recheck'])
    proof=result.get('coverage',{})
    if proof.get('version')!=VERSION or not proof.get('audit_plan'):
        return {}
    audit=json.loads(row['audit'] or '{}')
    def invalid():
        if reuse:
            return {}
        raise Conflict('複查清單與首查回執不相符，未採用')
    if proof['first_pass']!=fingerprint(audit):
        return invalid()
    import stage_windows
    saved=store.db.execute("""SELECT id,data FROM stage_window_plans WHERE run=? AND chapter=?
        AND stage='recheck' AND review=? ORDER BY rowid DESC LIMIT 1""",
        (row['run'],row['chapter'],row['review'])).fetchone()
    if not saved or json.loads(saved[1]).get('coverage')!=proof:
        return invalid()
    try:
        from input_integrity import InputBlocked
        run=store.db.execute('SELECT book FROM book_pipelines WHERE id=?',(row['run'],)).fetchone()
        if (not run or stage_windows.merged(store,saved[0])!=result or
                not _durable(store,run,row['chapter'],row['review'],audit,expected=proof['audit_plan'])):
            return invalid()
    except (InputBlocked,TypeError,KeyError,ValueError,Conflict):
        return invalid()
    first={d['id']:d for d in audit['decisions']}
    latest=_earlier(store,run['book'],row['chapter'],'') if reuse else {}
    waived_units={}
    for key,item in proof['entries'].items():
        if not key.startswith('unit:') or item['bucket']!='skipped':
            continue
        uid=key[5:]
        vote=first.get(key)
        if not vote or vote['verdict']!='approved' or item['audit']!=fingerprint(vote):
            return invalid()
        newer=latest.get((key,item['version']))
        if newer and newer['run']!=row['run']:
            continue
        if waived(policy,item,uid):
            waived_units[uid]=item
        elif not reuse:
            return invalid()
    return waived_units


def eligibility(waivers,uid,text,source,checks):
    item=waivers.get(uid)
    vote=checks.get('audit')
    if (not item or not vote or 'recheck' in checks or item['audit']!=fingerprint(vote)
            or item['version']!=check_targets.version('recheck','unit:'+uid,text,source)):
        return None
    return item


def attach(result,row,policy):
    """Distinguish policy exclusions from actual votes, including later reuse."""
    raw=row.get('recheck')
    second=json.loads(raw) if isinstance(raw,str) else raw or {}
    ledger=second.get('coverage')
    exemptions={uid:item['waiver'] for uid,item in result.get('reuse_provenance',{}).items()
                if item.get('waiver') and policy.get('recheck')}
    if ledger:
        result['selection']=summary(ledger,second['decisions'])
        for uid,entry in ledger.get('follow_up',{}).items():
            if entry.get('outside'):
                source=ledger.get('carried',{}).get(uid)
                if (uid in result['obligations']['targets'] or not source or not source.get('source_run')
                        or source!={k:v for k,v in entry.items() if k!='triggers'}):
                    raise Conflict('範圍外補查缺少對應的歷史免查依據')
                # Stored in selection.follow_up, never counted as a vote or a
                # pending edit in the current selection.
                continue
            if uid not in exemptions:
                raise Conflict('受擴查影響的沿用清單已變更')
            del exemptions[uid]
            if uid not in result['pending_units']:
                result['pending_units'].append(uid)
            result.setdefault('unit_outcomes',{})[uid]={'can_apply':False,'reason':'recheck_due'}
        result['selection']['carried_skipped']=len(exemptions)
        result['obligations']['selection']=dict(version=ledger['version'],seed=ledger['seed'],
                percent=ledger['percent'],population=ledger['population'],events=ledger['events'],
                follow_up=ledger.get('follow_up',{}),notices=ledger.get('notices',[]))
        for key,entry in ledger['entries'].items():
            if key.startswith('unit:') and entry['bucket']=='skipped':
                exemptions[key[5:]]=entry
    if exemptions:
        result['obligations']['not_required']={'recheck':exemptions}
        result['skipped_rechecks']=len(exemptions)
    return exemptions
