"""One preparation contract, used by preview and both execution entrances."""
import analysis_windows,chapter_review,understanding,person_context,memory_context
from review_context import digest
from store import Conflict

def prepare(store,bid,chapters,config,reused=None,lookup_limit=60000):
    only=set(config['_only_units']) if '_only_units' in config else None
    snap=chapter_review.prepare(store,bid,chapters,understanding.MAX_CHARS,store.terms(bid),
                                mode='combined',lookup_limit=lookup_limit,for_windows=True,only=only)
    if config.get('language'):snap['source_language']=config['language']
    if reused:
        import review_reuse
        snap=review_reuse.scope(snap,reused)
    if not chapter_review.units(snap):raise Conflict('所選內容已人工定案，不需重新呼叫模型')
    import hierarchy_context
    hierarchy_context.attach(store,bid,snap,'understand',config)
    memory_context.attach(store,bid,snap)
    # Resolve grants before projecting temporary spellings. The window
    # projection repeats the same check on the text that it actually owns.
    import reference_examples,analysis_forms
    analysis_forms.prepare(store,bid,snap,config)
    person_context.attach(store,bid,snap,'understand')
    import volume_plan
    import scene_analysis
    scene_analysis.prepare(store,snap)
    reference_examples.prepare_analysis(store,bid,snap,config)
    volume_plan.enable(store,bid,snap)
    return snap

def preview(snapshot,config,*,resume=None):
    packets=resume['packets'] if resume else analysis_windows.plan(snapshot,config)
    saved=resume['saved'] if resume else {}
    import book_pipeline,scene_analysis,analysis_forms
    return {'preview_revision':digest([snapshot,book_pipeline.safe_config(config)]),
        'retained_windows':len(saved),'source_windows':len(packets),'needs_synthesis':len(packets)>1 or any(p.get('_analysis_fragment') for p in packets),
        'units':len(chapter_review.units(snapshot)),
        'scene_count':len({(s['chapter'],s['scene']) for s in scene_analysis.describe(snapshot)}),
        'local_retry':bool(snapshot.get('_reused_units')),
        'windows':[{'retained':i in saved,'units':list(chapter_review.units(p)),
                    'scenes':scene_analysis.describe(p),
                    'examples':len(p.get('prior_examples',{}).get('items',[])),
                    'series_forms':len(p.get('approved_series_forms',{}).get('items',[])),
                    'unlinked_addresses':analysis_forms.unlinked_addresses(p),
                    'memory':{k:p.get('machine_context_coverage',{}).get(k,0) for k in
                              ('included_bytes','unshared_bytes','omitted_groups','prior_candidates','included_chapters')},
                    'confirmed':len(p.get('human_checked_context',{}).get('items',[])),
                    'readonly':sum(len(c['units']) for c in p.get('readonly_context',[])),
                    'source_chars':sum(len(p['_sources'][key]['text']) for key in chapter_review.units(p)),
                    **({'ranges':p['_analysis_fragment']} if p.get('_analysis_fragment') else {})} for i,p in enumerate(packets)],
        'note':'來源窗口按目前初稿規劃；整合與截斷後接續次數依模型輸出決定，不是固定呼叫總數。'}

def read_only_preview(store,bid,chapters,config,reused=None,lookup_limit=60000,*,resume_analysis=False):
    # Preparation pins derived artifacts for real requests. A preview must not
    # create durable versions or catalogs merely because a dropdown changed.
    store.db.execute('SAVEPOINT analysis_preview')
    try:
        import analysis_resume
        snap=prepare(store,bid,chapters,config,reused,lookup_limit)
        resume=analysis_resume.previous(store,chapters[0],snap,config) if resume_analysis and len(chapters)==1 else None
        return preview(snap,config,resume=resume)
    finally:
        store.db.execute('ROLLBACK TO analysis_preview')
        store.db.execute('RELEASE analysis_preview')
