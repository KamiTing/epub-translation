"""Durable whole-unit audit/recheck windows. EPUB units are never rewritten."""
import copy,json
import chapter_review,person_context,context_plan,check_targets
from review_context import digest
from input_integrity import InputBlocked
from store import dumps,Conflict

def setup(store):
    store.db.execute('CREATE TABLE IF NOT EXISTS stage_window_plans(id TEXT PRIMARY KEY,run TEXT,chapter INTEGER,stage TEXT,review TEXT,data TEXT)')
    store.db.execute('CREATE TABLE IF NOT EXISTS stage_tasks(plan TEXT,ordinal INTEGER,snapshot TEXT,state TEXT,job TEXT,result TEXT,PRIMARY KEY(plan,ordinal))')
    store.db.execute('CREATE TABLE IF NOT EXISTS check_window_inputs(plan TEXT PRIMARY KEY,snapshot TEXT NOT NULL)')

def fits(snapshot,config):
    def fits_wire(payload):
        from model_routes import NATIVE_BACKENDS
        import openai_efforts
        if config.get('backend') in NATIVE_BACKENDS or openai_efforts.official(config):
            from output_adapter import constrain
            from providers import wire_request
            constrain(payload,config,{'task':'review_chapters'})
            route='responses' if config['backend']=='responses' else 'chat/completions'
            _,payload=wire_request(config,route,payload)
        return context_plan.size(payload)<=context_plan.budgets(config)['effective_input_budget_tokens']

    human=snapshot.get('human_checked_context')
    if isinstance(human,dict) and human.get('omitted_required'):
        return False
    import review_transport
    if config.get('input_presentation') or review_transport.enabled(snapshot):
        from review_render import RenderTooLarge
        try:prepared=review_transport.prepare(snapshot,config)
        except RenderTooLarge:return False
        messages=review_transport.messages(prepared,snapshot.get('output_contract',''))
        if config.get('instruction_role','system')=='compat':messages=[{'role':'user','content':messages[0]['content']+'\n\n以下是核對資料：\n'+messages[1]['content']}]
        payload={'model':config.get('model',''),'input' if config.get('backend')=='responses' else 'messages':messages}
        return sum(len(m['content']) for m in messages)<=config.get('max_source_chars',80000) and fits_wire(payload)
    public=chapter_review.public(snapshot)
    content=snapshot.get('output_contract','')+'\n'+json.dumps(public,ensure_ascii=False)
    payload={'model':config.get('model',''),'input' if config.get('backend')=='responses' else 'messages':[{'role':'user','content':content}]}
    return len(dumps(public))<=config.get('max_source_chars',80000) and fits_wire(payload)

