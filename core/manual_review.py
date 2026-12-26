"""Human attention is independent of model receipts and of the selected revision."""
import json
import time
from store import Conflict,dumps,uid
import chapter_labels
import workflow_policy


def every(policy):
    return (policy.get('review_mode')=='human' and policy.get('adoption')=='manual'
            and policy.get('manual_scope')=='all_units')


def decision(store,unit):
    row=store.db.execute("""SELECT id,action FROM human_decisions WHERE book=? AND issue=?
                         ORDER BY created DESC,rowid DESC LIMIT 1""",(unit['book'],'attention:'+unit['id'])).fetchone()
    return dict(row) if row and row['action'] in ('hold','reject') else None


def save(store,key,body,*,release_over_draft=False):
    import book_pipeline,review_state,finalization
    action=body.get('action')
    title={'hold':'保留待判','reject':'駁回建議並保留現稿','release':'解除保留'}
    note=body.get('note','')
    if action not in title or not isinstance(note,str) or len(note)>2000:
        raise ValueError('請指定人工決定，備註最多 2000 字')
    if action=='reject' and not note.strip():raise ValueError('請留下駁回理由')
    with store.atomic_write():
        unit=store.unit(key)
        book_pipeline.block_manual(store,unit['book'])
        if finalization.status(store,unit)['state']=='finalized':
            raise Conflict('這段已人工定案，保留原稿')
        actual=review_state.projection(store,unit['book'])['_unit_basis'].get(key)
        prev=decision(store,unit)
        if (not actual or not unit['selected'] or body.get('basis')!=actual or
                body.get('previous')!=(prev or {}).get('id') or (not prev and action=='release')):
            raise Conflict('稿件或人工決定已變更，請重新檢視')
        # Only the native whole-unit review can authorize this exception,
        # after checking the decision, draft versions and outstanding work.
        if (not (release_over_draft and action=='release') and
                store.db.execute('SELECT 1 FROM workspace_drafts WHERE unit=?',(key,)).fetchone()):
            raise Conflict('請先保存或捨棄暫存稿')
        item=dict(unit_id=key,title=title[action],chapter=unit['chapter'],selected=unit['selected'],kind='attention')
        store.db.execute('INSERT INTO human_decisions VALUES(?,?,?,?,?,?,?,?)',
                         (uid(),unit['book'],'attention:'+key,actual,action,note,dumps(item),time.time()))
        store.event('review.attention',dict(unit=key,action=action))
        return {'saved':True}


def release_on_confirm(store,unit,basis):
    if decision(store,unit):
        store.db.execute('INSERT INTO human_decisions VALUES(?,?,?,?,?,?,?,?)',
            (uid(),unit['book'],'attention:'+unit['id'],basis,'release','',
             dumps(dict(title='已定案，解除保留',unit_id=unit['id'],chapter=unit['chapter'],kind='attention')),time.time()))


def impact(plan,previous,policy):
    rows=plan['obligations']['rows']
    confirmed={r['unit'] for r in rows if r['reason']=='human_verified'}
    eligible={r['unit'] for r in rows}-confirmed-set(plan['draft_only'])
    waiting=set(plan['waiting']) | set(plan.get('coverage_due',()))
    todo=eligible if every(policy) else set()
    changes=plan.get('repair_changes',[])
    attempts={v['unit'] for v in changes}
    # Only the host may schedule resolution, and only for an actual dispute.
    target=set(plan['targets'])-waiting
    cap=policy['max_repair_rounds']
    extra=sum(x['remaining'] for x in changes)
    if policy['review_mode']=='machine' and workflow_policy.requirements(policy):
        extra+=len(target-attempts)*cap
    reasons=sorted({v['reason'] for v in plan['waiting'].values()})
    if plan.get('coverage_due'):reasons.append('possible_omission')
    return dict(confirmed=len(confirmed),personal=len(todo),new_personal=len(todo) if not every(previous) else 0,
                held=len(waiting),held_reasons=reasons,protected=sum(r['protected'] for r in rows),
                usable=len(plan['reused'])-len(plan.get('coverage_due',())),draft_targets=len(plan['drafts']['translate']),
                check_stages=plan['long_calls'],resolution_upper_bound=extra,
                conditional=bool(extra),pending_apply=sum(bool(v.get('pending_candidate')) for v in plan['reused'].values()))


