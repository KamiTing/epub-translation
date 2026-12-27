"""Whole-unit long-analysis windows and provenance-preserving synthesis input."""
from fact_refs import alias_claim
import copy,json,scene_analysis
import chapter_review,person_context,stage_windows
from review_context import digest
from input_integrity import InputBlocked
from store import Conflict,dumps,uid

WINDOW_INSTRUCTION='本次只分析 analysis_window.target_unit_ids，鄰文只供理解。不要宣稱已讀完整章；patches 只能修改本窗口負責的區塊。人物與稱呼仍是待核對候選，相同表記不代表同一人。完整保留支持 Claim 的原文證據。'
SYNTHESIS_INSTRUCTION='以下是逐窗分析結果，尚未經獨立審核。window 報告不是原文事實。window_id 加局部 ID 才是唯一識別；同名不可直接合併。依原文證據整合大綱、身分、稱呼及跨窗關係，必要時回查授權原文。各窗口的正文修正由程式另行保存，這一步 patches 必須空陣列；不得丟棄或重寫窗口修正。無法確認的同人或關係留 uncertainties，後續仍須審核。'
COVERAGE_INSTRUCTION='另回傳 analysis_coverage 陣列，對 analysis_reports 中每個 claims.id 恰好列一筆 {source_claim_id,disposition,claim_refs,reason}。disposition 為 carried（由本次輸出 claims 承接）、deferred（尚不能確認）、unsupported（證據不支持）。carried 的 claim_refs 必須引用本次輸出主張 ID，其他為空陣列；reason 必須說明理由。不得默默省略輸入主張。承接只是待審提案，不是核准；未承接的原始資料仍由程式保留。'

def scope(snapshot,selected,*,include_neighbors=True):
    original=chapter_review.units(snapshot);selected=set(selected)
    if not selected or not selected<=original.keys():raise ValueError('長篇窗口範圍無效')
    from review_reuse import adjacent_sources
    # The host-only ranking pool is read-only. Each window gets its own
    # selected quotes. Never mutate the pool by editing a window.
    result=copy.deepcopy(snapshot,{id(snapshot[k]):snapshot[k] for k in ('_reference_pool','_knowledge_pool') if k in snapshot})
    order=list(original)
    neighbors=adjacent_sources(snapshot,selected) if include_neighbors else set()
    neighbors=scene_analysis.neighborhood(snapshot,selected,neighbors)
    result['readonly_context']=copy.deepcopy(snapshot.get('readonly_context',[]))
    for chapter in result['draft_chapters']:
        rows=chapter['units'];chapter['units']=[u for u in rows if u['unit_id'] in selected]
        background=[u for u in rows if u['unit_id'] in neighbors]
        if background:result['readonly_context'].append(dict(chapter,units=background))
    seen=set(selected);readonly=[]
    for chapter in result['readonly_context']:
        rows=[]
        for u in chapter['units']:
            if u['unit_id'] in neighbors and u['unit_id'] not in seen:rows.append(u);seen.add(u['unit_id'])
        if rows:readonly.append(dict(chapter,units=rows))
    result['readonly_context']=readonly
    result['draft_chapters']=[c for c in result['draft_chapters'] if c['units']]
    result['automatic_flags']=[r for r in result.get('automatic_flags',[]) if r['unit_id'] in selected]
    for key in ('_render','transport_version','_context_plan','_person_manifest'):result.pop(key,None)
    involved=[*chapter_review.units(result).values(),*(u for c in readonly for u in c['units'])]
    result['_window_basis']={u['unit_id']:{k:u[k] for k in ('revision','version')} for u in involved}
    result['analysis_window']={'version':'analysis_window.v1','target_unit_ids':[uid for uid in order if uid in selected],
                               'readonly_unit_ids':[uid for uid in snapshot['_sources'] if uid in neighbors],'ownership':'patches_only_in_target_units'}
    if not include_neighbors:
        result['analysis_window']['neighbor_context']='此窗口僅含負責段落，必要鄰文可依原文回查權限補讀。'
    result['sample']={'method':'本窗口負責區塊的完整原文；不代表整章覆蓋',
                      'unit_ids':[uid for uid in order if uid in selected],
                      'total_units':len(order),'coverage':len(selected)/len(order)}
    if result.get('_volume_signal'):
        from volume_plan import INSTRUCTION
        result['output_contract']=result['output_contract'].replace(INSTRUCTION,'')
    if WINDOW_INSTRUCTION not in result['output_contract']:
        result['output_contract']+='\n'+WINDOW_INSTRUCTION
    scene_analysis.project(result)
    person_context.attach(None,None,result,'understand')
    return result

