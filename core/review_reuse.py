"""Reuse exact twice-checked revisions; never infer approval from draft existence."""
import json
import chapter_review,epub
from store import dumps,Conflict

def basis(store,id):
    return {k:store.unit(id)[k] for k in ('id','selected','version','source_sha256')}

def _hold(entry, detail, candidate=None):
    # Keep the receipt, never grant a write or claim the text has passed.
    entry.pop('pending_candidate',None)
    entry['coverage_hold']={'detail':detail,'candidate':candidate}


def check_texts(store, entries, guard, *, inputs=None):
    """Check historical candidates and unchanged drafts, including old checkpoints."""
    for key,entry in entries.items():
        if entry['completion_basis']=='human_verified' or entry.get('warning'):
            continue
        held=entry.get('coverage_hold',{})
        candidate=entry.get('pending_candidate') or held.get('candidate')
        if held and candidate:
            continue  # A saved veto is never a grant to select that candidate.
        unit=inputs.units[key] if inputs else store.unit(key)
        if inputs and not candidate:
            text=inputs.texts[key]
        else:
            row=store.db.execute('SELECT text FROM revisions WHERE id=? AND unit=?',
                                 (candidate or unit['selected'],key)).fetchone()
            if not row:raise Conflict('找不到原受驗版本，請重新確認選稿')
            text=row[0]
        detail=guard.block(unit,text,candidate=bool(candidate))
        if detail:_hold(entry,detail,candidate)
        else:entry.pop('coverage_hold',None)


