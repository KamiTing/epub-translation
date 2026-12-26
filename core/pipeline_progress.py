"""Display persisted outcomes, never confuse the next stage with an applied result."""
import json

def decoded(value):return json.loads(value) if isinstance(value,str) else value or {}

def describe(store,chapter):
    import workflow_policy
    run=store.db.execute('SELECT config FROM book_pipelines WHERE id=?',(chapter.get('run'),)).fetchone()
    policy=workflow_policy.normalize(json.loads(run['config']).get('workflow') if run else None)
    checks=[{d['id']:d['verdict'] for d in decoded(chapter.get(s)).get('decisions',[]) if d['id'].startswith('unit:')} for s in ('audit','recheck')]
    ids=set(checks[0])|set(checks[1])
    failed={id for id in ids if any(c.get(id) in ('rejected','uncertain') for c in checks)}
    required=[checks[i] for i,s in enumerate(('audit','recheck')) if policy[s]]
    passed={id[5:] for id in ids if required and all(c.get(id)=='approved' for c in required) and id not in failed}
    result=decoded(chapter.get('result'))
    resolved={id for id,v in result.get('unit_outcomes',{}).items() if v.get('reason')=='machine_resolved' and v.get('can_apply')}
    failed={id for id in failed if id[5:] not in resolved}
    scope=chapter.get('review_scope') or {}
    out={'review_mode':policy['review_mode'],'machine_warnings':len(result.get('machine_warnings',[])),'check_count':len(required),'adoption':policy['adoption'],'human_reused':sum(v.get('completion_basis') in ('human_verified','reviewed_with_human_dispositions') for v in result.get('reuse_provenance',{}).values()),'applied':len(set(result.get('applied',[]))),
         'reused':len(set(result.get('reused_units',[]))-set(result.get('coverage_holds',{}))) if result else scope.get('reused',0),
         'not_passed':len(failed),'waiting_apply':0,'protected':len(set(result.get('locked',[]))),
         'pending_units':len(set(result.get('pending_units',[]))),
         'awaiting_confirmation':len(result.get('awaiting_confirmation',[])),
         'pending_relationships':len(result.get('pending_relationships',[])),'unchanged_passed':0}
    candidates={r['unit'] for r in store.rows('SELECT unit FROM review_findings WHERE review=? AND candidate IS NOT NULL',(chapter.get('review'),))}
    import chapter_products
    if result.get('products'):
        out['products']=chapter_products.status(result)
        out['pending_relationships']=out['products']['pending']
    out['unchanged_passed']=len(passed-candidates-set(result.get('pending_units',[])))
    import stage_windows
    windows=stage_windows.progress(store,chapter.get('run'),chapter.get('chapter'),chapter.get('stage'))
    if windows:out['windows']=windows
    selection=decoded(chapter.get('recheck')).get('coverage')
    if selection:
        import check_coverage
        out['selection']=check_coverage.summary(selection,decoded(chapter.get('recheck'))['decisions'])
    elif windows and windows.get('selection'):
        out['selection']=windows['selection']
    if result.get('skipped_rechecks'):
        out['skipped_rechecks']=result['skipped_rechecks']
    if chapter.get('stage')=='resolve':
        from resolution_queue import progress
        disputes=progress(store,chapter)
        if disputes:out['graph_resolution']=disputes
    if chapter.get('stage')=='apply' and not result:
        for id in passed&candidates:
            if store.unit(id)['locked'] or store.db.execute('SELECT 1 FROM workspace_drafts WHERE unit=?',(id,)).fetchone():out['protected']+=1
            else:out['waiting_apply']+=1
    return out