def fit_optional(packet,config):
    if stage_windows.fits(packet,config):
        return packet
    while packet.get('prior_examples'):
        import reference_examples
        packet=reference_examples.shrink(packet)
        if stage_windows.fits(packet,config):
            return packet
    if packet.get('_volume_signal'):
        from volume_plan import INSTRUCTION
        plain=dict(packet,output_contract=packet['output_contract'].replace(INSTRUCTION,''))
        plain.pop('_volume_signal')
        if stage_windows.fits(plain,config):
            return plain
    return None

def plan(snapshot,config):
    if snapshot.get('mode')!='combined':raise ValueError('長篇分窗需要合併理解契約')
    whole=fit_optional(snapshot,config)
    if whole is not None:return [whole]
    return scene_analysis.plan(snapshot,config,scope,fit_optional)


def report(window_id,snapshot,result):
    """Namespace typed IDs; never rewrite free-form text that happens to match."""
    facts=result.get('fact_graph')
    if not facts:raise InputBlocked('分窗整合需要具備 Claim／原文證據的 v3 回覆，舊 v2 結果保留但不能假裝有跨窗依據')
    graph=result['entity_graph'];prefix=window_id+':'
    ids={kind:{r['id']:prefix+kind+':'+r['id'] for r in rows} for kind,rows in
         (('entity',graph['entities']),('claim',facts['claims']),('evidence',facts['evidence']),('summary',facts['summary_sentences']))}
    entities=[]
    for e in graph['entities']:
        item=copy.deepcopy(e);item['id']=ids['entity'][e['id']]
        item['claim_refs']=[ids['claim'][cid] for cid in facts['entity_dependencies'][e['id']]];entities.append(item)
    claims=[]
    opposing={r['claim_id']:r for r in result.get('counter_evidence',[])}
    for c in facts['claims']:
        item=copy.deepcopy(c)
        if c['id'] in opposing:
            entry=opposing[c['id']]
            item['counter_evidence_refs']=[ids['evidence'][ev] for ev in entry['evidence_refs']]
            item['counter_reason']=entry['reason']
        item['id']=ids['claim'][c['id']]
        for key in ('subject','object'):item[key]=ids['entity'].get(c[key],c[key])
        item['evidence_refs']=[ids['evidence'][ev] for ev in c['evidence_refs']];claims.append(item)
    aliases=[]
    for a in graph['aliases']:
        item=copy.deepcopy(a);item['entity_id']=ids['entity'][a['entity_id']]
        item['identity_claim_ref']=ids['claim'][alias_claim(facts,a)];aliases.append(item)
    relations=[]
    from store import dumps
    for r in graph['relations']:
        item=copy.deepcopy(r)
        for key in ('subject_id','object_id'):item[key]=ids['entity'][r[key]]
        item['claim_ref']=ids['claim'][facts['relation_claims'][dumps([r['subject_id'],r['predicate'],r['object_id']])]];relations.append(item)
    result={'window_id':window_id,'target_unit_ids':list(chapter_review.units(snapshot)),
            'entities':entities,'aliases':aliases,'relations':relations,'claims':claims,
            'evidence':[dict(e,id=ids['evidence'][e['id']]) for e in facts['evidence']],
            'summary_sentences':[dict(s,id=ids['summary'][s['id']],claim_refs=[ids['claim'][c] for c in s['claim_refs']]) for s in facts['summary_sentences']],
            'uncertainties':result['context'].get('uncertainties',''),
            'deferred_claim_count':result.get('analysis_provenance',{}).get('deferred_claim_count',0),
            'patch_units':[{'unit_id':c['unit_id'],'candidate_hash':digest(c['text'])} for c in result['candidates']],
            'approval':'unreviewed_window_proposal'}
    result['content_hash']=digest(result)
    return result