def scope(snapshot,items):
    if check_targets.modern(snapshot):
        import check_windows
        return check_windows.scope(snapshot,items)
    result=copy.deepcopy(snapshot);all_units=chapter_review.units(snapshot)
    target={i['unit_id'] for i in items if i['kind']=='unit'}
    support={i['value'].get('evidence',{}).get('unit_id') for i in items if i['kind']!='unit'}-{None}
    entities={e['id']:e for e in snapshot.get('_fact_entities',[i['value'] for i in snapshot['check_items'] if i['kind']=='entities'])}
    referenced={i['value'].get(k) for i in items if i['kind']!='unit' for k in ('entity_id','subject_id','object_id','subject','object')}
    result['readonly_graph']=[copy.deepcopy(e) for key,e in entities.items() if key in referenced]
    if snapshot.get('fact_context'):
        import fact_projection
        result['fact_context'],required_entities=fact_projection.project(snapshot['fact_context'],items,list(entities.values()))
        result['readonly_graph']=required_entities
        support.update(e['unit_id'] for e in result['fact_context']['evidence'])
    support.update(e['evidence']['unit_id'] for e in result['readonly_graph'])
    order=list(all_units)
    for uid in target:
        n=order.index(uid);support.update(order[max(0,n-1):n+2])
    support-=target
    for c in result['draft_chapters']:c['units']=[u for u in c['units'] if u['unit_id'] in target]
    readonly=copy.deepcopy(result.get('readonly_context',[]))
    for c in snapshot['draft_chapters']:
        rows=[u for u in c['units'] if u['unit_id'] in support]
        if rows:readonly.append(dict(c,units=copy.deepcopy(rows)))
    seen=set(target);unique=[]
    for c in readonly:
        rows=[]
        for u in c['units']:
            if u['unit_id'] not in seen:rows.append(u);seen.add(u['unit_id'])
        if rows:unique.append(dict(c,units=rows))
    readonly=unique
    result['readonly_context']=readonly;result['check_items']=copy.deepcopy(items)
    result['automatic_flags']=[f for f in result.get('automatic_flags',[]) if f['unit_id'] in target]
    for key in ('_render','transport_version','_context_plan','_person_manifest'):result.pop(key,None)
    result['_window_basis']={uid:{k:all_units[uid][k] for k in ('revision','version')} for uid in target|support if uid in all_units}
    result['window_scope']={'version':'check_window.v1','check_ids':[i['id'] for i in items],
                            'target_unit_ids':sorted(target),'required_source_ids':sorted(target|support),
                            'coverage':'只核對 check_items；readonly_context 是背景，不能宣稱本次核對整章。其他授權原文可按需回查。'}
    result['output_contract']+='\n'+result['window_scope']['coverage']
    person_context.attach(None,None,result,snapshot['check_stage'])
    return result

def plan(snapshot,config):
    if snapshot.get('check_stage') not in ('audit','recheck'):raise ValueError('目前分窗僅支援審核與複查')
    if not snapshot['check_items']:return []
    if check_targets.modern(snapshot):
        import check_windows
        packets=check_windows.plan(snapshot,config,fits)
        expected=[i['id'] for i in snapshot['check_items']]
        if sorted(covered(packets))!=sorted(expected):raise InputBlocked('核對窗口有重複或遺漏項目')
        return packets
    if fits(snapshot,config):return [snapshot]
    packets=[];selected=[]
    for item in snapshot['check_items']:
        candidate=scope(snapshot,selected+[item])
        if fits(candidate,config):selected.append(item);continue
        if selected:packets.append(scope(snapshot,selected));selected=[]
        candidate=scope(snapshot,[item])
        if not fits(candidate,config):
            # Exact evidence stays in the projected graph. Full background units
            # remain addressable through the request's source lookup.
            proofs=list(candidate.get('fact_context',{}).get('evidence',[]))
            proofs.extend(e['evidence'] for e in candidate['readonly_graph'])
            if item.get('value',{}).get('evidence'):proofs.append(item['value']['evidence'])
            if all(p.get('quote') and p['quote'] in candidate['_sources'].get(p.get('unit_id'),{}).get('text','') for p in proofs):
                candidate['readonly_context']=[]
            if fits(candidate,config):
                packets.append(candidate)
                continue
            if item['kind']!='unit':raise InputBlocked('單一關係的必要證據超過核對預算')
            from check_fragments import packets as fragment_packets
            packets.extend(fragment_packets(candidate,item,config,fits))
            continue
        selected=[item]
    if selected:packets.append(scope(snapshot,selected))
    expected=[i['id'] for i in snapshot['check_items']]
    if covered(packets)!=expected:raise ValueError('分窗核對範圍缺漏或重複')
    return packets

def covered(packets):
    actual=[]
    for packet in packets:
        for item in packet['check_items']:
            if item['id'].startswith('part:'):
                parent='unit:'+item['unit_id']
                if not actual or actual[-1]!=parent:actual.append(parent)
            else:actual.append(item['id'])
    return actual