def prepare(store,run,chapter,*,inputs=None):
    if json.loads(run['config'])['translation'].get('draft_policy','reuse')!='reuse':return {}
    from human_reuse import human_evidence
    import workflow_policy
    policy=workflow_policy.normalize(json.loads(run['config']).get('workflow'))
    if inputs is None:
        from planning_inputs import BookInputs
        inputs=BookInputs(store,run['book']).chapter(chapter)
    terms=inputs.book.terms
    reused=human_evidence(store,run['book'],chapter,policy,inputs=inputs)
    if policy['adoption']=='manual' and policy['manual_scope']=='all_units':
        reused={id:e for id,e in reused.items() if e['completion_basis']=='human_verified'}
    import machine_resolution
    selection=run.get('_repair_selection') if isinstance(run,dict) else None
    effective=dict(policy,retry_unresolved=selection['retry']) if selection else policy
    machine=machine_resolution.reusable(store,run['book'],chapter,effective,inputs=inputs)
    if selection:
        machine={k:v for k,v in machine.items() if not (
            k in selection['extend'] and v.get('from_run')==selection['run'] and v.get('warning'))}
    import manual_review
    if manual_review.every(policy):
        # Machine approval can save model work but never a personal reading.
        evidence=machine_resolution.evidence(store,run['book'],chapter,policy,inputs=inputs)
        machine={k:v for k,v in evidence.items() if not v.get('warning')}
    reused=dict(machine,**reused)
    import chapter_products
    waiting=chapter_products.holds(store,dict(run),chapter,inputs,set(inputs.units)-{k for k,v in reused.items() if v.get('completion_basis')=='human_verified'})
    for key in waiting:reused.pop(key,None)
    seen=set(reused)|set(waiting)
    if policy['review_mode']=='human' and policy['adoption']=='manual':
        machine=machine_resolution.evidence(store,run['book'],chapter,policy,inputs=inputs)
        seen.update(id for id,e in machine.items() if policy['manual_scope']=='all_units' or e.get('changed'))
    from reuse_evidence import fingerprint
    rows=store.rows('''SELECT p.*,r.snapshot,r.data FROM pipeline_chapters p
        JOIN book_pipelines b ON b.id=p.run JOIN chapter_reviews r ON r.id=p.review
        WHERE b.book=? AND p.chapter=? AND p.run!=? ORDER BY b.created DESC,b.rowid DESC''',(run['book'],chapter,run['id']))
    for row in rows:
        snap=json.loads(row['snapshot']);data=json.loads(row['data'])
        prior_result=json.loads(row['result'] or '{}')
        if not row['audit'] and not row['recheck'] and prior_result.get('reuse_provenance') and set(chapter_review.units(snap))<=(set(prior_result.get('reused_units',[])) | set(prior_result.get('awaiting_confirmation',[]))):
            # A carried review link is provenance, not a newly executed check.
            # Resolve unit approvals from their original immutable receipts.
            continue
        import glossary_dependencies
        import receipt_scope
        invalid=receipt_scope.invalid_units(store,run['book'],row['review'],snap,prior_result)
        seen.update(invalid)
        candidates={c['unit_id']:c['text'] for c in data['candidates']}
        evidence={}
        for stage in ('audit','recheck'):
            if not row[stage]:continue
            saved=store.db.execute("SELECT r.snapshot FROM pipeline_checks c JOIN requests r ON r.id=c.request WHERE c.run=? AND c.chapter=? AND c.stage=? AND c.data=? ORDER BY c.created DESC,c.rowid DESC LIMIT 1",(row['run'],chapter,stage,row[stage])).fetchone()
            # New checks bind targets themselves; legacy checks need request snapshots.
            checked=chapter_review.units(json.loads(saved['snapshot'])) if saved else {}
            evidence[stage]={}
            for decision in json.loads(row[stage])['decisions']:
                id=decision['id'].removeprefix('unit:')
                target=checked.get(id,{}).get('proposed_translation')
                hash=decision.get('target_hash') or (fingerprint(target) if target is not None else None)
                evidence[stage][id]=dict(decision,target_hash=hash)
        import check_coverage
        waivers=check_coverage.validate(store,row,policy,reuse=True)
        for id,draft in chapter_review.units(snap).items():
            if id in seen:continue
            seen.add(id)
            u=store.unit(id)
            from person_search import matches
            if not matches(store,snap,u) or not glossary_dependencies.matches_unit(snap,terms,id):continue
            if u['source_sha256']!=snap['_sources'][id]['source_sha256']:continue
            if store.db.execute('SELECT 1 FROM workspace_drafts WHERE unit=?',(id,)).fetchone():continue
            text=candidates.get(id,draft['editable_translation'])
            rev=store.db.execute('SELECT text FROM revisions WHERE id=?',(u['selected'],)).fetchone()
            if not rev:continue
            import name_consistency
            if name_consistency.check(store,u,text):continue
            finding=store.db.execute("""SELECT f.candidate FROM review_findings f JOIN revisions r ON f.candidate=r.id AND r.unit=f.unit
                WHERE f.review=? AND f.unit=? AND f.state='generated' AND r.text=?""",(row['review'],id,text)).fetchone()
            candidate=finding['candidate'] if finding else None
            original=u['selected']==draft['revision'] and u['version']==draft['version']
            if rev['text']!=text and (not original or not candidate or u['locked']):continue
            # No-check reuse still requires a completed analysis, not merely an initial draft.
            import check_targets
            checks={stage:entries[id] for stage,entries in evidence.items() if id in entries and
                    check_targets.matches(entries[id],stage,'unit:'+id,text,u['source_sha256'])}
            from book_pipeline import disabled_check_has_finding
            waiver=check_coverage.eligibility(waivers,id,text,u['source_sha256'],checks)
            guard=dict(policy,recheck=False) if waiver else policy
            adverse=disabled_check_has_finding(store,run,row,guard,id,text,snap)
            outcome=workflow_policy.adoption_decision(policy,fingerprint(text),checks,changed=rev['text']!=text,open_issue=adverse,waiver=waiver)
            personal=(manual_review.every(policy) and outcome['reason']=='await_human' and rev['text']==text)
            if not outcome['can_apply'] and not personal:continue
            pending_candidate=candidate if rev['text']!=text else None
            if pending_candidate:
                candidate_text=store.db.execute('SELECT text FROM revisions WHERE id=?',(candidate,)).fetchone()
                if not candidate_text or candidate_text['text']!=text:continue
                epub.validate_text(u,text)
            term_basis=glossary_dependencies.projection(terms,[snap['_sources'][id]['text']])
            reused[id]={'basis':basis(store,id),'term_basis':term_basis,'occurrence_choices':[r for r in snap.get('_occurrence_choices',[]) if r['unit_id']==id],'from_run':row['run'],'completion_basis':outcome['reason'],**({'pending_candidate':pending_candidate} if pending_candidate else {})}
            if waiver:reused[id]['waiver']=waiver
    from translation_coverage import AdoptionGuard
    check_texts(store,reused,AdoptionGuard(store,run['book'],chapter),inputs=inputs)
    if manual_review.every(policy):
        for value in reused.values():
            if value['completion_basis']!='human_verified':value['personal_required']=True
    return reused