def collect_candidates(parent,windows):
    """Every unit has one owner; read-only background grants no write access."""
    from analysis_fragments import collapse
    windows=collapse(parent,windows)
    expected=set(chapter_review.units(parent));covered=set();candidates=[]
    for snapshot,result in windows:
        owned=set(chapter_review.units(snapshot))
        if not owned or covered&owned or not owned<=expected:raise Conflict('長篇分窗責任範圍重複或越界')
        for uid in owned:
            original=chapter_review.units(parent)[uid];part=chapter_review.units(snapshot)[uid]
            if any(original.get(k)!=part.get(k) for k in ('revision','version','editable_translation')) or parent['_sources'][uid]!=snapshot['_sources'][uid]:raise Conflict('長篇分窗的原文或初稿基準已變更')
        seen=set()
        for candidate in result['candidates']:
            uid=candidate['unit_id']
            if uid not in owned or uid in seen:raise Conflict('窗口修正超出責任範圍或重複')
            seen.add(uid);candidates.append(copy.deepcopy(candidate))
        covered|=owned
    if covered!=expected:raise InputBlocked('尚有長篇窗口未完成，不能整合成全章結果')
    return candidates

def setup(store):
    stage_windows.setup(store)
    store.db.execute('CREATE TABLE IF NOT EXISTS fragment_reviews(id TEXT PRIMARY KEY,data TEXT)')
    store.db.execute('CREATE TABLE IF NOT EXISTS analysis_plans(id TEXT PRIMARY KEY,run TEXT,chapter INTEGER,parent TEXT,result TEXT,UNIQUE(run,chapter))')
    store.db.execute('CREATE TABLE IF NOT EXISTS analysis_levels(plan TEXT,level INTEGER,ordinals TEXT,input_bytes INTEGER,PRIMARY KEY(plan,level))')

def retire_for_protection(store, run, chapter, *, waiting=(), settled=(), force=False):
    """Keep immutable windows and detach only the active cursor on a scope change."""
    setup(store)
    active = store.db.execute('SELECT id,parent FROM analysis_plans WHERE run=? AND chapter=?',
                              (run, chapter)).fetchone()
    if not active:
        return False
    pid,raw = active
    parent = json.loads(raw)
    if not force and not (set(waiting).intersection(parent.get('_sources', {}))
                          or set(settled).intersection(chapter_review.units(parent))):
        return False
    import dispatch_state
    for job, in store.db.execute("""SELECT t.job FROM stage_tasks t JOIN stage_window_plans p
            ON p.id=t.plan WHERE p.run=? AND p.chapter=? AND t.job IS NOT NULL AND t.state!='completed'""",
            (run, chapter)):
        dispatch_state.require_job_ready(store, job)
    # The original run and all tasks remain linked through stage_window_plans.
    # Do not return the old result, even if it was committed just before pause.
    store.db.execute('UPDATE analysis_plans SET run=? WHERE id=? AND run=?',
                     ('retired:'+pid, pid, run))
    store.event('pipeline.analysis_scope_changed', dict(run=run, chapter=chapter, previous_plan=pid))
    return True