def create(store,run,chapter,stage,review,snapshot,config,*,selection=None):
    setup(store)
    # A stage's saved plan is immutable. Rebuilding a paused plan from changing
    # derived memory would repeat calls; verify its source/write bases instead.
    existing=store.db.execute('SELECT id FROM stage_window_plans WHERE run=? AND chapter=? AND stage=? AND review=? ORDER BY rowid DESC LIMIT 1',(run,chapter,stage,review)).fetchone()
    if existing:
        saved=json.loads(store.db.execute('SELECT data FROM stage_window_plans WHERE id=?',existing).fetchone()[0])
        if saved.get('check_signature') and saved['check_signature']!=check_targets.signature(snapshot):
            raise Conflict('待核對版本已改變，未重送或沿用舊窗口')
        return existing[0]
    import check_reuse
    saved=check_reuse.retained(store,run,chapter,stage,review,snapshot,snapshot['check_items'])
    coverage=None
    targets=snapshot['check_items']
    comparison=None
    if selection and selection.get('compare_only'):
        import check_coverage
        comparison=check_coverage.select(store,selection['run'],chapter,review,snapshot,
                           selection['policy'],selection['audit'],saved,compare_only=True)
    elif selection:
        import check_coverage
        if stage!='recheck' or not check_targets.modern(snapshot):
            raise Conflict('選擇性複查只能套用於完整審核後的複查')
        coverage=check_coverage.select(store,selection['run'],chapter,review,snapshot,
                                       selection['policy'],selection['audit'],saved)
        targets=[i for i in targets if coverage['entries'][i['id']]['bucket']!='skipped']
    missing=[i for i in targets if i['id'] not in saved]
    if not missing:
        packets=[]
    else:
        work=scope(snapshot,missing) if saved or len(targets)!=len(snapshot['check_items']) else snapshot
        packets=plan(work,config)
    fragments=[i for packet in packets for i in packet['check_items'] if i['id'].startswith('part:')]
    if fragments:
        saved.update(check_reuse.retained(store,run,chapter,stage,review,snapshot,fragments))
    pending=list(check_reuse.pending_packets(packets,saved,scope))
    pid='windows:'+digest([run,chapter,stage,review,list(saved),[chapter_review.public(p) for p in pending]])
    data={'version':'stage_windows.v1','expected_check_ids':[i['id'] for i in targets],
          'source_basis':{uid:{'source_sha256':snapshot['_sources'][uid]['source_sha256'],'revision':u['revision'],'version':u['version']} for uid,u in chapter_review.units(snapshot).items()},
          'windows':len(pending),'retained':saved}
    if comparison:data['comparison']=comparison
    if coverage:
        data['coverage']=coverage
    if check_targets.modern(snapshot):
        data['check_signature']=check_targets.signature(snapshot)
        data['check_versions']={i['id']:i['target_version'] for p in packets for i in p['check_items']}
        data['check_versions'].update({k:v['decision']['target_version'] for k,v in saved.items()})
    from reuse_evidence import fingerprint
    versions={i['id']:i.get('target_version') for i in snapshot['check_items']}
    for packet in packets:
        for item in packet['check_items']:
            if item['id'].startswith('part:'):
                uid=item['unit_id']
                group=data.setdefault('fragments',{}).setdefault('unit:'+uid,{'ids':[],'target_hash':fingerprint(chapter_review.units(snapshot)[uid]['proposed_translation'])})
                group['ids'].append(item['id'])
                if versions['unit:'+uid]:group['target_version']=versions['unit:'+uid]
    store.db.execute('INSERT INTO stage_window_plans VALUES(?,?,?,?,?,?)',(pid,run,chapter,stage,review,dumps(data)))
    if coverage or saved or len(packets)>1 or data.get('fragments'):
        store.db.execute('INSERT INTO check_window_inputs VALUES(?,?)',(pid,dumps(snapshot)))
    for n,packet in enumerate(pending):store.db.execute("INSERT INTO stage_tasks VALUES(?,?,?,'pending',NULL,NULL)",(pid,n,dumps(packet)))
    return pid