def apply_prepared(store,reused):
    """Explicit application step, separate from the read-only reuse plan."""
    import copy
    from translation_coverage import AdoptionGuard
    result=copy.deepcopy(reused)
    guards={}
    with store.atomic_write():
        verify(store,{'_reused_units':result})
        for id,entry in result.items():
            candidate=entry.pop('pending_candidate',None)
            if not candidate:continue
            u=store.unit(id)
            import finalization
            finalization.guard_model_edit(store,u)
            if u['locked']:raise Conflict('人工稿已鎖定，不能套用歷史候選')
            revision=store.db.execute('SELECT text,request FROM revisions WHERE id=? AND unit=?',(candidate,id)).fetchone()
            if not revision:raise Conflict('歷史候選不存在')
            import reference_delivery
            reference_delivery.guard_candidate(store,revision['request'],id)
            origin=store.db.execute("""SELECT f.review FROM review_findings f JOIN pipeline_chapters p ON p.review=f.review
                    WHERE p.run=? AND f.unit=? AND f.candidate=? AND f.state='generated'""",
                    (entry['from_run'],id,candidate)).fetchone()
            if not origin:
                raise Conflict('歷史候選已被改動或駁回，沒有套用')
            key=(u['book'],u['chapter'])
            if key not in guards:guards[key]=AdoptionGuard(store,*key)
            detail=guards[key].block(u,revision['text'],candidate=True)
            if detail or entry.get('coverage_hold'):
                if detail:_hold(entry,detail,candidate)
                continue
            import chapter_products
            if id in chapter_products.holds(store,dict(book=u['book']),u['chapter'],None,[id]):
                raise Conflict('這段的身分或關係尚待確認，已保留現稿')
            epub.validate_text(u,revision['text'])
            import name_consistency
            if name_consistency.check(store,u,revision['text']):raise Conflict('歷史候選與目前核准稱呼衝突，未自動套用')
            import receipt_scope
            store.select_machine_revision(u,candidate)
            receipt_scope.record_adoption(store,origin[0],entry['from_run'],id,u['selected'],candidate)
            entry['basis']=basis(store,id)
    return result

def adjacent_sources(snapshot, selected):
    """Use EPUB order, including protected rows, without crossing chapter boundaries."""
    chapters = {u['unit_id']:c['chapter'] for c in
                [*snapshot['draft_chapters'], *snapshot.get('readonly_context', [])] for u in c['units']}
    order = list(snapshot['_sources'])
    neighbors = set()
    for i, source in enumerate(order):
        if source in selected:
            neighbors.update(key for key in order[max(0,i-1):i+2]
                             if key not in selected and key in chapters and chapters[key]==chapters[source])
    return neighbors

def scope(snapshot,reused):
    if not reused:return snapshot
    reused=dict(snapshot.get('_reused_units',{}),**reused)
    snapshot['_reused_units']=reused
    snapshot.setdefault('readonly_context',[])
    for chapter in snapshot['draft_chapters']:
        context=[u for u in chapter['units'] if u['unit_id'] in reused]
        snapshot['readonly_context'].append({'chapter':chapter['chapter'],'units':context})
        chapter['units']=[u for u in chapter['units'] if u['unit_id'] not in reused]
    targets=set(chapter_review.units(snapshot))
    if snapshot.get('mode')=='combined':
        neighbors=adjacent_sources(snapshot,targets)
        snapshot['readonly_context']=[dict(c,units=rows) for c in snapshot['readonly_context']
            if (rows:=[u for u in c['units'] if u['unit_id'] in neighbors])]
        snapshot['sample']=dict(snapshot.get('sample',{}),unit_ids=list(chapter_review.units(snapshot)),
            total_units=len(snapshot['_sources']),coverage=len(targets)/max(1,len(snapshot['_sources'])),
            method='局部核對目標。相鄰已定案段落只供閱讀，補讀限本次授權範圍。')
    snapshot['automatic_flags']=[f for f in snapshot['automatic_flags'] if f['unit_id'] in targets]
    snapshot['output_contract']+='\n本次為局部重試。只處理 draft_chapters 中的區塊；readonly_context 已有有效檢查或人工確認／處置且內容未變，只供理解前後文，不得修改或重新審核，也不得宣稱本次重新核對了整章。'
    if 'person_context' in snapshot:
        import person_context
        person_context.attach(None,None,snapshot,snapshot['person_context']['stage'])
    return snapshot