def create(store,run,chapter,snapshot,config,*,reuse=False):
    setup(store)
    previous=store.db.execute('SELECT id FROM analysis_plans WHERE run=? AND chapter=?',(run,chapter)).fetchone()
    if previous:return previous[0]
    import analysis_resume
    resume=analysis_resume.previous(store,chapter,snapshot,config,run) if reuse else None
    packets=resume['packets'] if resume else plan(snapshot,config)
    pid='analysis:'+uid()
    if resume and '_memory_catalog' in resume:
        # All retained packets belong to this frozen, revalidated catalogue.
        snapshot=dict(snapshot,_memory_catalog=resume['_memory_catalog'])
    snapshot=dict(packets[0] if len(packets)==1 and not packets[0].get('_analysis_fragment') else snapshot)
    snapshot.pop('_knowledge_pool',None)
    snapshot.pop('_reference_pool',None)
    pins=[]
    for packet in packets:
        packet.pop('_knowledge_pool',None)
        packet.pop('_reference_pool',None)
        for pin in packet.get('_reference_pins',[]):
            if pin not in pins:pins.append(pin)
    if len(packets)>1 or packets[0].get('_analysis_fragment'):
        snapshot.pop('prior_examples',None)
        snapshot.pop('approved_series_forms',None)
        snapshot.pop('_reference_pins',None)
        if pins:snapshot['_reference_pins']=pins
    store.db.execute('INSERT INTO analysis_plans VALUES(?,?,?,?,NULL)',(pid,run,chapter,dumps(snapshot)))
    data={'version':'analysis_windows.v2','windows':len(packets),'source_ordinals':list(range(len(packets))),
          'source_basis':{key:{'source_sha256':snapshot['_sources'][key]['source_sha256'],'revision':u['revision'],'version':u['version']} for key,u in chapter_review.units(snapshot).items()}}
    if resume:
        data.update(prior=resume['prior'],retained_windows={str(i):r['request'] for i,r in resume['saved'].items()})
    store.db.execute('INSERT INTO stage_window_plans VALUES(?,?,?,?,?,?)',(pid,run,chapter,'understand','',dumps(data)))
    for n,packet in enumerate(packets):
        if len(packets)>1:packet['_analysis_intermediate']=True
        saved=resume and resume['saved'].get(n)
        if saved:
            store.db.execute("INSERT INTO stage_tasks VALUES(?,?,?,'completed',?,?)",
                             (pid,n,dumps(packet),saved['job'],saved['result']))
        else:
            store.db.execute("INSERT INTO stage_tasks VALUES(?,?,?,'pending',NULL,NULL)",(pid,n,dumps(packet)))
    if len(packets)>1 or packets[0].get('_analysis_fragment'):store.db.execute("INSERT INTO stage_tasks VALUES(?,?,NULL,'pending',NULL,NULL)",(pid,len(packets)))
    return pid

def completed_windows(store,pid):
    rows=store.rows('SELECT ordinal,snapshot,state,result FROM stage_tasks WHERE plan=? ORDER BY ordinal',(pid,))
    data=json.loads(store.db.execute('SELECT data FROM stage_window_plans WHERE id=?',(pid,)).fetchone()[0])
    ordinals=data.get('source_ordinals',list(range(data['windows'])))
    by_id={r['ordinal']:r for r in rows}
    windows=[]
    for ordinal in ordinals:
        row=by_id.get(ordinal)
        if not row:raise InputBlocked('長篇窗口清單不完整')
        if row['state']!='completed' or not row['result']:raise InputBlocked('長篇窗口尚未全部保存')
        review_id=json.loads(row['result'])['review_id']
        saved=store.db.execute('SELECT data FROM chapter_reviews WHERE id=? UNION ALL SELECT data FROM fragment_reviews WHERE id=?',(review_id,review_id)).fetchone()
        if not saved:raise InputBlocked('長篇窗口回執指向遺失的結果')
        windows.append((json.loads(row['snapshot']),json.loads(saved[0])))
    if len(windows)!=len(ordinals):raise InputBlocked('長篇窗口清單不完整')
    return windows

