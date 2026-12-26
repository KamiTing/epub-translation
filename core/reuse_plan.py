"""One read-only chapter plan shared by preview and execution."""
import json
import hierarchy,work_obligations
import paragraph_drafts
import chapter_review,review_reuse,translation_plan,workflow_policy,checkpoint_artifacts
from store import Conflict,dumps

def draft_actions(store, inputs, spec, drafts, blocks):
    """Separate paragraph replacement from filling a gap in the same unit."""
    result = {k: {} for k in ('new','redo','reuse','protected')}
    pieces = spec.get('pieces', {})
    for group, keys in drafts.items():
        for key in keys:
            unit = inputs.units[key]
            selected = pieces.get(key) or [paragraph_drafts.block_id(p) for p in unit.get('parts') or [unit]]
            if group != 'translate':
                result[group][key] = selected
                continue
            saved = paragraph_drafts.current(store, unit)
            pending = set(blocks.get(key, selected))
            for block in selected:
                action = ('reuse' if block not in pending else
                          'redo' if unit['selected'] or block in saved else 'new')
                result[action].setdefault(key, []).append(block)
    return result


def drafting(store,book,chapter,profiles,run=None,*,waiting=None,inputs=None):
    scope=profiles.get('unit_scope',{})
    ids=hierarchy.chapter_units(store,book,chapter,scope)
    config=profiles['translation']
    if inputs is None:
        from planning_inputs import BookInputs
        inputs=BookInputs(store,book).chapter(chapter)
    if waiting is None:waiting,_=work_obligations.partition(store,book,chapter,ids,inputs=inputs)
    drafts=translation_plan.plan(store,work_obligations.allowed(ids,waiting),config,run,inputs=inputs)
    drafts['protected'].extend(k for k in ids if k in waiting)
    spec=scope.get(str(chapter),{})
    blocks=paragraph_drafts.plan(store,drafts['translate'],spec,translation_plan.policy(config),run)
    for unit,remaining in list(blocks.items()):
        if not remaining:
            drafts['translate'].remove(unit)
            drafts['reuse'].append(unit)
            del blocks[unit]
    return ids,drafts,blocks


def build(store,run,chapter,*,book_inputs=None):
    """Read-only plan. Model targets and local manual work are disjoint."""
    import progress_cache
    from planning_inputs import BookInputs
    with progress_cache.snapshot(store):
        shared = book_inputs or BookInputs(store,run['book'])
        return _build(store,run,chapter,shared.chapter(chapter))


def _build(store,run,chapter,inputs):
    profiles=json.loads(run['config'])
    workflow=workflow_policy.normalize(profiles.get('workflow'))
    all_ids,waiting,settled=work_obligations.scope(store,run,chapter,inputs=inputs)
    _,drafts,blocks=drafting(store,run['book'],chapter,profiles,run.get('id'),waiting=waiting,inputs=inputs)
    spec=profiles.get('unit_scope',{}).get(str(chapter),{})
    partial=set(spec.get('pieces',{}))
    ids=[k for k in all_ids if k not in waiting and k not in partial]
    import chapter_routes
    policy=translation_plan.policy(profiles['translation'])
    local=chapter_routes.local(profiles,chapter)
    limited=bool(spec or waiting)
    if local or not ids:
        plan=dict(chapter=chapter,policy=policy,drafts=drafts,reused=settled,targets=drafts['translate'],
                  next_stage='translate' if drafts['translate'] else 'done',long_calls=0,
                  auto_resolution_possible=False,checkpoint=None)
    else:
        approved={} if settled.keys()>=set(ids) else review_reuse.prepare(store,run,chapter,inputs=inputs)
        approved.update(settled)
        reused={k:approved[k] for k in ids if k in approved}
        targets=[key for key in ids if key not in reused]
        requirements=workflow_policy.requirements(workflow)
        plan=dict(chapter=chapter,policy=policy,drafts=drafts,reused=reused,targets=targets,
                  next_stage='understand' if targets else 'done',
                  long_calls=1+len(requirements) if targets else 0,
                  auto_resolution_possible=bool(targets and workflow['review_mode']=='machine' and requirements),
                  checkpoint=None)
        if policy=='reuse' and targets and not drafts['translate'] and not any(e.get('pending_candidate') for e in reused.values()):
            _checkpoint(store,run,chapter,plan,workflow,ids,limited,inputs)
        if policy=='reuse' and targets and not plan['checkpoint']:
            import scope_checkpoint
            scope_checkpoint.find(store,run,chapter,plan,ids)
    plan.update(draft_only=sorted(partial),limited=limited,local=local,blocks=blocks,
                draft_actions=draft_actions(store,inputs,spec,drafts,blocks),
                waiting=waiting,awaiting_confirmation=[k for k in all_ids if k in waiting])
    plan['personal_due']=[k for k,v in plan['reused'].items() if v.get('personal_required')]
    plan['coverage_due']=[k for k,v in plan['reused'].items() if v.get('coverage_hold')]
    if (waiting or plan['coverage_due'] or plan['personal_due']) and plan['next_stage']=='done' and not drafts['translate']:
        plan['next_stage']='await_human'
    plan['obligations']=work_obligations.plan_rows(store,plan,all_ids,workflow,inputs=inputs)
    return plan