def expand(store,pid,config):
    """Grow a completed check plan in the same transaction as its trigger log."""
    raw=store.db.execute("SELECT data FROM stage_window_plans WHERE id=?",(pid,)).fetchone()
    data=json.loads(raw[0])
    if 'coverage' not in data:
        return False
    import check_coverage
    current=merged(store,pid)
    ledger=data['coverage']
    before=len(ledger['events'])
    added=check_coverage.promote(ledger,current['decisions'])
    if before==len(ledger['events']):
        return False
    if added:
        snap=json.loads(store.db.execute('SELECT snapshot FROM check_window_inputs WHERE plan=?',(pid,)).fetchone()[0])
        subset=[item for item in snap['check_items'] if item['id'] in set(added)]
        versions={i['id']:i['target_version'] for i in subset}
        if set(added)!=set(versions) or set(added)&set(data['expected_check_ids']):
            raise Conflict('擴查目標重複或超出原始範圍')
        packets=plan(scope(snap,subset),config)
        if covered(packets)!=[item['id'] for item in subset]:
            raise Conflict('擴查分窗的覆蓋不完整')
        for packet in packets:
            for item in packet['check_items']:
                key=item['id']
                data['check_versions'][key]=item['target_version']
                if key.startswith('part:'):
                    uid=item['unit_id']
                    parent='unit:'+uid
                    from reuse_evidence import fingerprint
                    group=data.setdefault('fragments',{}).setdefault(parent,dict(
                        ids=[],target_hash=fingerprint(chapter_review.units(snap)[uid]['proposed_translation']),
                        target_version=versions[parent]))
                    group['ids'].append(key)
            store.db.execute("INSERT INTO stage_tasks VALUES(?,?,?,'pending',NULL,NULL)",
                             (pid,data['windows'],dumps(packet)))
            data['windows']+=1
        data['expected_check_ids']=[k for k in ledger['population'] if ledger['entries'][k]['bucket']!='skipped']
    store.db.execute('UPDATE stage_window_plans SET data=? WHERE id=?',(dumps(data),pid))
    return bool(added)


def completed_input(store,run,chapter,stage,result):
    """Find the full immutable input only for a matching reconciled outcome."""
    return completed_plan(store,run,chapter,stage,result)[0]

def completed_plan(store,run,chapter,stage,result):
    """Keep the plan identity so history can trace retained votes to receipts."""
    if not store.db.execute("SELECT 1 FROM sqlite_master WHERE name='check_window_inputs'").fetchone():return None,None
    rows=store.db.execute('SELECT p.id,i.snapshot FROM stage_window_plans p JOIN check_window_inputs i ON i.plan=p.id WHERE p.run=? AND p.chapter=? AND p.stage=? ORDER BY p.rowid DESC',(run,chapter,stage))
    for pid,raw in rows:
        try:outcome=merged(store,pid)
        except InputBlocked:continue
        if outcome==result:return json.loads(raw),pid
    return None,None

def verify(store,pid):
    row=store.db.execute('SELECT data FROM stage_window_plans WHERE id=?',(pid,)).fetchone()
    if not row:raise ValueError('分窗計畫不存在')
    for uid,base in json.loads(row[0])['source_basis'].items():
        current=store.unit(uid)
        if (current['source_sha256'],current['selected'],current['version'])!=(base['source_sha256'],base['revision'],base['version']):raise Conflict('分窗基準已變更；已保存結果保留，不重跑舊計畫')