def verify(store,snapshot):
    checked={}
    for id,entry in snapshot.get('_reused_units',{}).items():
        if entry.get('from_run') and entry['completion_basis']!='human_verified':
            import receipt_scope
            u=store.unit(id)
            invalid=receipt_scope.entry_current(store,u['book'],u['chapter'],entry['from_run'],checked)
            if invalid is None or id in invalid:
                raise Conflict('先前引用的原文、譯例或卷內設定已變更，請重新檢查這個範圍')
        for source_run in entry.get('review_runs',[]):
            import receipt_scope
            u=store.unit(id)
            invalid=receipt_scope.entry_current(store,u['book'],u['chapter'],source_run,checked)
            if invalid is None or id in invalid:raise Conflict('人工處置所依據的原始核對已失效')
        if 'term_basis' in entry:
            import glossary_dependencies,understanding
            unit=store.unit(id)
            current=glossary_dependencies.projection(store.terms(unit['book']),[understanding.plain(unit)])
            if current!=entry['term_basis']:raise Conflict('沿用段落的詞條或指引已變更')
        if 'from_run' in entry and not entry.get('machine_evidence'):
            from person_search import matches
            if not matches(store,{'_occurrence_choices':entry.get('occurrence_choices',[])},store.unit(id)):
                raise Conflict('沿用段落的人工稱呼判定已變更')
        if entry.get('machine_evidence'):
            import finalization
            saved=store.db.execute('SELECT basis FROM machine_unit_evidence WHERE id=?',(entry['machine_evidence'],)).fetchone()
            if not saved or json.loads(saved['basis'])!=finalization.stamp(store,store.unit(id)):raise Conflict('機器處理依據已變更')
        if entry.get('completion_basis')=='human_verified':
            import finalization
            if finalization.status(store,store.unit(id))['state']!='finalized':raise Conflict('人工定案依據已變更')
        for issue,decision in entry.get('decision_refs',{}).items():
            newest=store.db.execute('SELECT id FROM human_decisions WHERE book=? AND issue=? ORDER BY created DESC,rowid DESC LIMIT 1',(store.unit(id)['book'],issue)).fetchone()
            if not newest or newest['id']!=decision:raise Conflict('沿用所依據的人工決定已變更')
        if basis(store,id)!=entry['basis'] or store.db.execute('SELECT 1 FROM workspace_drafts WHERE unit=?',(id,)).fetchone():
            raise Conflict('沿用區塊已變更，舊核對結果未套用')

def held(store,run,chapter,*,except_runs=()):
    row=store.db.execute('''SELECT p.result,r.data,p.run FROM pipeline_chapters p JOIN book_pipelines b ON b.id=p.run
        LEFT JOIN chapter_reviews r ON r.id=p.review
        WHERE b.book=? AND p.chapter=? AND p.run!=? AND (p.result IS NOT NULL OR p.recheck IS NOT NULL)
        AND NOT coalesce(json_extract(p.result,'$.products.reuse_slice'),0)
        ORDER BY b.created DESC,b.rowid DESC LIMIT 1''',(run['book'],chapter,run['id'])).fetchone()
    if not row or row['run'] in except_runs:return []
    from book_pipeline import items
    from review_state import projection,graph_identity,digest
    graph=json.loads(row['data']).get('entity_graph',{}) if row['data'] else {}
    pending=json.loads(row['result']).get('pending_relationships',[]) if row['result'] else items(graph)
    # Exact, current human decisions also settle carried relationship findings.
    settled={i['id'] for i in projection(store,run['book'])['issues'] if i['state'] in ('resolved','dismissed') and (i.get('previous_decision') or {}).get('still_valid')}
    return [i for i in pending if digest([run['book'],'graph-evidence',graph_identity(i['kind'],i['value'],graph)]) not in settled]