def _checkpoint(store,run,chapter,plan,workflow,ids,spec,inputs):
    targets,reused=plan['targets'],plan['reused']
    # Reuse completed analysis/audit even after cancelling and creating a new run.
    # A failed quality check is not treated as a successful checkpoint.
    rows=store.rows('''SELECT p.*,r.snapshot,r.data FROM pipeline_chapters p JOIN book_pipelines b ON b.id=p.run
        JOIN chapter_reviews r ON r.id=p.review WHERE b.book=? AND p.chapter=? AND p.run!=?
        ORDER BY b.created DESC,b.rowid DESC''',(run['book'],chapter,run['id']))
    for row in rows:
        snap=json.loads(row['snapshot'])
        # A zero-call pass retains a link to the original review only.
        # Walk through it to locate the original checks for newly owed work.
        if not row['audit'] and not row['recheck'] and row['result']:
            finished=json.loads(row['result'])
            if finished.get('reuse_provenance') and set(chapter_review.units(snap))<=set(finished.get('reused_units',[])):
                continue
        # Never derive a local retry from a review containing other prose.
        overlap=set(chapter_review.units(snap)) & set(targets)
        if not overlap:continue
        if (spec or snap.get('_limited_scope')) and set(snap.get('_limited_scope',[]))!=set(ids):return
        if overlap!=set(targets):return
        if any(store.db.execute('SELECT 1 FROM workspace_drafts WHERE unit=?',(id,)).fetchone() for id in ids):continue
        if not checkpoint_artifacts.has_receipt(store,row['review']):continue
        import reference_examples
        if not reference_examples.current_review(store,run['book'],row['review'],snapshot=snap):break
        import receipt_scope
        if overlap & receipt_scope.invalid_units(store,run['book'],row['review'],snap,json.loads(row['result'] or '{}')):
            return
        artifact=None
        import machine_resolution
        machine=machine_resolution.evidence(store,run['book'],chapter,workflow,inputs=inputs)
        try:
            chapter_review.verify(store,snap)
            old=snap.get('_reused_units',{})
            if (set(chapter_review.units(snap))!=set(targets) or set(old)!=set(reused) or set(targets)&machine.keys()
                    or any(old[k].get('coverage_hold')!=v.get('coverage_hold') for k,v in reused.items())):
                artifact=checkpoint_artifacts.derive(store,row,targets,reused,inputs=inputs)
        except Conflict:
            try:artifact=checkpoint_artifacts.derive(store,row,targets,reused,inputs=inputs)
            except Conflict:return
        # A newer current rejection cannot fall back to an older approval.
        prior=store.db.execute('SELECT config FROM book_pipelines WHERE id=?',(row['run'],)).fetchone()
        previous=workflow_policy.normalize(json.loads(prior['config']).get('workflow'))
        mode_changed=any(previous[k]!=workflow[k] for k in ('review_mode','adoption','manual_scope'))
        negative=any(d['verdict']!='approved' for stage in ('audit','recheck') for d in json.loads(row[stage] or '{}').get('decisions',[]))
        if negative and not (mode_changed or workflow['review_mode']=='machine'):return plan
        effective_snap=artifact['snapshot'] if artifact else snap
        effective_data=artifact['data'] if artifact else json.loads(row['data'])
        # A change of review mode can reuse adverse *evidence*, never
        # a verdict for different text. Recheck can target a retained draft.
        saved={'audit':checkpoint_artifacts.checks_for_target(store,row,'audit',effective_snap,effective_data,machine=machine)}
        saved['recheck']=checkpoint_artifacts.checks_for_target(store,row,'recheck',effective_snap,effective_data,
                audit=saved['audit'] if workflow['audit'] else None,machine=machine)
        next_stage='audit' if workflow['audit'] and not saved['audit'] else 'recheck' if workflow['recheck'] and not saved['recheck'] else 'resolve' if workflow['review_mode']=='machine' and workflow_policy.requirements(workflow) else 'apply'
        plan.update(next_stage=next_stage,long_calls=sum(workflow[stage] and not saved[stage] for stage in ('audit','recheck')),
                    checkpoint={'review':row['review'],**saved,'artifact':artifact})
        break
    return plan

def public(plan):
    return {'chapter':plan['chapter'],'next_stage':plan['next_stage'],'long_calls':plan['long_calls'],'auto_resolution_possible':plan['auto_resolution_possible'],
            'awaiting_confirmation':plan.get('awaiting_confirmation',[]),
            'waiting_reasons':plan['waiting'],'obligations':plan['obligations'],
            'personal_due':len(plan.get('personal_due',())),
            'carried_analysis':sum(len(link['units']) for link in plan.get('carry',[])),
            'draft_only_units':len(plan.get('draft_only',[])),'limited':plan.get('limited',False),
            'draft_actions':plan['draft_actions'],
            'translated_paragraphs':sum(len(parts) for k in ('new','redo') for parts in plan['draft_actions'][k].values()),
            'coverage_due':plan['coverage_due'],
            'processing_units':len(plan['targets']),'reused_units':len(plan['reused'])-len(plan['coverage_due']),
            'human_reused':sum(e.get('completion_basis','').startswith(('human_','reviewed_with_')) for e in plan['reused'].values()),
            'pending_apply':sum(bool(e.get('pending_candidate')) for e in plan['reused'].values()),
            'checkpoint':{k:v for k,v in plan['checkpoint'].items() if k!='artifact'} if plan['checkpoint'] else None,'drafts':plan['drafts']}