def complete(store,pid,ordinal,result):
    """Reconcile one receipt atomically, with a new task for its exact remainder."""
    row=store.db.execute('SELECT snapshot,state,result FROM stage_tasks WHERE plan=? AND ordinal=?',(pid,ordinal)).fetchone()
    if not row:raise ValueError('核對窗口不存在')
    if row[1]=='completed':
        if json.loads(row[2])!=result:raise Conflict('已完成窗口不可套入不同結果')
        return
    snapshot=json.loads(row[0]);remaining=result.get('remaining_ids',[])
    expected=[i['id'] for i in snapshot['check_items']];decided=[d['id'] for d in result['decisions']]
    if len(decided)!=len(set(decided)) or set(decided)-set(expected) or remaining!=[i for i in expected if i not in decided]:raise InputBlocked('核對接續範圍缺漏或重複')
    if check_targets.modern(snapshot):
        by_id={i['id']:i for i in snapshot['check_items']}
        units=chapter_review.units(snapshot)
        for decision in result['decisions']:
            item=by_id[decision['id']]
            target=units[item['unit_id']]['proposed_translation'] if item['kind']=='unit' else item['value']
            sha=snapshot['_sources'][item['unit_id']]['source_sha256'] if item['kind']=='unit' else None
            if not decision.get('target_version') or not check_targets.matches(decision,snapshot['check_stage'],item['id'],target,sha):
                raise Conflict('分窗回執不屬於受驗版本，未整合')
    if remaining:
        if not decided or snapshot.get('output_contract_version') not in ('check_output.v2',check_targets.VERSION):raise InputBlocked('此窗口不接受未完成判定')
        next_packet=scope(snapshot,[i for i in snapshot['check_items'] if i['id'] in remaining])
        next_ordinal=store.db.execute('SELECT COALESCE(MAX(ordinal),-1)+1 FROM stage_tasks WHERE plan=?',(pid,)).fetchone()[0]
        store.db.execute("INSERT INTO stage_tasks VALUES(?,?,?,'pending',NULL,NULL)",(pid,next_ordinal,dumps(next_packet)))
        raw=store.db.execute('SELECT data FROM stage_window_plans WHERE id=?',(pid,)).fetchone()[0];data=json.loads(raw)
        data['windows']+=1
        data.setdefault('continuations',[]).append({'parent':ordinal,'child':next_ordinal,'remaining_ids':remaining})
        store.db.execute('UPDATE stage_window_plans SET data=? WHERE id=?',(dumps(data),pid))
    store.db.execute("UPDATE stage_tasks SET state='completed',result=? WHERE plan=? AND ordinal=?",(dumps(result),pid,ordinal))

def split_failed(store,pid,ordinal):
    row=store.db.execute('SELECT snapshot,state FROM stage_tasks WHERE plan=? AND ordinal=?',(pid,ordinal)).fetchone()
    if not row or row[1]=='completed':return False
    if row[1]=='superseded':return True
    snapshot=json.loads(row[0]);items=snapshot['check_items']
    if len(items)<2:return False
    middle=len(items)//2;children=[scope(snapshot,items[:middle]),scope(snapshot,items[middle:])]
    start=store.db.execute('SELECT COALESCE(MAX(ordinal),-1)+1 FROM stage_tasks WHERE plan=?',(pid,)).fetchone()[0]
    for n,child in enumerate(children):store.db.execute("INSERT INTO stage_tasks VALUES(?,?,?,'pending',NULL,NULL)",(pid,start+n,dumps(child)))
    data=json.loads(store.db.execute('SELECT data FROM stage_window_plans WHERE id=?',(pid,)).fetchone()[0]);data['windows']+=2
    data.setdefault('replans',[]).append({'parent':ordinal,'children':[start,start+1],'reason':'output_truncated'})
    store.db.execute('UPDATE stage_window_plans SET data=? WHERE id=?',(dumps(data),pid))
    store.db.execute("UPDATE stage_tasks SET state='superseded',result=? WHERE plan=? AND ordinal=?",(dumps({'decisions':[]}),pid,ordinal))
    return True

