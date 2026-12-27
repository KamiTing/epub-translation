"""Durable, chapter-serial four-stage workflow. Model checks are not human approval."""
import copy,json,threading,time
import chapter_review,understanding,epub,review_reuse,workflow_policy
from store import uid,dumps,Conflict

STAGES=('translate','understand','audit','recheck','resolve','apply')
RUNTIME={}
import chapter_labels
import check_targets

import work_obligations,chapter_products,product_links,volume_handoff

def setup(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='pipeline_volumes'").fetchone():
        volume_handoff.setup(db)
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='pipeline_stage_times'").fetchone():return
    db.executescript('''
    CREATE TABLE IF NOT EXISTS book_pipelines(id TEXT PRIMARY KEY,book TEXT,config TEXT,state TEXT,created REAL,error TEXT);
    CREATE TABLE IF NOT EXISTS pipeline_chapters(run TEXT,chapter INTEGER,stage TEXT,state TEXT,job TEXT,review TEXT,audit TEXT,recheck TEXT,result TEXT,error TEXT,PRIMARY KEY(run,chapter));
    CREATE TABLE IF NOT EXISTS pipeline_checks(request TEXT PRIMARY KEY,run TEXT,chapter INTEGER,stage TEXT,data TEXT,created REAL);
    CREATE TABLE IF NOT EXISTS pipeline_memory(run TEXT,chapter INTEGER,book TEXT,data TEXT,basis TEXT,PRIMARY KEY(run,chapter));
    CREATE TABLE IF NOT EXISTS pipeline_stage_times(job TEXT PRIMARY KEY,started REAL,finished REAL,seconds REAL);
    ''')

def recover(store):
    setup(store.db)
    with store.db:
        store.db.execute("UPDATE book_pipelines SET state='paused',error='程式已重新啟動；請確認模型連線後續跑' WHERE state IN ('running','pausing')")

def active(store,bid):
    setup(store.db)
    return store.db.execute("SELECT id FROM book_pipelines WHERE book=? AND state IN ('running','pausing')",(bid,)).fetchone()

def block_manual(store,bid):
    if active(store,bid):raise Conflict('整書流程進行中，請先暫停整書流程')

def safe_config(config):
    keys=('backend','model','base_url','local_only','max_source_chars','conversion_policy','input_presentation','instruction_role','term_analysis','output_mode','draft_policy','reasoning_effort','input_budget_tokens','output_reserve_tokens','context_window_tokens','max_total_input_tokens','max_integrity_rounds')
    from model_routes import FIELDS
    return {k:config[k] for k in keys+FIELDS if k in config}

def profile_for_stage(profiles,stage):
    role='translation' if stage=='translate' else 'audit' if stage=='audit' else 'understanding'
    profile=profiles.get(role,profiles.get('understanding',{}))
    if stage=='recheck' and 'recheck_effort' in profile:
        return dict(profile,reasoning_effort=profile['recheck_effort'])
    return profile

def validate_profiles(profiles,language):
    from translation_plan import policy
    import chapter_routes,model_routes
    if any(k in profiles.get(role,{}) for role in ('translation','understanding','audit')
           for k in ('_pipeline_id','_pipeline_stage','_blocks','_only_units','_selected_only')):
        raise ValueError('處理範圍須由工作預覽建立')
    policy(profiles.get('translation',{}))
    if 'chapter_languages' in profiles:
        chapter_routes.validate_overrides(profiles['chapter_languages'])
    if chapter_routes.local_only(profiles):
        return
    policy=workflow_policy.normalize(profiles.get('workflow'))
    for role in ('translation','understanding','audit'):
        if role=='audit' and not policy['audit']:continue
        c=profiles.get(role,profiles.get('understanding',{}) if role=='audit' else {})
        source='understanding' if role=='audit' and 'audit' not in profiles else role
        model_routes.validate(source,c,job=True)
        if role!='translation' and c.get('backend')!='codex' and c.get('output_mode') in ('plain','galtransl','sakura'):raise ValueError('長篇理解模型不能使用純文字初譯模式')
        allowed=(*model_routes.MODEL_BACKENDS,'convert') if role=='translation' else model_routes.MODEL_BACKENDS
        if c.get('backend') not in allowed or (c['backend']!='convert' and not c.get('model')):
            label={'translation':'初譯','understanding':'長篇理解／複查','audit':'審核'}[source]
            raise ValueError(f'請在「模型設定」選擇「{label}」的模型，再重新預覽。')
        if c.get('local_only') and c['backend'] in ('codex','external','antigravity'):raise ValueError('僅本機模式禁止 Codex 與外部 MCP')
        if c['backend']=='convert' and (chapter_routes.routed(profiles) or language!='zh-Hans'):raise ValueError('日文不能使用簡繁轉換初譯')

def create(store,bid,profiles,chapters=None,request_key=None,intent=None,*,overrides=None):
    setup(store.db)
    with store.lock,store.db:
        b=store.db.execute('SELECT * FROM books WHERE id=?',(bid,)).fetchone()
        if not b:raise ValueError('書籍不存在')
        validate_profiles(profiles,b['language'])
        if store.db.execute("SELECT 1 FROM book_pipelines WHERE book=? AND state IN ('running','pausing','paused')",(bid,)).fetchone():raise Conflict('這本書已有可續跑的整書流程，請先續跑或取消')
        if store.db.execute("SELECT 1 FROM jobs WHERE book=? AND state IN ('running','queued','paused')",(bid,)).fetchone():raise Conflict('這本書已有工作')
        valid=[c['id'] for c in understanding.chapter_index(store,bid) if c['units']]
        selected=valid if chapters is None else chapters
        if not isinstance(selected,list) or not selected or any(type(c) is not int or c not in valid for c in selected) or len(set(selected))!=len(selected):raise ValueError('章節範圍無效')
        id=uid();conf={k:safe_config(profiles[k]) for k in ('translation','understanding','audit') if k in profiles}
        if 'chapter_languages' in profiles:
            if set(profiles['chapter_languages'])!={str(c) for c in selected}:
                raise ValueError('語言選擇與章節範圍不符。')
            conf['chapter_languages']=dict(profiles['chapter_languages'])
            import chapter_routes
            chapter_routes.record_choice(store,bid,conf['chapter_languages'],overrides)
            chapter_routes.remember(store,bid,conf['chapter_languages'])
        if profiles.get('unit_scope'):
            conf['unit_scope']=profiles['unit_scope']
        conf['workflow']=workflow_policy.normalize(profiles.get('workflow'))
        store.db.execute("INSERT INTO book_pipelines VALUES(?,?,?,'paused',?,NULL)",(id,bid,dumps(conf),time.time()))
        for c in sorted(selected):store.db.execute("INSERT INTO pipeline_chapters(run,chapter,stage,state) VALUES(?,?,'translate','pending')",(id,c))
        volume_handoff.save(store,id,volume_handoff.plan(store,bid,selected))
        if request_key:store.db.execute('INSERT INTO pipeline_start_keys VALUES(?,?,?,?)',(bid,request_key,id,intent))
        return id

def memory(store,bid,*,access=None,only=None,_parents=None):
    # Local conflict detection still sees the whole book. Only model-facing
    # projections have an order limit, applied before deserializing any graph.
    import context_access
    if access and access['book']!=bid:raise Conflict('記憶不屬於本書')
    clause,args=context_access.sql(access) if access else ('1',[])
    if only is not None:
        clause+=' AND chapter IN (SELECT value FROM json_each(?))'
        args.append(dumps(sorted(only)))
    result=[];seen=set()
    for row in store.rows('SELECT * FROM pipeline_memory WHERE book=? AND '+clause+' ORDER BY rowid DESC',(bid,*args)):
        if row['chapter'] in seen:continue
        seen.add(row['chapter'])
        valid=True
        for base in json.loads(row['basis']):
            u=store.unit(base['id'])
            if access and (u['book']!=bid or not context_access.allowed(access,u['chapter'])):valid=False;break
            if any(u[k]!=base[k] for k in ('selected','version','source_sha256')):valid=False;break
        if not valid:continue
        item={'chapter':row['chapter'],'graph':json.loads(row['data']),'status':'依原工作設定通過模型檢查，非人工核准'}
        import fact_memory
        linked=store.db.execute('SELECT review FROM pipeline_chapters WHERE run=? AND chapter=?',(row['run'],row['chapter'])).fetchone()
        if linked:
            if access and linked[0]:
                original=store.db.execute("""SELECT json_extract(c.value,'$.chapter')
                    FROM chapter_reviews r,json_each(r.snapshot,'$.draft_chapters') c
                    WHERE r.id=? AND r.book=?""",(linked[0],bid)).fetchall()
                if not original or not all(context_access.allowed(access,c[0]) for c in original):continue
            if linked[0]:
                import reference_examples
                if _parents is not None:
                    _parents.append(linked[0])
                elif not reference_examples.current_review(store,bid,linked[0],background=True):
                    continue
            facts=fact_memory.active(store,linked[0])
            if facts is not None:
                item['review_id']=linked[0]
                item['facts']=facts
                item['graph']=fact_memory.project_graph(store,linked[0],item['graph'])
        result.append(item)
    return result

def items(graph):
    return [{'id':f'{kind}:{v["id"] if kind=="claims" else i}','kind':kind,'value':v} for kind in ('entities','aliases','relations','claims') for i,v in enumerate(graph.get(kind,[]))]

def check_snapshot(store,review_id,stage,audit=None,*,for_windows=False):
    row=store.db.execute('SELECT * FROM chapter_reviews WHERE id=?',(review_id,)).fetchone()
    snap=json.loads(row['snapshot']);data=json.loads(row['data']);chapter_review.verify(store,snap)
    import check_windows
    snap=check_windows.build(store,review_id,snap,data,stage,audit,items(data['entity_graph']))
    # Shorter wire representations must never bypass the single-pass
    # source ceiling. The window planner can still use shared literals.
    if not for_windows and (sum(len(u['source_text']) for u in chapter_review.units(snap).values())>400000
                            or len(dumps(chapter_review.public(snap)))>400000):
        raise ValueError('審核資料過長，請縮小章節內容')
    if for_windows and len(dumps(snap).encode())>understanding.MAX_HOST_SNAPSHOT_BYTES:raise ValueError('審核資料超過本機分窗準備上限；未截斷內容')
    return snap

def parse_check(snapshot,value):
    keys=[{'decisions'}]
    modern=check_targets.modern(snapshot)
    if modern or snapshot.get('output_contract_version')=='check_output.v2':keys.append({'decisions','remaining_ids'})
    if not isinstance(value,dict) or set(value) not in keys or not isinstance(value['decisions'],list):raise ValueError('審核格式須為 decisions 陣列')
    obligations={i['id']:i for i in snapshot['check_items']}
    expected=set(obligations);seen=set()
    fields={'id','verdict','reason','evidence'}
    if modern:fields.add('target_version')
    shapes=[fields]
    if modern:
        shapes.append(fields|{'needed_source_ids'})
        if snapshot.get('_text_projection'):
            shapes.append(fields|{'repair_span'})
            if snapshot.get('_coverage_contract')=='tc.1':shapes.append(fields|{'omissions'})
    for r in value['decisions']:
        if not isinstance(r,dict) or set(r) not in shapes:raise ValueError('審核欄位錯誤')
        if not isinstance(r['id'],str) or r['id'] not in expected or r['id'] in seen:raise ValueError('審核項目缺漏、重複或越界')
        seen.add(r['id'])
        if r['verdict'] not in ('approved','rejected','uncertain'):raise ValueError('審核判斷無效')
        understanding.string(r['reason'],2000)
        e=r['evidence']
        if not isinstance(e,dict) or set(e) not in ({'unit_id','quote'},{'unit_id','quote'}|({'start_cp'} if modern else set())):raise ValueError('審核證據無效')
        understanding.string(e['unit_id'],100);understanding.string(e['quote'],3000)
        if e['unit_id'] not in snapshot['_sources'] or e['quote'] not in snapshot['_sources'][e['unit_id']]['text']:raise ValueError('審核必須引用本次原文')
        if r['id'].startswith('unit:') and e['unit_id']!=r['id'][5:]:raise ValueError('區塊審核須引用同區塊原文')
        if r['id'].startswith('part:') and e['unit_id']!=snapshot['check_items'][0]['unit_id']:raise ValueError('片段審核須引用該片段原文')
        if modern:check_targets.validate_reply(snapshot,obligations[r['id']],r)
    remaining=value.get('remaining_ids',[])
    if not isinstance(remaining,list) or any(not isinstance(i,str) for i in remaining):raise ValueError('審核接續範圍格式錯誤')
    wanted=[i['id'] for i in snapshot['check_items'] if i['id'] not in seen]
    if remaining!=wanted or seen|set(remaining)!=expected:raise ValueError('審核必須完整交代已判定與未完成項目')
    if remaining and not seen:raise ValueError('接續前至少須完成一個判定，不能原地重送')
    return value

def save_check(store,request,job,snapshot,result,body_hash):
    from reuse_evidence import fingerprint
    result=copy.deepcopy(result)
    units=chapter_review.units(snapshot)
    obligations={i['id']:i for i in snapshot['check_items']}
    for decision in result['decisions']:
        if check_targets.modern(snapshot):check_targets.stamp(snapshot,decision,units,obligations)
        if decision['id'].startswith('unit:'):
            draft=units[decision['id'][5:]]
            decision['target_hash']=fingerprint(draft['proposed_translation'])
            if decision['verdict']!='approved':
                import name_alignment
                name_alignment.invalidate(store,decision['id'][5:])
    c=json.loads(job['config'])
    store.db.execute('INSERT INTO pipeline_checks VALUES(?,?,?,?,?,?)',(request['id'],c['_pipeline_id'],c['_pipeline_chapter'],snapshot['_pipeline_check'],dumps(result),time.time()))
    if snapshot.get('_fact_review'):
        import fact_memory
        rejected={d['id'] for d in result['decisions'] if d['verdict']!='approved'}
        dependencies=fact_memory.dependencies(snapshot.get('_check_dependencies') or snapshot['fact_context'],[i for i in snapshot['check_items'] if i['id'] in rejected and i['kind']!='unit'])
        fact_memory.reject(store,snapshot['_fact_review'],dependencies)
    receipt={'saved':True,'hash':body_hash,'check_id':request['id'],
             'coverage_complete':not result.get('remaining_ids'),'remaining_check_ids':result.get('remaining_ids',[])}
    store.db.execute('UPDATE requests SET receipt=? WHERE id=?',(dumps(receipt),request['id']))
    store.db.execute('UPDATE jobs SET done=done+1 WHERE id=?',(job['id'],))
    return receipt

def checked_target_matches(store,run,row,stage,decision,unit_id,text):
    """Recover legacy target identity from immutable request evidence, never current text."""
    from reuse_evidence import fingerprint
    expected=fingerprint(text)
    if 'target_hash' in decision:
        return check_targets.matches(decision,stage,'unit:'+unit_id,text,store.unit(unit_id)['source_sha256'])
    checks=store.rows('''SELECT c.data,r.snapshot FROM pipeline_checks c
        JOIN requests r ON r.id=c.request WHERE c.run=? AND c.chapter=? AND c.stage=?
        ORDER BY c.created DESC,c.rowid DESC''',(run['id'],row['chapter'],stage))
    saved=json.loads(row[stage])
    for check in checks:
        if json.loads(check['data'])!=saved:continue
        draft=chapter_review.units(json.loads(check['snapshot'])).get(unit_id,{})
        target=draft.get('proposed_translation')
        return target is not None and fingerprint(target)==expected
    return False


def disabled_check_has_finding(store,run,row,policy,unit_id,target,snapshot):
    """Disabling an obligation must not erase a still-current adverse finding."""
    for stage in ('audit','recheck'):
        if policy[stage]:continue
        for saved in store.rows('''SELECT c.data,r.snapshot,c.run FROM pipeline_checks c
            JOIN requests r ON r.id=c.request JOIN book_pipelines p ON p.id=c.run
            WHERE p.book=? AND c.chapter=? AND c.stage=? ORDER BY c.created DESC,c.rowid DESC''',
            (run['book'],row['chapter'],stage)):
            old=json.loads(saved['snapshot']);draft=chapter_review.units(old).get(unit_id,{})
            result=json.loads(saved['data'])
            if any(i['kind']=='unit' and i['unit_id']==unit_id and i['id'].startswith('part:') for i in old.get('check_items',[])):
                import stage_windows
                prior=store.db.execute(f'SELECT {stage} FROM pipeline_chapters WHERE run=? AND chapter=?',(saved['run'],row['chapter'])).fetchone()
                if not prior or not prior[0]:continue
                result=json.loads(prior[0])
                old=stage_windows.completed_input(store,saved['run'],row['chapter'],stage,result)
                if not old:continue
                draft=chapter_review.units(old).get(unit_id,{})
            if draft.get('proposed_translation')!=target:continue
            import glossary_dependencies
            if old.get('_sources',{}).get(unit_id)!=snapshot.get('_sources',{}).get(unit_id) or not glossary_dependencies.matches_unit(old,snapshot.get('_glossary'),unit_id):continue
            decision=next((d for d in result['decisions'] if d['id']=='unit:'+unit_id),None)
            if decision:
                if decision['verdict'] in ('rejected','uncertain'):return True
                break
    return False


def unit_outcome(store,run,row,snap,data,id,*,waivers=None,coverage=None):
    from reuse_evidence import fingerprint
    import finalization,name_consistency
    policy=workflow_policy.normalize(json.loads(run['config']).get('workflow'))
    draft=chapter_review.units(snap)[id];u=store.unit(id)
    c=next((c for c in data['candidates'] if c['unit_id']==id),None)
    target=c['text'] if c else draft['editable_translation'];checks={}
    for stage in ('audit','recheck'):
        decision=next((d for d in json.loads(row[stage] or '{"decisions":[]}')['decisions'] if d['id']=='unit:'+id),None)
        if decision and checked_target_matches(store,run,row,stage,decision,id,target):checks[stage]=dict(decision,target_hash=fingerprint(target))
    protected=bool(c and (u['locked'] or check_targets.withdrawn(store,row['review'],id,target)) or store.db.execute('SELECT 1 FROM workspace_drafts WHERE unit=?',(id,)).fetchone() or finalization.status(store,u)['state'] in ('finalized','stale'))
    import check_coverage
    if waivers is None:
        waivers=check_coverage.validate(store,row,policy)
    waiver=check_coverage.eligibility(waivers,id,target,u['source_sha256'],checks)
    guard=dict(policy,recheck=False) if waiver else policy
    outcome=workflow_policy.adoption_decision(policy,fingerprint(target),checks,changed=bool(c),protected=protected,
        waiver=waiver,open_issue=disabled_check_has_finding(store,run,row,guard,id,target,snap))
    carried=snap.get('_machine_evidence',{}).get(id)
    if carried and not protected and not c:
        import machine_resolution
        prior=machine_resolution.evidence(store,run['book'],row['chapter'],policy).get(id)
        # Only a checkpoint explicitly carrying this exact repair may supersede
        # its historical votes. A new rejection of the same text takes priority.
        fresh_adverse=any(d['verdict']!='approved' and store.db.execute(
            "SELECT 1 FROM pipeline_checks WHERE run=? AND chapter=? AND stage=? LIMIT 1",
            (run['id'],row['chapter'],stage)).fetchone() for stage,d in checks.items())
        if prior and carried['machine_evidence']==prior['machine_evidence'] and not fresh_adverse:
            if policy['review_mode']=='human' and policy['adoption']=='manual' and (policy['manual_scope']=='all_units' or prior.get('changed')):outcome={'can_apply':False,'reason':'await_human'}
            elif not prior['warning']:outcome={'can_apply':True,'reason':'machine_verified' if workflow_policy.requirements(policy) else 'unchecked_by_policy'}
    hints=[{'source':e['canonical_source'],'target':e['target']} for e in data['entity_graph']['entities'] if e['kind']=='person']+data['entity_graph']['aliases']
    naming=name_consistency.check(store,u,target,hints)
    if naming and not protected:outcome=dict(outcome,can_apply=False,reason='name_conflict',name_conflicts=naming)
    position=next((i for i in data.get('issues',[]) if i.get('needs_position') and i['unit_id']==id),None)
    if position and not protected:
        outcome=dict(can_apply=False,reason='position_required',detail=position['instruction'],evidence=position['evidence'])
    import name_policy
    retained=bool(coverage and not c and coverage.retained(u,target))
    return name_policy.protect(snap,id,target,outcome,checks,retained=retained),target


def apply_result(store,run,row,*,before_graph=False):
    with store.atomic_write():
        review=store.db.execute('SELECT * FROM chapter_reviews WHERE id=?',(row['review'],)).fetchone();snap=json.loads(review['snapshot']);data=json.loads(review['data'])
        policy=workflow_policy.normalize(json.loads(run['config']).get('workflow'))
        previous=chapter_products.pending(row)
        view=chapter_products.rebound(store,row,snap,previous,review)
        chapter_review.verify(store,view,adopted_by=row['review'] if previous else None)
        import machine_resolution,finalization
        resolved=machine_resolution.results(store,run,row) if policy['review_mode']=='machine' else {}
        import check_coverage
        waivers=check_coverage.validate(store,row,policy)
        from translation_coverage import AdoptionGuard
        coverage=AdoptionGuard(store,run['book'],row['chapter'])
        graph,held,conflict,approved,judged=chapter_products.select_graph(store,run,row,data,policy,resolved)
        links=product_links.blocked(data.get('text_dependencies',[]),approved)
        applied=[];pending=[];locked=[];outcomes={};warnings=[]
        retained=set()
        if previous:
            # A resumed graph pass may only unblock a held text. Never select or
            # record a second time for positions already settled by this run.
            retained=set(previous['unit_outcomes'])-set(previous['products']['text']['waiting'])
            applied=list(previous['applied'])
            pending=[k for k in previous['pending_units'] if k in retained]
            locked=[k for k in previous['locked'] if k in retained]
            outcomes={k:previous['unit_outcomes'][k] for k in retained}
            warnings=[w for w in previous['machine_warnings'] if w['unit_id'] in retained]
        for id,draft in chapter_review.units(snap).items():
            if id in retained:continue
            u=store.unit(id);outcome,target=unit_outcome(store,run,row,snap,data,id,waivers=waivers,coverage=coverage)
            resolution=resolved.get(id) if outcome['reason'] not in ('position_required','name_policy_missing') else None
            if outcome['reason']=='write_protected':
                locked.append(id);outcomes[id]=outcome;continue
            if resolution:
                if resolution.get('status')=='approved':
                    finalization.guard_model_edit(store,u)
                    if u['locked']:locked.append(id);outcomes[id]={'can_apply':False,'reason':'write_protected'};continue
                    target=resolution['text'];epub.validate_text(u,target)
                    import name_consistency
                    if name_consistency.check(store,u,target):raise Conflict('自動處理後稱呼規則已改變，未套用')
                    outcome={'can_apply':True,'reason':'machine_resolved','decision_source':'machine','detail':resolution['reason']}
                    import name_policy
                    outcome=name_policy.protect(snap,id,target,outcome,resolution.get('checks'),
                                                retained=coverage.retained(u,target))
                else:
                    if resolution.get('partial_repair'):
                        outcome['partial_repair']=resolution['partial_repair']
                    if resolution.get('open_issues'):
                        outcome.update(can_apply=False,reason='unresolved_findings',
                                       open_issues=resolution['open_issues'])
                    warnings.append({'unit_id':id,'reason':resolution.get('reason') or '仍有疑點'})
            if id in links:
                outcome=dict(outcome,can_apply=False,reason='await_claim',checks_reason=outcome['reason'],
                    dependencies=links[id],detail='譯法依賴尚未核准的身分或關係，已保留現稿。')
            if outcome['can_apply']:
                detail=coverage.block(u,target,candidate=target!=draft['editable_translation'])
                if detail:outcome=dict(outcome,can_apply=False,reason='possible_omission',detail=detail)
            outcome['coverage_target']=epub.digest(target.encode())
            outcome['changed']=target!=draft['editable_translation']
            outcomes[id]=outcome
            if outcome.get('name_pending') and outcome['can_apply']:
                # Keep the checked improvements while the spelling remains open.
                pending.append(id)
                warnings.append({'unit_id':id,'reason':outcome['detail']})
            if not outcome['can_apply']:
                pending.append(id)
                if policy['review_mode']=='machine' and id not in links and not any(w['unit_id']==id for w in warnings):warnings.append({'unit_id':id,'reason':outcome.get('detail','無有效自動處理結果，保留現稿')})
                continue
            current=store.db.execute('SELECT text FROM revisions WHERE id=?',(u['selected'],)).fetchone()
            if not current or current['text']!=target:
                finalization.guard_model_edit(store,u);epub.validate_text(u,target)
                existing=store.db.execute('SELECT id FROM revisions WHERE unit=? AND text=? ORDER BY created DESC,rowid DESC LIMIT 1',(id,target)).fetchone()
                candidate=existing['id'] if existing else uid()
                if not existing:store.db.execute('INSERT INTO revisions VALUES(?,?,?,?,?,?)',(candidate,id,target,'machine_resolution',time.time(),None))
                import receipt_scope
                store.select_machine_revision(u,candidate)
                receipt_scope.record_adoption(store,row['review'],run['id'],id,draft['revision'],candidate)
                applied.append(id)
        if data.get('fact_graph'):
            import fact_memory
            fact_memory.activate(store,row['review'],approved)
        basis=[{k:store.unit(id)[k] for k in ('id','selected','version','source_sha256')} for id in chapter_review.units(snap)]
        result={'machine_warnings':warnings,'review_mode':policy['review_mode'],'workflow':policy,'unit_outcomes':outcomes,'applied':applied,'pending_units':pending,'locked':locked,'pending_relationships':held,'machine_reviewed_graph':graph,'cross_chapter_conflict':conflict}
        # Explain held claims using the final graph verdict, not an earlier vote.
        if resolved.get('@graph'):
            result['relationship_warnings']={k:v['reason'] for k,v in judged.items()
                                             if v.get('verdict')!='approved' and v.get('reason')}
        import claim_guard
        holds=claim_guard.graph_holds(data)
        if holds:result.setdefault('relationship_warnings',{}).update(holds)
        reused=snap.get('_reused_units',{})
        review_reuse.check_texts(store,reused,coverage)
        warnings.extend({'unit_id':id,'reason':v['warning']} for id,v in reused.items() if v.get('warning'))
        pending.extend(w['unit_id'] for w in warnings if w['unit_id'] not in pending)
        result.update(reused_units=list(reused),reuse_provenance=reused)
        if reused:
            _,waits,_=work_obligations.scope(store,run,row['chapter'])
            owners={w['from_run'] for w in waits.values() if w['reason']=='claim_dependency'}
            result['pending_relationships']+=review_reuse.held(store,run,row['chapter'],except_runs=owners)
        held=result['pending_relationships']
        basis.extend(v['basis'] for v in reused.values())
        if not before_graph or any(graph.values()):
            store.db.execute('INSERT OR REPLACE INTO pipeline_memory VALUES(?,?,?,?,?)',(run['id'],row['chapter'],run['book'],dumps(graph),dumps(basis)))
        if policy['review_mode']=='machine':
            for id,outcome in outcomes.items():
                if id in locked or id in links or id in retained:continue
                warning=next((w['reason'] for w in warnings if w['unit_id']==id),'')
                machine_resolution.record(store,run,row,id,outcome,warning)
        waiting=work_obligations.attach(store,run,dict(row),result)
        import receipt_scope
        result['obligations']['dependencies']=receipt_scope.capture(store,dict(row),snap)
        product=chapter_products.describe(store,row,result,data,approved,resolving=before_graph,saved=review)
        product['memory']['adjudicated']=[k for k,d in judged.items() if d['verdict']=='approved']
        if before_graph:
            store.db.execute("UPDATE pipeline_chapters SET result=? WHERE run=? AND chapter=?",(dumps(result),run['id'],row['chapter']))
            store.event('pipeline.text_saved',dict(run=run['id'],chapter=row['chapter'],**chapter_products.status(result)))
            return result
        state='needs_attention' if locked or waiting else 'completed_with_warnings' if policy['review_mode']=='machine' and (pending or held) else 'needs_attention' if pending or held else 'completed'
        store.db.execute("UPDATE pipeline_chapters SET stage='done',state=?,result=? WHERE run=? AND chapter=?",(state,dumps(result),run['id'],row['chapter']))
        store.event('pipeline.chapter_finished',{'run':run['id'],'chapter':row['chapter'],**result})

def snapshot(store,bid):
    setup(store.db)
    with store.lock:
        # Reuse-only runs can finish within the same system-clock tick.
        runs=store.rows('SELECT * FROM book_pipelines WHERE book=? ORDER BY created DESC,rowid DESC LIMIT 1',(bid,))
        for r in runs:
            runtime=RUNTIME.get(r['id']);r['worker_active']=bool(runtime and runtime['thread'].is_alive())
            if r['state']=='paused' and (r.get('error') or '').startswith('指定停點｜'):
                r['manual_stop']=chapter_labels.pause_caption(store,bid,r.pop('error').split('｜',1)[1])
                r['error']=None
            r['can_resume']=r['state']=='paused' and not r['worker_active'] and not store.db.execute("SELECT 1 FROM jobs WHERE book=? AND state IN ('running','queued','paused')",(bid,)).fetchone()
            r['config']=json.loads(r['config']);r['chapters']=store.rows('SELECT * FROM pipeline_chapters WHERE run=? ORDER BY chapter',(r['id'],))
            for c in r['chapters']:
                if c['result']:c['result']=json.loads(c['result'])
                if c['job']:
                    import input_integrity,dispatch_state
                    c.update(input_integrity.job_state(store,c['job']))
                    c.update(dispatch_state.job_state(store,c['job']))
                    if c['stage']=='translate':
                        job=store.db.execute("SELECT error,done,total FROM jobs WHERE id=? AND state IN ('running','paused') AND json_extract(config,'$.conversion_policy') IN ('breeze','breeze_mixed')",(c['job'],)).fetchone()
                        if job:
                            c['tw_progress']=dict(message=job[0],saved=job[1],total=job[2])
                    request=store.db.execute('SELECT snapshot FROM requests WHERE job=? ORDER BY rowid DESC LIMIT 1',(c['job'],)).fetchone()
                    if request:
                        saved=json.loads(request['snapshot'])
                        if 'draft_chapters' in saved:
                            c['review_scope']={'processing':len(chapter_review.units(saved)),'reused':len(saved.get('_reused_units',{}))}
                from pipeline_progress import describe
                c['progress']=describe(store,c)
                c.pop('audit');c.pop('recheck')
            import manual_review
            if not r['worker_active']:
                r['personal']=manual_review.queue(store,r)
            r['handoff']=volume_handoff.describe(store,r)
            r['usage']=store.rows("SELECT j.id,j.created,j.state,case when u.stage='tw' then 'tw' else json_extract(j.config,'$._pipeline_stage') end AS stage,case when u.stage!='tw' then t.seconds end as seconds,u.data FROM jobs j LEFT JOIN model_usage u ON u.job=j.id LEFT JOIN pipeline_stage_times t ON t.job=j.id WHERE json_extract(j.config,'$._pipeline_id')=? ORDER BY j.created,u.created",(r['id'],))
        return runs

def validate_resume(store,id,profiles):
    """Read-only. Both the decision and launch check this under the store lock."""
    with store.lock:
        run=store.db.execute('SELECT * FROM book_pipelines WHERE id=?',(id,)).fetchone()
        if not run or run['state'] not in ('paused','failed'):raise Conflict('流程無法續跑')
        volume_handoff.require_resolved(store,id)
        book=store.db.execute('SELECT language FROM books WHERE id=?',(run['book'],)).fetchone();validate_profiles(profiles,book[0])
        saved=json.loads(run['config'])
        if profiles.get('unit_scope',{})!=saved.get('unit_scope',{}):raise Conflict('續跑範圍已變更，請依原段落繼續')
        if profiles.get('chapter_languages')!=saved.get('chapter_languages') or any(safe_config(profiles.get(k,{}))!=saved[k] for k in saved if k not in ('workflow','chapter_languages','unit_scope')) or workflow_policy.normalize(profiles.get('workflow'))!=workflow_policy.normalize(saved.get('workflow')):raise Conflict('續跑請使用原設定；若要換模型，請取消後建立新流程')
        if store.db.execute("SELECT 1 FROM jobs WHERE book=? AND state IN ('running','queued','paused')",(run['book'],)).fetchone():raise Conflict('這本書已有工作')
        if store.db.execute("SELECT 1 FROM book_pipelines WHERE book=? AND id!=? AND state IN ('running','pausing','paused')",(run['book'],id)).fetchone():raise Conflict('這本書已有其他流程')
        if id in RUNTIME and RUNTIME[id]['thread'].is_alive():raise Conflict('流程仍在處理')
        import chapter_routes
        pending=[r[0] for r in store.db.execute("SELECT chapter FROM pipeline_chapters WHERE run=? AND stage!='done'",(id,))
                 if not chapter_routes.local(saved,r[0])]
        if pending:
            # Older paused runs can still include chapters finalized after the
            # pause. The loop consumes these locally before any stage executes.
            import finalization
            withheld=chapter_routes.excluded(store,run['book'],max(pending)+1)
            for number in sorted(withheld.intersection(pending)):
                import hierarchy
                ids=set(hierarchy.chapter_units(store,run['book'],number,saved.get('unit_scope')))
                if not ids or not ids<=finalization.evidence(store,run['book'],number).keys():
                    chapter_routes.require_model(store,run['book'],[number])
        return run,saved

def launch(store,id,profiles,execute,*,volume_confirmation=None):
    with store.lock,store.db:
        run,saved=validate_resume(store,id,profiles)
        visits=volume_handoff.prepare(store,run,volume_confirmation)
        if 'volume' in saved.get('workflow',{}).get('pause_at',[]) and len(visits)>1:
            next_chapter=volume_handoff.next_boundary(visits,volume_handoff.pending(store,id))
            if next_chapter is not None:
                store.db.execute('UPDATE pipeline_volumes SET pause_before=? WHERE run=?',(next_chapter,id))
        # Only the key is transient. Never execute arbitrary fields supplied by
        # a different setup screen after checking just the persisted subset.
        import chapter_routes,model_routes
        runtime_profiles=copy.deepcopy(saved)
        if not chapter_routes.local_only(saved):
            for role in ('translation','understanding','audit'):
                if role=='audit' and not workflow_policy.normalize(saved.get('workflow'))['audit']:continue
                if role in saved and profiles.get(role,{}).get('api_key'):
                    model_routes.attach_api_key(runtime_profiles[role],profiles[role]['api_key'])
        stop=threading.Event();runtime={'stop':stop,'visits':visits,'profiles':runtime_profiles}
        thread=threading.Thread(target=loop,args=(store,id,execute,runtime),daemon=True);runtime['thread']=thread;RUNTIME[id]=runtime
        store.db.execute("UPDATE book_pipelines SET state='running',error=NULL WHERE id=?",(id,))
    thread.start()

def loop(store,id,execute,runtime):
    visits=runtime.get('visits',[])
    route={n:v for v in visits for n in v['chapters']} if len(visits)>1 else {}
    entered=None
    try:
        while not runtime['stop'].is_set():
            with store.lock:
                run=dict(store.db.execute('SELECT * FROM book_pipelines WHERE id=?',(id,)).fetchone())
                row=store.db.execute("SELECT * FROM pipeline_chapters WHERE run=? AND stage!='done' ORDER BY chapter LIMIT 1",(id,)).fetchone()
            if route and (not row or route[row['chapter']] is not entered):
                # A handoff error belongs to the workflow. Never mark an
                # untouched chapter as skipped and fall through to the next.
                try:
                    with store.lock,store.db:
                        if not row:
                            volume_handoff.require_resolved(store,id)
                        else:
                            entered=route[row['chapter']]
                            if not volume_handoff.enter(store,run,row['chapter'],runtime['profiles'],entered):
                                return
                except Exception as e:
                    with store.lock,store.db:
                        store.db.execute("UPDATE book_pipelines SET state='paused',error=? WHERE id=?",(str(e)[:600],id))
                    return
            if not row:
                with store.lock,store.db:
                    issues=store.db.execute("SELECT COUNT(*) FROM pipeline_chapters WHERE run=? AND state NOT IN ('completed','completed_with_warnings')",(id,)).fetchone()[0]
                    warnings=store.db.execute("SELECT COUNT(*) FROM pipeline_chapters WHERE run=? AND state='completed_with_warnings'",(id,)).fetchone()[0]
                    store.db.execute('UPDATE book_pipelines SET state=?,error=NULL WHERE id=?',('completed_with_issues' if issues else 'completed_with_warnings' if warnings else 'completed',id))
                return
            row=dict(row);stage=row['stage']
            try:
                sequence=workflow_policy.stages(json.loads(run['config']).get('workflow'))
                if stage not in sequence:
                    nxt=next(s for s in STAGES[STAGES.index(stage)+1:] if s in sequence)
                    with store.lock,store.db:store.db.execute("UPDATE pipeline_chapters SET stage=?,state='pending',error=NULL WHERE run=? AND chapter=?",(nxt,id,row['chapter']))
                    continue
                # Manual finalization outranks old checks, including when resuming
                # a job paused after understanding/audit. Never recall a settled unit.
                import finalization
                import hierarchy
                limits=json.loads(run['config']).get('unit_scope',{})
                limited=limits.get(str(row['chapter']))
                with store.lock:
                    requested,waiting,settled=work_obligations.scope(store,run,row['chapter'])
                    row['_waiting']=waiting
                    ids=set(work_obligations.allowed(requested,waiting))
                    if stage!='translate' and limited:
                        ids-=set(limited['pieces'])
                        settled={k:v for k,v in settled.items() if k in ids}
                saved_text=stage in ('resolve','apply') and chapter_products.pending(row)
                if not saved_text and not ids and waiting and stage!='translate':
                    with store.lock,store.db:review_reuse.finish(store,run,row,settled)
                    continue
                if not saved_text and ids and ids<=settled.keys():
                    with store.lock,store.db:review_reuse.finish(store,run,row,settled)
                    continue
                if not saved_text and (settled or waiting) and row['review'] and stage in ('audit','recheck','resolve','apply'):
                    import checkpoint_artifacts
                    review=store.db.execute('SELECT snapshot,data FROM chapter_reviews WHERE id=?',(row['review'],)).fetchone()
                    snap=json.loads(review['snapshot'])
                    if waiting.keys() & snap.get('_sources',{}).keys() or set(settled)&set(chapter_review.units(snap)):
                        with store.lock,store.db:
                            combined=dict(snap.get('_reused_units',{}),**settled)
                            try:
                                if waiting.keys() & snap.get('_sources',{}).keys():
                                    raise Conflict('已保存的上下文包含新的人工待確認內容')
                                artifact=checkpoint_artifacts.derive(store,dict(row,snapshot=review['snapshot'],data=review['data']),list(ids-combined.keys()),combined)
                            except Conflict:
                                # Changed finalized prose is readonly context, not an
                                # old model input. Replan only the remaining units.
                                import analysis_windows
                                analysis_windows.retire_for_protection(store,id,row['chapter'],force=True)
                                store.db.execute("UPDATE pipeline_chapters SET stage='understand',review=NULL,audit=NULL,recheck=NULL,job=NULL WHERE run=? AND chapter=?",(id,row['chapter']))
                                continue
                            row['review']=checkpoint_artifacts.materialize(store,artifact)
                            store.db.execute('UPDATE pipeline_chapters SET review=?,job=NULL WHERE run=? AND chapter=?',(row['review'],id,row['chapter']))
                            row['job']=None
                if stage=='apply':apply_result(store,run,row);continue
                if stage=='understand':
                    with store.lock,store.db:
                        if waiting or settled:
                            import analysis_windows
                            if analysis_windows.retire_for_protection(store,id,row['chapter'],waiting=waiting,settled=settled):
                                store.db.execute('UPDATE pipeline_chapters SET job=NULL WHERE run=? AND chapter=?',(id,row['chapter']))
                                row['job']=None
                        saved_job=store.db.execute('SELECT state,config FROM jobs WHERE id=?',(row['job'],)).fetchone() if row['job'] else None
                        checkpoint=saved_job and saved_job['state']=='completed' and json.loads(saved_job['config']).get('_pipeline_stage')=='understand'
                        import reuse_plan
                        plan=reuse_plan.build(store,run,row['chapter'])
                        row['_waiting']=plan['waiting']
                        reused=review_reuse.apply_prepared(store,plan['reused'] if plan else {})
                        if plan['checkpoint'] and not checkpoint:
                            cp=dict(plan['checkpoint'])
                            if cp.pop('artifact',None):
                                import checkpoint_artifacts
                                cp['review']=checkpoint_artifacts.materialize(store,plan['checkpoint']['artifact'])
                            store.db.execute("UPDATE pipeline_chapters SET stage=?,review=?,audit=?,recheck=?,job=NULL,state='pending' WHERE run=? AND chapter=?",(plan['next_stage'],cp['review'],cp['audit'],cp['recheck'],id,row['chapter']))
                            store.event('pipeline.checkpoint_reused',{'run':id,'chapter':row['chapter'],'stage':plan['next_stage'],**cp})
                            continue
                        if ids and ids<=reused.keys():
                            review_reuse.finish(store,run,row,reused);continue
                        row['_reused_units']=reused
                        if plan.get('carry'):
                            plan['reused']=reused
                            row['_fresh']=plan['fresh']
                if stage=='understand' and row.get('_fresh')==[]:
                    result=None  # All analysis has durable receipts.
                else:
                    result=json.loads(row[stage]) if stage in ('audit','recheck') and row[stage] else execute(run,row,runtime['profiles'])
                if result is False:continue # Paused between durable stage windows.
                with store.lock,store.db:
                    store.db.execute("UPDATE book_pipelines SET error=NULL WHERE id=?",(id,))
                    if stage=='understand' and plan.get('carry'):
                        import scope_checkpoint
                        result=scope_checkpoint.combine(store,run,row,plan,result)
                    import chapter_routes
                    local=chapter_routes.local(runtime['profiles'],row['chapter'])
                    partial=limited and stage=='translate' and set(limited['units'])==set(limited['pieces'])
                    if local or partial:
                        language=runtime['profiles']['chapter_languages'][str(row['chapter'])] if local else None
                        chapter_routes.finish(store,run,row,language)
                        # A local or paragraph-only chapter ends here. Apply the requested
                        # stop before another chapter without inventing a review stage.
                        policy=workflow_policy.normalize(json.loads(run['config']).get('workflow'))
                        if (stage=='translate' and 'draft' in policy.get('pause_at', ()) and ids-set(settled)
                                and store.db.execute("SELECT 1 FROM pipeline_chapters WHERE run=? AND stage!='done' LIMIT 1",
                                                     (id,)).fetchone()):
                            note=f"指定停點｜已處理{chapter_labels.quoted(store,run['book'],row['chapter'])}所選段落，確認後再接續下一章。"
                            store.db.execute("UPDATE book_pipelines SET state='paused',error=? WHERE id=?",(note,id))
                            store.event('pipeline.manual_stop',dict(run=id,chapter=row['chapter'],stage=stage))
                            return
                        continue
                    sequence=workflow_policy.stages(json.loads(run['config']).get('workflow'));nxt=sequence[sequence.index(stage)+1];updates={'understand':'review','audit':'audit','recheck':'recheck'}
                    if stage in updates:store.db.execute(f'UPDATE pipeline_chapters SET {updates[stage]}=? WHERE run=? AND chapter=?',(result if stage=='understand' else dumps(result),id,row['chapter']))
                    store.db.execute("UPDATE pipeline_chapters SET stage=?,state='pending',error=NULL WHERE run=? AND chapter=?",(nxt,id,row['chapter']))
                    import manual_review
                    reason=manual_review.stop_reason(store,run,row['chapter'],stage,ids-set(settled),result)
                    if reason:
                        store.db.execute("UPDATE book_pipelines SET state='paused',error=? WHERE id=?",('指定停點｜'+reason,id))
                        store.event('pipeline.manual_stop',dict(run=id,chapter=row['chapter'],stage=stage))
                        return
            except Conflict as e:
                with store.lock,store.db:
                    if route:
                        import repair_policy
                        if repair_policy.blocked(store,id):
                            store.db.execute("UPDATE book_pipelines SET state='paused',error=? WHERE id=?",('派送結果待確認，請先檢查派送紀錄。',id))
                            return
                    store.db.execute("UPDATE pipeline_chapters SET stage='done',state='needs_attention',error=? WHERE run=? AND chapter=?",(str(e),id,row['chapter']))
            except Exception as e:
                with store.lock,store.db:
                    store.db.execute("UPDATE pipeline_chapters SET state='failed',error=? WHERE run=? AND chapter=?",(str(e)[:600],id,row['chapter']))
                    store.db.execute("UPDATE book_pipelines SET state='paused',error=? WHERE id=?",(str(e)[:600],id))
                return
        with store.lock,store.db:store.db.execute("UPDATE book_pipelines SET state='paused' WHERE id=? AND state='pausing'",(id,))
    finally:runtime.pop('profiles',None)

def change_policy(store,id,body,apply=False):
    """Preview and commit a paused run policy revision without dispatching a model."""
    import reuse_plan,checkpoint_artifacts,repair_policy
    from reuse_evidence import fingerprint
    import progress_cache
    from planning_inputs import BookInputs
    with store.atomic_write() if apply else progress_cache.snapshot(store):
        saved=store.db.execute('SELECT * FROM book_pipelines WHERE id=?',(id,)).fetchone()
        if not saved or saved['state']!='paused':raise Conflict('請先暫停並等待目前階段完成，再變更審查方式')
        if id in RUNTIME and RUNTIME[id]['thread'].is_alive():raise Conflict('目前階段仍在收尾')
        if store.db.execute("SELECT 1 FROM jobs WHERE book=? AND state IN ('running','queued','paused')",(saved['book'],)).fetchone():raise Conflict('仍有模型工作進行中')
        if repair_policy.blocked(store,id):
            raise Conflict('這項工作仍有派送結果未知或待驗證，請先檢查派送紀錄再變更審查方式')
        old=json.loads(saved['config']);new=copy.deepcopy(old)
        previous=workflow_policy.normalize(old.get('workflow'))
        requested=body.get('workflow')
        if not isinstance(requested,dict):raise ValueError('請指定審查方式')
        # A mode-only change must not reset disabled checks, sampling or stops.
        if set(requested)=={'review_mode'}:
            requested=workflow_policy.switch(previous,requested['review_mode'])
        new['workflow']=workflow_policy.normalize(requested)
        if new['workflow']['review_mode']=='machine':
            remembered=workflow_policy.switch(previous,'machine').get('human_confirmation')
            if remembered:new['workflow']['human_confirmation']=remembered
        if any(new['workflow'].get(k)!=previous.get(k) for k in ('audit','recheck','sampling')):raise ValueError('此處只變更審查方式；檢查階段請在新工作設定')
        if new['translation'].get('draft_policy','reuse')!='reuse':
            new['translation']['draft_policy']='reuse'
        language=store.db.execute('SELECT language FROM books WHERE id=?',(saved['book'],)).fetchone()[0]
        validate_profiles(new,language)
        inputs=BookInputs(store,saved['book'])
        planned=[];preview_run={'id':'policy-preview','book':saved['book'],'config':dumps(new)}
        for row in store.rows('SELECT * FROM pipeline_chapters WHERE run=? ORDER BY chapter',(id,)):
            import chapter_routes
            if not chapter_routes.local(new,row['chapter']):
                preview_run['_repair_selection']=repair_policy.selection(store,row,previous,new['workflow'])
                plan=reuse_plan.build(store,preview_run,row['chapter'],book_inputs=inputs)
                plan['repair_changes']=repair_policy.changes(store,row,plan,previous,new['workflow'])
                planned.append((row,plan))
        token=fingerprint([id,repair_policy.revision(store,id),old,new,planned])
        import manual_review
        summary={'preview_revision':token,'chapters':[dict(reuse_plan.public(p),
            impact=manual_review.impact(p,previous,new['workflow']),
            repairs=[{k:v for k,v in change.items() if k not in ('attempt','basis')}
                     for change in p['repair_changes']]) for _,p in planned],
            'previous_workflow':previous,
            'workflow':new['workflow'],'message':'沿用已有初稿與有效結果；不重新翻譯人工定案內容。儲存後保持暫停，按繼續才呼叫模型。'}
        if not apply:return summary
        if body.get('preview_revision')!=token:raise Conflict('稿件或設定已變更，請重新預覽')
        policy_id=uid()
        store.db.execute('INSERT INTO pipeline_policy_changes VALUES(?,?,?,?,?)',(policy_id,id,dumps(old),dumps(new),time.time()))
        store.db.execute('UPDATE book_pipelines SET config=?,error=NULL WHERE id=?',(dumps(new),id))
        for row,plan in planned:
            if (row['stage']=='done' and row['result'] and not plan['targets']
                    and not plan['drafts']['translate'] and not plan.get('repair_changes')
                    and not any(e.get('pending_candidate') for e in plan['reused'].values())
                    and plan['next_stage'] in ('done','await_human')):
                # Keep applied revisions, checks and the historical memory receipt intact.
                current=json.loads(row['result'])
                old_pending=set(current.get('pending_units',[]))-set(current.get('personal_only',[]))
                old_pending.difference_update(current.pop('coverage_holds',{}))
                old_pending.difference_update(k for k,v in plan['reused'].items()
                                              if v.get('completion_basis')=='human_verified')
                held=plan['waiting']
                current['waiting_reasons']=held
                current['awaiting_confirmation']=list(held)
                due=list(plan['personal_due'])
                if manual_review.every(new['workflow']):
                    due.extend(k for k in held if k not in plan['draft_only'] and k not in due)
                current['personal_only']=[key for key in due if key not in old_pending]
                current['personal_review']=due
                current['pending_units']=list(dict.fromkeys([k for k in current.get('pending_units',[]) if k in old_pending]+due))
                work_obligations.retain_coverage(current,plan['reused'],new['workflow'])
                current['workflow']=new['workflow']
                current['review_mode']=new['workflow']['review_mode']
                state=('needs_attention' if held or current['pending_units'] or current.get('locked')
                       else 'completed_with_warnings' if current.get('pending_relationships') or current.get('machine_warnings')
                       else 'completed')
                store.db.execute("UPDATE pipeline_chapters SET state=?,result=? WHERE run=? AND chapter=?",
                                 (state,dumps(current),id,row['chapter']))
                continue
            if chapter_products.pending(row):
                # Already applied text is durable. Human mode ends automatic
                # graph dispatch and hands unresolved claims to the reviewer.
                if new['workflow']['review_mode']=='human':
                    store.db.execute("UPDATE pipeline_chapters SET stage='apply',state='pending',job=NULL,error=NULL WHERE run=? AND chapter=?",(id,row['chapter']))
                continue
            # Retain historical calls and candidates; only move the execution cursor.
            cp=plan.get('checkpoint');stage='translate' if plan['drafts']['translate'] else plan['next_stage']
            if plan.get('carry'):stage='understand'
            if stage in ('done','await_human'):
                # Keep the original result, checks and adoption basis for a
                # completed chapter. A changed limit cannot demote its evidence.
                if (row['stage']=='done' and stage=='done' and row['result']
                        and previous['review_mode']==new['workflow']['review_mode']=='machine'
                        and not any(v.get('pending_candidate') for v in plan['reused'].values())):
                    continue
                if any(v.get('pending_candidate') for v in plan['reused'].values()) and row['review']:
                    store.db.execute("UPDATE pipeline_chapters SET stage='apply',state='pending',job=NULL,result=NULL,error=NULL WHERE run=? AND chapter=?",(id,row['chapter']))
                    continue
                review_reuse.finish(store,dict(saved,config=dumps(new)),row,plan['reused']);continue
            review=checkpoint_artifacts.materialize(store,cp['artifact']) if cp and cp.get('artifact') else cp['review'] if cp else None
            repair_policy.commit(store,plan['repair_changes'],policy_id,review)
            store.db.execute("UPDATE pipeline_chapters SET stage=?,state='pending',review=?,audit=?,recheck=?,job=NULL,result=NULL,error=NULL WHERE run=? AND chapter=?",(stage,review,cp['audit'] if cp else None,cp['recheck'] if cp else None,id,row['chapter']))
        store.event('pipeline.policy_changed',{'run':id,'before':previous,'after':new['workflow']})
        return dict(summary,saved=True)


def action(store,id,action,*,before=None):
    with store.lock,store.db:
        r=store.db.execute('SELECT state FROM book_pipelines WHERE id=?',(id,)).fetchone()
        if not r:raise ValueError('流程不存在')
        if action in ('pause_volume','clear_volume_pause'):
            if r['state']!='running':raise Conflict('工作已暫停或結束，請確認進度')
            if action=='pause_volume' and type(before) is not int:raise ValueError('請指定下一卷起點')
            return volume_handoff.set_pause(store,id,before if action=='pause_volume' else None)
        if action not in ('pause','cancel','skip'):raise ValueError('流程操作無效')
        if r['state'] not in ('running','pausing','paused'):raise Conflict('此流程已結束')
        runtime=RUNTIME.get(id)
        if action in ('skip','cancel') and runtime and runtime['thread'].is_alive():raise Conflict('目前階段仍在執行，請等候暫停完成')
        if action=='skip':
            if r['state']!='paused':raise Conflict('請先暫停再略過失敗章節')
            volume_handoff.require_resolved(store,id)
            row=store.db.execute("SELECT chapter FROM pipeline_chapters WHERE run=? AND stage!='done' ORDER BY chapter LIMIT 1",(id,)).fetchone()
            if row:store.db.execute("UPDATE pipeline_chapters SET stage='done',state='needs_attention',error='使用者略過，保留現有稿' WHERE run=? AND chapter=?",(id,row[0]))
            return
        if action=='cancel' and r['state'] in ('running','pausing'):raise Conflict('請先暫停，等本階段完成再取消')
        if id in RUNTIME:RUNTIME[id]['stop'].set()
        store.db.execute('UPDATE book_pipelines SET state=? WHERE id=?',('cancelled' if action=='cancel' else 'pausing' if r['state'] in ('running','pausing') else 'paused',id))