def split_failed(store,pid,ordinal):
    """Replace only an unsaved source window; completed siblings stay immutable."""
    data=json.loads(store.db.execute('SELECT data FROM stage_window_plans WHERE id=?',(pid,)).fetchone()[0])
    source_ordinals=data.get('source_ordinals',list(range(data['windows'])))
    if ordinal not in source_ordinals:return False
    row=store.db.execute('SELECT snapshot,state FROM stage_tasks WHERE plan=? AND ordinal=?',(pid,ordinal)).fetchone()
    if not row or row['state']=='completed':return False
    snapshot=json.loads(row['snapshot']);owned=list(chapter_review.units(snapshot))
    if not owned:return False
    if store.db.execute('SELECT 1 FROM analysis_levels WHERE plan=?',(pid,)).fetchone():raise Conflict('已開始整合的來源窗口不可重新切分')
    import memory_context
    if len(owned)==1:
        import analysis_fragments
        parent=json.loads(store.db.execute('SELECT parent FROM analysis_plans WHERE id=?',(pid,)).fetchone()[0])
        unit_id=owned[0]
        if not parent['_sources'][unit_id].get('part_alignment',{}).get('spans'):
            return False
        memory_context.reload_pool(store,parent)
        isolated=scope(parent,owned,include_neighbors=False)
        if snapshot.get('prior_examples') or snapshot.get('approved_series_forms'):
            for field in ('prior_examples','approved_series_forms','_reference_pins'):
                if field in snapshot:isolated[field]=snapshot[field]
        unit=chapter_review.units(isolated)[unit_id]
        bounds=snapshot.get('_analysis_fragment') or {k:[0,len(unit[f])] for k,f in zip(analysis_fragments.KEYS,analysis_fragments.FIELDS)}
        children=analysis_fragments.packets(isolated,unit_id,{},bisect_range=bounds)
        if not children:return False
    else:
        memory_context.reload_pool(store,snapshot)
        middle=scene_analysis.split_at(snapshot,owned)
        children=[scope(snapshot,owned[:middle]),scope(snapshot,owned[middle:])]
    start=store.db.execute('SELECT COALESCE(MAX(ordinal),-1)+1 FROM stage_tasks WHERE plan=?',(pid,)).fetchone()[0]
    for child in children:
        child.pop('_knowledge_pool',None)
        child['_analysis_intermediate']=True
    for i,child in enumerate(children):store.db.execute("INSERT INTO stage_tasks VALUES(?,?,?,'pending',NULL,NULL)",(pid,start+i,dumps(child)))
    position=source_ordinals.index(ordinal)
    source_ordinals[position:position+1]=[start,start+1]
    data.update(source_ordinals=source_ordinals,windows=len(source_ordinals))
    if snapshot.get('_reference_pins'):
        parent=json.loads(store.db.execute('SELECT parent FROM analysis_plans WHERE id=?',(pid,)).fetchone()[0])
        pins=[]
        for r in store.rows('SELECT ordinal,snapshot FROM stage_tasks WHERE plan=?',(pid,)):
            if r['ordinal'] in source_ordinals:
                for pin in json.loads(r['snapshot']).get('_reference_pins',[]):
                    if pin not in pins:pins.append(pin)
        parent.pop('prior_examples',None)
        parent.pop('approved_series_forms',None)
        parent.pop('_reference_pins',None)
        if pins:parent['_reference_pins']=pins
        store.db.execute('UPDATE analysis_plans SET parent=? WHERE id=?',(dumps(parent),pid))
    data.setdefault('replans',[]).append({'parent':ordinal,'children':[start,start+1],'reason':'output_truncated'})
    store.db.execute('UPDATE stage_window_plans SET data=? WHERE id=?',(dumps(data),pid))
    store.db.execute("UPDATE stage_tasks SET state='superseded' WHERE plan=? AND ordinal=?",(pid,ordinal))
    return True

def synthesis(store,pid,config):
    stage_windows.verify(store,pid)
    parent=json.loads(store.db.execute('SELECT parent FROM analysis_plans WHERE id=?',(pid,)).fetchone()[0])
    windows=completed_windows(store,pid)
    collect_candidates(parent,windows)
    reports=[report(str(n),snap,result) for n,(snap,result) in enumerate(windows)]
    packet=synthesis_packet(parent,pid,reports)
    packet=fit_optional(packet,config)
    if packet is None:raise InputBlocked('窗口報告整合超過預算，已完成窗口保留；需要分層整合，未截斷或重新呼叫窗口模型')
    return packet

def synthesis_packet(parent,pid,reports,node=None):
    packet=copy.deepcopy(parent)
    packet.pop('_reference_pool',None)
    packet.pop('prior_examples',None)
    packet.pop('approved_series_forms',None)
    for chapter in packet['draft_chapters']:chapter['units']=[]
    for key in ('_render','transport_version','_person_manifest','_context_plan','readonly_context','person_context','source_name_candidates','_source_name_occurrences','automatic_flags','sample'):
        packet.pop(key,None)
    # Use the reports to select the necessary background. A partial
    # synthesis never requests the whole chapter's previous summary.
    packet.pop('scene_context',None)
    if packet.get('_scene_index'):
        scene_analysis.relevant(packet,'\n'.join(e['quote'] for r in reports for e in r['evidence']))
    packet['analysis_reports']=reports
    # Names in summaries are proposals too. Do not expose other windows' prose.
    import name_policy
    policy=name_policy.synthesis(parent,reports)
    if policy:packet['person_context']=policy
    packet['analysis_window']={'version':'analysis_synthesis.v1','target_unit_ids':[],
        'recoverable_source_ids':list(chapter_review.units(parent)),'ownership':'graph_only_no_patches',
        'coverage':'窗口報告及其證據；不是整章原文已讀取的宣告'}
    packet['_analysis_plan']=pid
    if node is not None:
        packet['_analysis_node']=node
        packet['analysis_window']['level']=node['level']
        packet['analysis_window']['final']=node['final']
        packet['analysis_window']['coverage_required']=True
    packet['_window_basis']={key:{k:u[k] for k in ('revision','version')} for key,u in chapter_review.units(parent).items()}
    if node and not node['final'] and packet.get('_volume_signal'):
        from volume_plan import INSTRUCTION
        packet['output_contract']=packet['output_contract'].replace(INSTRUCTION,'')
    packet['output_contract']+='\n'+SYNTHESIS_INSTRUCTION
    if any(c.get('counter_evidence_refs') for r in reports for c in r['claims']):
        packet['output_contract']+='\n有 counter_evidence_refs 的主張尚有反證，只能 deferred 或 unsupported，不能直接承接成事實。'
    if any('readonly_claims' in r for r in reports):
        packet['output_contract']+='\nreadonly_claims 是其他片段負責的身分或摘要依據，可供理解。analysis_coverage 只列各報告 claims 中的主張。'
    if node is not None:packet['output_contract']+='\n'+COVERAGE_INSTRUCTION
    return packet