def queue(store,run):
    """Read the current book view only. Never use stale historical counts as authority."""
    import hierarchy,progress_cache
    from planning_inputs import BookInputs
    policy=workflow_policy.normalize(run['config'].get('workflow'))
    all_units=every(policy)
    holds=store.db.execute("SELECT 1 FROM human_decisions WHERE book=? AND issue LIKE 'attention:%' LIMIT 1",
                           (run['book'],)).fetchone()
    if not all_units and not holds:return
    with progress_cache.snapshot(store):
        stamp=(run['id'],run['state'],all_units,progress_cache.versions(store,run['book']))
        cached=getattr(store,'_personal_queue',None)
        if cached and cached[0]==stamp:
            for row in run['chapters']:
                row['progress'].update(cached[2].get(row['chapter'],{}))
            return cached[1]
        counts={}
        inputs=BookInputs(store,run['book'])
        pending=[]
        count=done=0
        for row in run['chapters']:
            ch=row['chapter']
            state=row.get('result') or {}
            if state.get('local_basis'):continue
            scope=run['config'].get('unit_scope') or {}
            partial=scope.get(str(ch),{}).get('pieces',{})
            ids=hierarchy.chapter_units(store,run['book'],ch,scope)
            data=inputs.chapter(ch)
            held=state.get('waiting_reasons') or {}
            blocked=state.get('products',{}).get('text',{}).get('waiting',{})
            active=[]
            for k in ids:
                if k in partial or k not in data.units:continue
                u=data.units[k]
                manual=inputs.decisions.latest.get('attention:'+k)
                flag=manual['action'] if manual and manual['action'] in ('reject','hold') else None
                if not all_units and not flag:continue
                count+=1
                if data.status(k)['state']=='finalized' and k not in data.drafts:
                    done+=1
                    continue
                reason=held.get(k,{}).get('reason')
                if reason in ('manual_hold','manual_reject','working_copy'):reason=None
                reason=('manual_'+flag if flag else 'working_copy' if k in data.drafts else
                        'claim_dependency' if k in blocked else reason)
                item=dict(unit=k,chapter=ch,ordinal=u['ordinal'],reason=reason,ready=bool(u['selected']),
                          decision=manual['id'] if flag else None)
                pending.append(item);active.append(item)
            counts[ch]=dict(personal_remaining=len(active),personal_blocked=sum(bool(i['reason']) for i in active))
            if all_units:
                historical=set(state.get('pending_units',[]))
                counts[ch]['pending_units']=sum(i['unit'] in historical for i in active)
            row['progress'].update(counts[ch])
        view=dict(all_units=all_units,scope=count,confirmed=done,pending=pending,
                    remaining=len(pending),held=sum(bool(i['reason']) for i in pending))
        store._personal_queue=(stamp,view,counts)
        return view


def stop_reason(store,run,chapter,stage,ids,result):
    policy=workflow_policy.normalize(json.loads(run['config']).get('workflow'))
    if policy['review_mode']!='human':return
    book=run['book'] if 'book' in run.keys() else None
    stops=policy.get('pause_at',[])
    if stage=='translate' and ids and 'draft' in stops:
        return f'{chapter_labels.quoted(store,book,chapter)}初稿已備妥，確認後可繼續長篇理解。'
    if 'names' not in stops:return
    if stage=='translate':
        import name_consistency
        for key in ids:
            u=store.unit(key)
            rev=store.db.execute('SELECT text FROM revisions WHERE id=? AND unit=?',(u['selected'],key)).fetchone()
            if rev and name_consistency.check(store,u,rev[0]):
                return f'{chapter_labels.quoted(store,book,chapter)}有稱呼衝突，請先檢查名詞對應表。'
    if stage=='understand' and result:
        saved=store.db.execute('SELECT data FROM chapter_reviews WHERE id=?',(result,)).fetchone()
        if not saved:return
        data=json.loads(saved[0])
        if any(v.get('kind') in ('name','identity','term','alias') or v.get('type') in ('name','identity','term','alias')
               for v in data.get('issues',[])) or any(v.get('unresolved') for v in data.get('text_dependencies',[])):
            return f'{chapter_labels.quoted(store,book,chapter)}有待釐清的身分或稱呼，確認後再核對。'
