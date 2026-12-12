"""One read-only chapter plan shared by preview and execution."""
import json
import chapter_review,review_reuse,translation_plan,workflow_policy,checkpoint_artifacts
from store import Conflict,dumps

def build(store,run,chapter):
    profiles=json.loads(run['config']);policy=translation_plan.policy(profiles['translation'])
    workflow=workflow_policy.normalize(profiles.get('workflow'));sequence=workflow_policy.stages(workflow)
    ids=[r['id'] for r in store.rows('SELECT id FROM units WHERE book=? AND chapter=? AND id NOT IN (SELECT member FROM unit_groups) ORDER BY ordinal',(run['book'],chapter))]
    drafts=translation_plan.plan(store,ids,profiles['translation'],run.get('id'))
    import chapter_routes
    if chapter_routes.local(profiles,chapter):
        import finalization
        settled=finalization.evidence(store,run['book'],chapter)
        return dict(chapter=chapter,policy=policy,drafts=drafts,reused=settled,targets=drafts['translate'],
                    next_stage='translate' if drafts['translate'] else 'done',long_calls=0,
                    auto_resolution_possible=False,checkpoint=None)
    reused=review_reuse.prepare(store,run,chapter)
    targets=[id for id in ids if id not in reused]
    plan={'chapter':chapter,'policy':policy,'drafts':drafts,'reused':reused,'targets':targets,'next_stage':'understand','long_calls':1+len(workflow_policy.requirements(workflow)) if targets else 0,'auto_resolution_possible':workflow['review_mode']=='machine' and bool(workflow_policy.requirements(workflow)),'checkpoint':None}
    if policy=='reuse':
        import finalization
        stale=[id for id in targets if finalization.status(store,store.unit(id))['state']=='stale']
        if stale:
            plan.update(next_stage='await_human',long_calls=0,awaiting_confirmation=stale)
            return plan
    if drafts['translate']:return plan
    if not targets:plan['next_stage']='done';return plan
    if policy!='reuse' or any(e.get('pending_candidate') for e in reused.values()):return plan
    # Reuse completed analysis/audit even after cancelling and creating a new run.
    # A failed quality check is not treated as a successful checkpoint.
    rows=store.rows('''SELECT p.*,r.snapshot,r.data FROM pipeline_chapters p JOIN book_pipelines b ON b.id=p.run
        JOIN chapter_reviews r ON r.id=p.review WHERE b.book=? AND p.chapter=? AND p.run!=?
        ORDER BY b.created DESC''',(run['book'],chapter,run['id']))
    for row in rows:
        snap=json.loads(row['snapshot'])
        if any(store.db.execute('SELECT 1 FROM workspace_drafts WHERE unit=?',(id,)).fetchone() for id in ids):continue
        if not checkpoint_artifacts.has_receipt(store,row['review']):continue
        artifact=None
        try:
            chapter_review.verify(store,snap)
            import machine_resolution
            machine=machine_resolution.evidence(store,run['book'],chapter,workflow)
            if set(chapter_review.units(snap))!=set(targets) or set(snap.get('_reused_units',{}))!=set(reused) or set(targets)&machine.keys():
                artifact=checkpoint_artifacts.derive(store,row,targets,reused)
        except Conflict:
            try:artifact=checkpoint_artifacts.derive(store,row,targets,reused)
            except Conflict:continue
        # A newer current rejection cannot fall back to an older approval.
        prior=store.db.execute('SELECT config FROM book_pipelines WHERE id=?',(row['run'],)).fetchone()
        previous=workflow_policy.normalize(json.loads(prior['config']).get('workflow'))
        mode_changed=any(previous[k]!=workflow[k] for k in ('review_mode','adoption','manual_scope'))
        negative=any(d['verdict']!='approved' for stage in ('audit','recheck') for d in json.loads(row[stage] or '{}').get('decisions',[]))
        if negative and not (mode_changed or workflow['review_mode']=='machine'):return plan
        effective_snap=artifact['snapshot'] if artifact else snap
        effective_data=artifact['data'] if artifact else json.loads(row['data'])
        saved={stage:checkpoint_artifacts.checks_for_target(store,row,stage,effective_snap,effective_data) for stage in ('audit','recheck')}
        if mode_changed or workflow['review_mode']=='machine':
            # Rejections are evidence for resolution, not a reason to repeat analysis.
            for stage in ('audit','recheck'):
                if row[stage] and previous[stage]:saved[stage]=row[stage]
        next_stage='audit' if workflow['audit'] and not saved['audit'] else 'recheck' if workflow['recheck'] and not saved['recheck'] else 'resolve' if workflow['review_mode']=='machine' and workflow_policy.requirements(workflow) else 'apply'
        plan.update(next_stage=next_stage,long_calls=sum(workflow[stage] and not saved[stage] for stage in ('audit','recheck')),
                    checkpoint={'review':row['review'],**saved,'artifact':artifact})
        break
    return plan

def public(plan):
    return {'chapter':plan['chapter'],'next_stage':plan['next_stage'],'long_calls':plan['long_calls'],'auto_resolution_possible':plan['auto_resolution_possible'],
            'awaiting_confirmation':plan.get('awaiting_confirmation',[]),
            'processing_units':len(plan['targets']),'reused_units':len(plan['reused']),
            'human_reused':sum(e.get('completion_basis','').startswith(('human_','reviewed_with_')) for e in plan['reused'].values()),
            'pending_apply':sum(bool(e.get('pending_candidate')) for e in plan['reused'].values()),
            'checkpoint':{k:v for k,v in plan['checkpoint'].items() if k!='artifact'} if plan['checkpoint'] else None,'drafts':plan['drafts']}