def next_task(store,pid,config):
    """Append an immutable reduction level only after all its children commit."""
    setup(store);stage_windows.verify(store,pid)
    tasks=store.rows('SELECT * FROM stage_tasks WHERE plan=? ORDER BY ordinal',(pid,))
    data=json.loads(store.db.execute('SELECT data FROM stage_window_plans WHERE id=?',(pid,)).fetchone()[0])
    count=data['windows'];source_ordinals=data.get('source_ordinals',list(range(count)))
    order={v:i for i,v in enumerate(source_ordinals)}
    for task in sorted(tasks,key=lambda t:order.get(t['ordinal'],count+t['ordinal'])):
        if task['state'] not in ('completed','superseded') and task['snapshot'] is not None:
            return scene_analysis.bridge(store,pid,task,config)
    if count==1 and not json.loads(tasks[0]['snapshot']).get('_analysis_fragment'):return None
    # Existing single-level requests retain their old output contract on resume.
    for task in reversed(tasks):
        if task['state']=='completed' and task['snapshot']:
            packet=json.loads(task['snapshot'])
            if packet.get('_analysis_plan') and packet.get('_analysis_node',{}).get('final',True):return None
    previous=store.db.execute('SELECT * FROM analysis_levels WHERE plan=? ORDER BY level DESC LIMIT 1',(pid,)).fetchone()
    level=previous['level']+1 if previous else 1
    if level>8:raise InputBlocked('整合已達八層保護上限，已完成結果保留；未繼續增加模型呼叫')
    frontier=json.loads(previous['ordinals']) if previous else source_ordinals
    parent=json.loads(store.db.execute('SELECT parent FROM analysis_plans WHERE id=?',(pid,)).fetchone()[0])
    windows=completed_windows(store,pid);source_windows=dict(zip(source_ordinals,windows));reports=[];leaves={}
    for ordinal in frontier:
        task=next(t for t in tasks if t['ordinal']==ordinal)
        if task['state']!='completed' or not task['result']:raise InputBlocked('上一層尚未完成，不能建立新整合層')
        packet=json.loads(task['snapshot']);receipt=json.loads(task['result'])
        saved=store.db.execute('SELECT data FROM chapter_reviews WHERE id=? UNION ALL SELECT data FROM fragment_reviews WHERE id=?',(receipt['review_id'],)*2).fetchone()
        if not saved:raise InputBlocked('整合回執的結果遺失')
        value=json.loads(saved[0]);leaf_ids=packet.get('_analysis_node',{}).get('leaves',[ordinal])
        leaves[ordinal]=leaf_ids
        view=copy.deepcopy(parent);owned={uid for leaf in leaf_ids for uid in chapter_review.units(source_windows[leaf][0])}
        for chapter in view['draft_chapters']:chapter['units']=[u for u in chapter['units'] if u['unit_id'] in owned]
        reports.append(report('task'+str(ordinal),view,value))
    def build(indices,final):
        children=list(dict.fromkeys(frontier[i] for i in indices))
        node={'level':level,'final':final,'children':children,'leaves':list(dict.fromkeys(leaf for child in children for leaf in leaves[child]))}
        return synthesis_packet(parent,pid,[reports[i] for i in indices],node)
    all_indices=list(range(len(frontier)));whole=build(all_indices,True)
    input_bytes=len(dumps(reports).encode('utf8'))
    whole=fit_optional(whole,config)
    if whole is not None:packets=[whole]
    else:
        if previous and input_bytes>=previous['input_bytes']:raise InputBlocked('上一層整合未減少報告大小；保留結果，停止重複壓縮呼叫')
        from report_partition import components,by_claim
        expanded=[];owners=[]
        for i,original in enumerate(reports):
            parts=[original] if stage_windows.fits(build([i],False),config) else components(original)
            if not parts:parts=[original]
            for part in parts:
                if part is original:
                    subdivisions=[part]
                else:
                    preview=synthesis_packet(parent,pid,[part],{'level':level,'final':False,'children':[frontier[i]],'leaves':leaves[frontier[i]]})
                    subdivisions=[part] if stage_windows.fits(preview,config) else by_claim(part)
                expanded.extend(subdivisions);owners.extend([frontier[i]]*len(subdivisions))
        reports,frontier=expanded,owners
        all_indices=list(range(len(reports)))
        packets=[];chosen=[]
        for index in all_indices:
            if stage_windows.fits(build(chosen+[index],False),config):chosen.append(index);continue
            if chosen:packets.append(build(chosen,False));chosen=[]
            if not stage_windows.fits(build([index],False),config):raise InputBlocked('單一窗口報告與必要規則已超限，需拆分事實依賴；未截斷報告')
            chosen=[index]
        if chosen:packets.append(build(chosen,False))
    # An adaptive source split may occupy ordinals beyond the old placeholder.
    # Delete only unissued placeholders and always append above existing IDs.
    store.db.execute('DELETE FROM stage_tasks WHERE plan=? AND snapshot IS NULL AND job IS NULL',(pid,))
    start=store.db.execute('SELECT COALESCE(MAX(ordinal),-1)+1 FROM stage_tasks WHERE plan=?',(pid,)).fetchone()[0]
    ordinals=[]
    for offset,packet in enumerate(packets):
        ordinal=start+offset;ordinals.append(ordinal)
        store.db.execute("INSERT OR REPLACE INTO stage_tasks VALUES(?,?,?,'pending',NULL,NULL)",(pid,ordinal,dumps(packet)))
    store.db.execute('INSERT INTO analysis_levels VALUES(?,?,?,?)',(pid,level,dumps(ordinals),input_bytes))
    return dict(store.db.execute('SELECT * FROM stage_tasks WHERE plan=? AND ordinal=?',(pid,start)).fetchone())