def finish(store,run,row,reused):
    verify(store,{'_reused_units':reused})
    import work_obligations,chapter_products
    from translation_coverage import AdoptionGuard
    check_texts(store,reused,AdoptionGuard(store,run['book'],row['chapter']))
    _,holds,_=work_obligations.scope(store,run,row['chapter'])
    carry=chapter_products.inherit(store,run,row,reused,holds)
    sources={w['from_run'] for w in holds.values() if w['reason']=='claim_dependency'}
    pending=held(store,run,row['chapter'],except_runs=() if carry else sources)
    graph={'entities':[],'aliases':[],'relations':[]}
    inherited_review=None
    for old in store.rows('SELECT m.data,m.basis,p.review FROM pipeline_memory m LEFT JOIN pipeline_chapters p ON p.run=m.run AND p.chapter=m.chapter WHERE m.book=? AND m.chapter=? ORDER BY m.rowid DESC',(run['book'],row['chapter'])):
        bases=json.loads(old['basis'])
        # Never promote a whole-book graph to a narrower scope or inherit
        # evidence from a waiting unit merely because the text is unchanged.
        if any(b['id'] not in reused for b in bases):break
        def unchanged(base):
            current=basis(store,base['id'])
            if current['source_sha256']!=base['source_sha256'] or store.db.execute('SELECT 1 FROM workspace_drafts WHERE unit=?',(base['id'],)).fetchone():return False
            original=store.db.execute('SELECT text FROM revisions WHERE id=? AND unit=?',(base['selected'],base['id'])).fetchone()
            selected=store.db.execute('SELECT text FROM revisions WHERE id=? AND unit=?',(current['selected'],base['id'])).fetchone()
            return bool(original and selected and original['text']==selected['text'])
        if bases and all(unchanged(b) for b in bases):
            previous=json.loads(old['data'])
            if old['review']:
                saved=store.db.execute('SELECT snapshot FROM chapter_reviews WHERE id=?',(old['review'],)).fetchone()
                import glossary_dependencies,fact_memory
                if not saved or not glossary_dependencies.matches(json.loads(saved['snapshot']),store.terms(run['book'])):continue
                import reference_examples
                if not reference_examples.current_review(store,run['book'],old['review']):break
                previous=fact_memory.project_graph(store,old['review'],previous)
                inherited_review=old['review']
            if 'claims' in previous:graph['claims']=[]
            for kind in graph:
                for item in previous.get(kind,[]):
                    if item not in graph[kind]:graph[kind].append(item)
            # An empty latest graph may be the result of rejection. Never fall
            # back to older approvals merely because nothing remains active.
            break
    policy=__import__('workflow_policy').normalize(json.loads(run['config']).get('workflow'))
    warnings=[{'unit_id':id,'reason':v['warning']} for id,v in reused.items() if v.get('warning')]
    result={'review_mode':policy['review_mode'],'machine_warnings':warnings,'workflow':policy,'applied':[],'reused_units':list(reused),'reuse_provenance':reused,'checked_terms':store.terms(run['book']),'pending_units':[w['unit_id'] for w in warnings],
            'locked':[],'pending_relationships':pending,'machine_reviewed_graph':graph,'cross_chapter_conflict':False}
    data={};bases=[v['basis'] for v in reused.values()]
    if carry:
        inherited_review,data,graph,previous=carry
        result['machine_reviewed_graph']=graph
        bases.extend(basis(store,k) for k in holds)
        # Keep decision evidence for reopening, even once the text is released.
        if previous.get('products',{}).get('memory',{}).get('human'):
            result['graph_history']=previous.get('graph_history',previous.get('pending_relationships',[]))
            current=set(previous['products']['memory']['pending_ids'])
            result['pending_relationships']=pending=[i for i in result['graph_history'] if i['id'] in current]
    slice_only=not carry and not inherited_review and chapter_products.unchanged_slice(store,run,row['chapter'],reused,holds)
    if slice_only:
        result['pending_relationships']=pending=[]
    else:
        store.db.execute('INSERT OR REPLACE INTO pipeline_memory VALUES(?,?,?,?,?)',(run['id'],row['chapter'],run['book'],dumps(graph),dumps(bases)))
    record=dict(row,review=inherited_review)
    waiting=work_obligations.attach(store,run,record,result)
    if not carry and inherited_review:
        original=store.db.execute('SELECT data FROM chapter_reviews WHERE id=? AND book=?',(inherited_review,run['book'])).fetchone()
        if original:data=json.loads(original['data'])
    product=chapter_products.describe(store,record,result,data,{c['id'] for c in graph.get('claims',[])})
    if slice_only:product['reuse_slice']=True
    if carry:
        for field in ('human','adjudicated'):
            if field in previous['products']['memory']:
                product['memory'][field]=previous['products']['memory'][field]
    issues=pending or result['pending_units']
    state='needs_attention' if waiting or result.get('personal_review') else 'completed_with_warnings' if policy['review_mode']=='machine' and issues else 'needs_attention' if issues else 'completed'
    store.db.execute("UPDATE pipeline_chapters SET stage='done',state=?,result=?,review=?,error=NULL WHERE run=? AND chapter=?",(state,dumps(result),inherited_review,run['id'],row['chapter']))
    store.event('pipeline.chapter_reused',{'run':run['id'],'chapter':row['chapter'],**result})
