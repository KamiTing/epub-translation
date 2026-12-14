"""Derive a new execution view from saved analysis without mutating its history."""
import copy,json,time
import chapter_review,review_reuse,understanding
from store import Conflict,dumps,uid


def derive(store,row,targets,reused,*,inputs=None):
    snap=json.loads(row['snapshot']);data=json.loads(row['data'])
    import glossary_dependencies
    if not glossary_dependencies.matches(snap,store.terms(snap['_book'])):raise Conflict('本次範圍使用的詞庫已變更')
    for id,source in snap['_sources'].items():
        if store.unit(id)['source_sha256']!=source['source_sha256']:raise Conflict('原文上下文已變更')
    old_units=chapter_review.units(snap)
    if not set(targets)<=old_units.keys():raise Conflict('分析未涵蓋本次範圍')
    candidates={c['unit_id']:c for c in data['candidates']}
    import machine_resolution,workflow_policy
    by_chapter={}
    for id,draft in old_units.items():
        current=inputs.units[id] if inputs and id in inputs.units else store.unit(id)
        selected=store.db.execute('SELECT text FROM revisions WHERE id=?',(current['selected'],)).fetchone()
        if not selected or store.db.execute('SELECT 1 FROM workspace_drafts WHERE unit=?',(id,)).fetchone():raise Conflict('存在未保存稿或缺稿')
        # Only original analysis input or its exact proposed output is eligible.
        cid=current['chapter']
        if cid not in by_chapter:
            by_chapter[cid]=machine_resolution.evidence(store,current['book'],cid,
                workflow_policy.normalize({'audit':False,'recheck':False}),inputs=inputs)
        machine=by_chapter[cid]
        if selected['text'] not in (draft['editable_translation'],candidates.get(id,{}).get('text')) and id not in machine:raise Conflict('分析以外的改稿')
        if id in machine:
            snap.setdefault('_machine_evidence',{})[id]=machine[id]
            candidates.pop(id,None)
        draft.update(revision=current['selected'],version=current['version'],editable_translation=selected['text'],translation=understanding.plain(dict(current,source_text=selected['text'])))
    # Previously readonly context must still be valid; never silently replace it.
    review_reuse.verify(store,{'_reused_units':snap.get('_reused_units',{})})
    data['candidates']=[c for c in data['candidates'] if c['unit_id'] in targets and c['unit_id'] in candidates and c['text']!=old_units[c['unit_id']]['editable_translation']]
    data['issues']=[i for i in data.get('issues',[]) if i['unit_id'] in targets]
    snap=review_reuse.scope(snap,reused)
    snap['_derived_from']=row['review']
    chapter_review.verify(store,snap)
    return {'snapshot':snap,'data':data,'from_review':row['review']}


def materialize(store,artifact):
    """Called only in the execution transaction; preview is read-only."""
    chapter_review.verify(store,artifact['snapshot'])
    original=store.db.execute('SELECT * FROM chapter_reviews WHERE id=?',(artifact['from_review'],)).fetchone()
    id=uid()
    store.db.execute('INSERT INTO chapter_reviews VALUES(?,?,?,?,?,?,?)',(id,original['book'],None,dumps(artifact['snapshot']),dumps(artifact['data']),original['analysis'],time.time()))
    if artifact['data'].get('fact_graph'):
        import fact_memory
        fact_memory.save(store,id,original['book'],artifact['data']['fact_graph'])
        previous=fact_memory.active(store,artifact['from_review'])
        if previous:fact_memory.activate(store,id,{c['id'] for c in previous['claims']})
        import name_rules
        name_rules.clone(store,artifact['from_review'],id)
    targets={c['unit_id'] for c in artifact['data']['candidates']}
    links=artifact['snapshot'].get('_unit_origins') or [
        dict(review=original['id'],units=chapter_review.units(artifact['snapshot']))]
    for link in links:
        keys=set(link['units']) & chapter_review.units(artifact['snapshot']).keys()
        for finding in store.rows('SELECT * FROM review_findings WHERE review=?',(link['review'],)):
            if finding['unit'] not in keys:continue
            if finding['candidate'] and finding['unit'] not in targets:continue
            store.db.execute('INSERT INTO review_findings VALUES(?,?,?,?,?,?,?)',(uid(),id,finding['unit'],finding['data'],finding['state'],finding['version'],finding['candidate']))
    return id


def has_receipt(store,review_id):
    seen=set()
    while review_id and review_id not in seen:
        seen.add(review_id)
        row=store.db.execute('SELECT request,snapshot FROM chapter_reviews WHERE id=?',(review_id,)).fetchone()
        if not row:return False
        if row['request']:
            return bool(store.db.execute('SELECT 1 FROM requests WHERE id=? AND receipt IS NOT NULL',(row['request'],)).fetchone())
        review_id=json.loads(row['snapshot']).get('_derived_from')
    return False


def checks_for_target(store,row,stage,snapshot,data,*,audit=None,machine=None):
    """Normalize legacy checks from their request, and reject a different target."""
    from reuse_evidence import fingerprint
    if not row[stage]:return None
    import book_pipeline,check_targets
    checks=json.loads(row[stage]);drafts=chapter_review.units(snapshot)
    graph=book_pipeline.items(data['entity_graph'])
    valid=check_targets.graph_verdicts(graph,checks,stage)
    prior={d['id']:d for d in json.loads(audit or '{}').get('decisions',[])} if stage=='recheck' else {}
    if any(d['id'] not in valid for d in checks['decisions'] if not d['id'].startswith('unit:')):return None
    candidates={c['unit_id']:c['text'] for c in data['candidates']}
    request=store.db.execute('''SELECT r.snapshot FROM pipeline_checks c JOIN requests r ON r.id=c.request
        WHERE c.run=? AND c.chapter=? AND c.stage=? AND c.data=? ORDER BY c.created DESC,c.rowid DESC LIMIT 1''',
        (row['run'],row['chapter'],stage,row[stage])).fetchone()
    old=chapter_review.units(json.loads(request['snapshot'])) if request else {}
    by_id={d['id']:d for d in checks['decisions']}
    for id,draft in drafts.items():
        # A separately verified repair has its own evidence, checked against
        # the requested policy and the selected source/revision. Keep the
        # original adverse decisions as history, not approval of the repair.
        if (machine and id in machine and id not in candidates and
                snapshot.get('_machine_evidence',{}).get(id,{}).get('machine_evidence')==machine[id]['machine_evidence']):
            continue
        decision=by_id.get('unit:'+id)
        if not decision:return None
        if 'target_hash' not in decision:
            text=old.get(id,{}).get('proposed_translation')
            if text is None:return None
            decision['target_hash']=fingerprint(text)
        target=candidates.get(id,draft['editable_translation'])
        if stage=='recheck' and (store.unit(id)['locked'] or prior.get('unit:'+id,{}).get('verdict','approved')!='approved'):
            target=draft['editable_translation']
        if not check_targets.matches(decision,stage,'unit:'+id,target,snapshot['_sources'][id]['source_sha256']):return None
    # Only complete explicit decisions reached here. Never copy a previous
    # run's sampling waiver to a different review or reduced scope.
    checks.pop('coverage',None)
    checks['decisions']=[d for d in checks['decisions'] if not d['id'].startswith('unit:') or d['id'][5:] in drafts]
    return dumps(checks)