def parse_coverage(snapshot,value):
    if not snapshot.get('analysis_window',{}).get('coverage_required'):return value,None
    if not isinstance(value,dict):raise ValueError('整合回覆格式無效')
    value=dict(value);coverage=value.pop('analysis_coverage',None)
    expected={c['id'] for r in snapshot['analysis_reports'] for c in r['claims']}
    opposed={c['id'] for r in snapshot['analysis_reports'] for c in r['claims'] if c.get('counter_evidence_refs')}
    outputs={c.get('id') for c in value.get('claims',[]) if isinstance(c,dict)}
    if not isinstance(coverage,list) or len(coverage)!=len(expected):raise ValueError('整合必須交代全部輸入主張，不能省略')
    seen=set()
    for row in coverage:
        if not isinstance(row,dict) or set(row)!={'source_claim_id','disposition','claim_refs','reason'}:raise ValueError('主張承接欄位無效')
        key=row['source_claim_id'];refs=row['claim_refs'];decision=row['disposition']
        if not isinstance(key,str) or key not in expected or key in seen:raise ValueError('主張承接重複或超出輸入範圍')
        if decision not in ('carried','deferred','unsupported') or not isinstance(row['reason'],str) or not 1<=len(row['reason'].strip())<=2000:raise ValueError('主張承接缺少有效判定或理由')
        if not isinstance(refs,list) or any(not isinstance(ref,str) or ref not in outputs for ref in refs) or len(set(refs))!=len(refs):raise ValueError('主張承接引用無效')
        if (decision=='carried')!=bool(refs):raise ValueError('承接主張必須指向本次輸出，未承接主張不可假裝有輸出')
        if key in opposed and decision=='carried':raise ValueError('未解反證不可直接承接為事實')
        seen.add(key)
    return value,coverage