def merged(store,pid):
    row=store.db.execute('SELECT data FROM stage_window_plans WHERE id=?',(pid,)).fetchone();plan_data=json.loads(row[0])
    tasks=store.db.execute('SELECT state,result FROM stage_tasks WHERE plan=? ORDER BY ordinal',(pid,)).fetchall()
    if len(tasks)!=plan_data['windows'] or any(state not in ('completed','superseded') or result is None for state,result in tasks):raise InputBlocked('尚有核對窗口未完成，不能標示整章通過')
    decisions=[v['decision'] for v in plan_data.get('retained',{}).values()]
    decisions.extend(d for _,result in tasks for d in json.loads(result)['decisions'])
    expected=plan_data['expected_check_ids'];by_id={d['id']:d for d in decisions}
    if len(by_id)!=len(decisions):raise InputBlocked('分窗判定重複，未整合')
    versions=plan_data.get('check_versions')
    if versions is not None and (set(versions)!=set(by_id) or any(d.get('target_version')!=versions[k] for k,d in by_id.items())):
        raise InputBlocked('分窗回執版本不相符，未整合')
    import check_fragments
    for parent,group in plan_data.get('fragments',{}).items():
        if parent in by_id or not set(group['ids'])<=by_id.keys():raise InputBlocked('片段判定覆蓋不完整')
        check_fragments.combine(parent,group['ids'],by_id,group['target_hash'])
        if group.get('target_version'):by_id[parent]['target_version']=group['target_version']
    if set(by_id)!=set(expected):raise InputBlocked('分窗判定覆蓋缺漏，未整合')
    result={'decisions':[by_id[key] for key in expected]}
    if 'coverage' in plan_data:
        ledger=plan_data['coverage']
        if (len(ledger['population'])!=ledger['total'] or len(expected)!=len(set(expected))
                or set(ledger['population'])!=set(ledger['entries']) or ledger['total']!=len(ledger['entries'])
                or set(expected)!={k for k,e in ledger['entries'].items() if e['bucket']!='skipped'}
                or any(ledger['entries'][k]['version']!=v['target_version'] for k,v in by_id.items())):
            raise InputBlocked('複查目標與分層清單不符，未採用')
        result['coverage']=ledger
    return result

def progress(store,run,chapter,stage):
    if not store.db.execute("SELECT 1 FROM sqlite_master WHERE name='stage_window_plans'").fetchone():return None
    row=store.db.execute('SELECT id,data FROM stage_window_plans WHERE run=? AND chapter=? AND stage=? ORDER BY rowid DESC LIMIT 1',(run,chapter,stage)).fetchone()
    if not row:return None
    tasks=store.db.execute('SELECT ordinal,state FROM stage_tasks WHERE plan=? ORDER BY ordinal',(row[0],)).fetchall()
    replanned=sum(state=='superseded' for _,state in tasks)
    tasks=[t for t in tasks if t[1]!='superseded']
    completed=sum(state=='completed' for _,state in tasks)
    value={'total':len(tasks),'completed':completed,'remaining':len(tasks)-completed,'replanned':replanned,
           'current':next((n+1 for n,state in tasks if state!='completed'),None),'coverage':'stage_windows_not_whole_chapter_completion'}
    data=json.loads(row[1])
    if 'expected_check_ids' in data:
        if data.get('coverage'):
            import check_coverage
            decisions=[v['decision'] for v in data['retained'].values()]
            decisions.extend(d for saved in store.db.execute(
                "SELECT result FROM stage_tasks WHERE plan=? AND state='completed'",(row[0],))
                for d in json.loads(saved[0])['decisions'])
            partial={d['id']:d for d in decisions}
            for key,group in data.get('fragments',{}).items():
                if set(group['ids'])<=partial.keys():
                    approved=all(partial[k]['verdict']=='approved' for k in group['ids'])
                    decisions.append(dict(id=key,verdict='approved' if approved else 'rejected'))
            value['selection']=check_coverage.summary(data['coverage'],decisions)
        expected=set(data['expected_check_ids']);seen=set(data.get('retained',{}))
        value['retained_checks']=len(seen)
        for saved in store.db.execute("SELECT result FROM stage_tasks WHERE plan=? AND state='completed' AND result IS NOT NULL",(row[0],)):
            seen.update(d['id'] for d in json.loads(saved[0]).get('decisions',[]))
        for parent,group in data.get('fragments',{}).items():
            if set(group['ids'])<=seen:seen.add(parent)
        value.update(check_total=len(expected),check_completed=len(seen&expected),check_remaining=len(expected-seen))
    return value