def finish(store,rid,snapshot,result):
    """Keep actual model input in requests; store full write basis with final review."""
    pid=snapshot['_analysis_plan'];stage_windows.verify(store,pid)
    if result.get('candidates'):raise ValueError('窗口整合不得重寫正文候選')
    if not result.get('fact_graph'):raise InputBlocked('窗口整合必須回傳 v3 主張與證據')
    parent=json.loads(store.db.execute('SELECT parent FROM analysis_plans WHERE id=?',(pid,)).fetchone()[0])
    import receipt_scope
    receipt_scope.pin_lookups(store,rid,parent,plan=pid)
    if parent.get('_read_memory_chapters'):
        receipt_scope.verify_background(store,parent['_book'],parent)
    windows=completed_windows(store,pid)
    import evidence_visibility
    exposed=evidence_visibility.spans(store,rid,snapshot,snapshot['analysis_reports'])
    import product_links
    product_links.visibility(snapshot,result,exposed)
    for evidence in result['fact_graph']['evidence']:
        if not evidence_visibility.covers(snapshot,exposed,evidence):
            raise InputBlocked('整合主張引用尚未交付的原文，請補讀後提交')
    node=snapshot.get('_analysis_node')
    result['candidates']=collect_candidates(parent,windows) if node is None or node['final'] else []
    if node is None or node['final']:
        for packet, answer in windows:
            for issue in answer.get('issues',[]):
                if not issue.get('needs_position'):continue
                if issue['unit_id'] not in chapter_review.units(packet):
                    raise Conflict('待確認位置不屬於此窗口')
                result.setdefault('issues',[]).append(issue)
                result['expand_check']=True
    for candidate in result['candidates']:
        import epub
        epub.validate_text(store.unit(candidate['unit_id']),candidate['text'])
    result['analysis_provenance']={'version':'analysis_synthesis.v1','plan':pid,
        'window_reports':[{'window_id':r['window_id'],'content_hash':r['content_hash']} for r in snapshot['analysis_reports']],
        'synthesis_input':'window_reports_and_explicit_source_reads'}
    result['analysis_provenance']['deferred_claim_count']=sum(r.get('deferred_claim_count',0) for r in snapshot['analysis_reports'])+sum(d['disposition']=='deferred' for d in result.get('analysis_coverage',[]))
    if node is not None:result['analysis_provenance']['node']=node
    if node is not None and node['final']:
        pending=[];ledger=[]
        records=[]
        for task in store.rows("SELECT ordinal,snapshot,result FROM stage_tasks WHERE plan=? AND state='completed' ORDER BY ordinal",(pid,)):
            saved=store.db.execute('SELECT data FROM chapter_reviews WHERE id=? UNION ALL SELECT data FROM fragment_reviews WHERE id=?',(json.loads(task['result'])['review_id'],)*2).fetchone()
            if not saved:
                raise InputBlocked('缺少已完成窗口的原始回執，未發布整合結果')
            records.append((str(task['ordinal']),json.loads(task['snapshot']),json.loads(saved[0])))
        records.append(('final',snapshot,result))
        for ordinal,packet,answer in records:
            reports=packet.get('analysis_reports',[])
            claims={c['id']:c for r in reports for c in r['claims']}
            evidence={e['id']:e for r in reports for e in r['evidence']}
            for decision in answer.get('analysis_coverage',[]):
                ledger.append({'node':ordinal,**decision})
                if decision['disposition']!='deferred':continue
                claim=copy.deepcopy(claims[decision['source_claim_id']]);ev=evidence[claim['evidence_refs'][0]]
                claim['evidence']={k:ev[k] for k in ('unit_id','quote')}
                claim['analysis_reason']=decision['reason']
                pending.append({'id':'analysis-deferred:'+digest([pid,ordinal,claim['id']]),'kind':'claims','value':claim})
        import scene_evidence
        scene_evidence.finalize(parent,result,records)
        product_links.merge(pid,records,result)
        result['analysis_dispositions']=ledger
        result['analysis_deferred']=pending
    return parent,result
