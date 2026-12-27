"""Stage-specific views of names; occurrences never prove shared identity."""
import re
from review_context import digest
from term_forms import complete_name,name_count

STAGES={'translate','understand','audit','recheck','repair','verify'}
STAGE_INSTRUCTIONS={
    'translate':'只依本位置適用且已核准的稱呼翻譯，保留全名、簡稱、小名與敬稱差異。不自行補全身分或建立人物關係；未知表記依讀音提供可撤回中文暫譯，保留敬稱並待辨識。',
    'understand':'原文出現位置與證據優先於初稿譯名。分開提出身分、稱呼及關係候選，逐項附原文依據；共現、相同拼寫或初稿相同譯名均不能單獨證明同人。',
    'audit':'獨立比較原文、當次候選稿與待審身分／稱呼主張。核准登錄不等於每次使用正確，字面對齊不等於語意正確；逐項判斷證據是否支持，勿因長篇模型提出就接受。',
    'recheck':'核對當次候選與前次審核處置是否落實，並確認修正未引入新的身分、稱呼或指代錯誤。依本次 check_items 完成指定核對；已定案且未變的範圍不擅自重開。',
    'repair':'只修正授權的當前區塊與指定疑點，使用本位置適用的核准稱呼；不重建整章人物表，不把簡稱一律展開成全名，不修改人工鎖定範圍。',
    'verify':'檢查本次局部修正是否解決指定問題且未新增誤譯。逐次核對人名、代名詞與合理省略，依精確位置及證據回報；不能只因譯名至少出現一次就核准整段。',
}

def project(terms,units,stage,observations=(),machine_rules=()):
    if stage not in STAGES:raise ValueError('人物上下文階段無效')
    entities={};forms={};by_source={};evidence={};mentions=[]
    for term in terms:
        if term.get('kind')!='人物':continue
        eid='term:'+str(term.get('id') or digest(term))
        authority='approval:'+digest([eid,term.get('version',0)])
        entity={'id':eid,'kind':'person','identity_basis':'editorial_registration','evidence_refs':[authority]}
        rows=[{'source':term['source'],'target':term['target'],'kind':'主要表記'}]+term.get('name_forms',[])
        for row in rows:
            if not row.get('source') or not row.get('target'):continue
            fid='form:'+digest([eid,row['source']])
            forms[fid]={'id':fid,'entity_ref':eid,'source':row['source'],'target':row['target'],
                        'form_type':row['kind'],'approval':'editorial_registered','version':term.get('version',0),
                        'evidence_refs':[authority]}
            by_source.setdefault(row['source'],[]).append(fid)
        entities[eid]=entity
        evidence[authority]={'id':authority,'kind':'editorial_decision','term_id':term.get('id'),
                             'term_version':term.get('version',0),'note':'既有人工詞庫登錄，不宣稱原文已證明身分。'}
    for rule in machine_rules:
        if rule['source'] in by_source:continue # Applicable human registration wins.
        if stage in ('translate','repair'):
            # Plain-text adapters cannot express different mappings for identical
            # spellings within one chunk. Do not leak a later reveal backwards.
            allowed={r['unit_id']:r['minimum_cp'] for r in rule['eligible_mentions']}
            if any(u['unit_id'] not in allowed or any(m.start()<allowed[u['unit_id']] for m in re.finditer(re.escape(rule['source']),u['source_text'])) for u in units if rule['source'] in u['source_text']):continue
        eid=rule['entity_ref'];fid=rule['id'];authority='machine-check:'+digest([fid,rule['review_id']])
        entities[eid]={'id':eid,'kind':'person','identity_basis':'checked_source_claim','evidence_refs':[authority]}
        forms[fid]={k:rule[k] for k in ('source','target','form_type','scope','revealed_at','eligible_mentions')}
        forms[fid].update(id=fid,entity_ref=eid,approval='machine_checked',evidence_refs=[authority])
        evidence[authority]={'id':authority,'kind':'machine_decision','review_id':rule['review_id'],
                             'claim_refs':rule['claim_refs'],'support':rule['evidence'],
                             'note':'依啟用檢查核准的限定範圍形式，不是人工定案或全書替換規則。'}
        by_source.setdefault(rule['source'],[]).append(fid)
    # Unapproved targets are useful for analysis but must not contaminate initial drafts.
    if stage in ('understand','audit','recheck','verify'):
        for row in observations:
            source=row.get('source');target=row.get('target')
            if not isinstance(source,str) or not source:continue
            if not (isinstance(target,str) and target) and not (target is None and row.get('origin')=='source_index'):continue
            fid='candidate:'+digest([row.get('unit_id'),source,target])
            forms[fid]={'id':fid,'entity_ref':None,'source':source,'target':target,
                        'form_type':'unknown','approval':'candidate','evidence_refs':[],
                        'observation_unit':row.get('unit_id'),'note':'譯名觀察，不代表已對齊或已辨識同人。'}
            by_source.setdefault(source,[]).append(fid)
    if by_source:
        pattern='|'.join(re.escape(s) for s in sorted(by_source,key=lambda s:(-len(s),s)))
        for unit in units:
            raw=unit['source_text']
            for match in re.finditer(pattern,raw):
                source=match.group()
                # Do not infer a short name inside another katakana/Latin name.
                if not complete_name(raw,source,match.start()):continue
                refs=[f for f in by_source[source] if forms[f].get('observation_unit') in (None,unit['unit_id']) and
                      ('eligible_mentions' not in forms[f] or any(r['unit_id']==unit['unit_id'] and match.start()>=r['minimum_cp'] for r in forms[f]['eligible_mentions']))]
                if not refs:continue
                mid='mention:'+digest([unit['unit_id'],unit.get('source_sha256'),match.start(),match.end(),source])
                mention={'id':mid,'unit_id':unit['unit_id'],'chapter':unit.get('chapter'),
                         'start_cp':match.start(),'end_cp':match.end(),'source':source,'form_refs':refs,
                         'source_sha256':unit.get('source_sha256'),'view_sha256':digest(raw)}
                if stage!='translate':
                    ev='occurrence:'+mid
                    evidence[ev]={'id':ev,'kind':'source_occurrence','unit_id':unit['unit_id'],
                                  'start_cp':match.start(),'end_cp':match.end(),'quote':source,
                                  'supports':'此表記出現在此處；不單憑出現位置認定人物身分。'}
                    mention['evidence_refs']=[ev]
                    actual=unit.get('proposed_translation',unit.get('current_translation',unit.get('translation'))) or ''
                    mention['observed_targets']=[forms[f]['target'] for f in refs if forms[f]['target'] and forms[f]['target'] in actual]
                    mention['alignment']='not_verified'
                mentions.append(mention)
    used={f for m in mentions for f in m['form_refs']};forms={k:v for k,v in forms.items() if k in used}
    used_entities={f['entity_ref'] for f in forms.values() if f['entity_ref']}
    entities={k:v for k,v in entities.items() if k in used_entities}
    refs={e for row in [*entities.values(),*forms.values(),*mentions] for e in row.get('evidence_refs',[])}
    evidence={k:v for k,v in evidence.items() if k in refs}
    if stage=='translate':
        # Initial translation needs the approved mapping, not editorial history.
        for row in [*entities.values(),*forms.values()]:row.pop('evidence_refs',None)
        evidence={}
    result={'schema_version':'person_projection.v1','stage':stage,'entities':list(entities.values()),
            'name_forms':list(forms.values()),'mentions':mentions,'evidence':list(evidence.values()),
            'instruction':'保留原文全名、簡稱、小名與敬稱。不同表記不強制同譯；candidate 不作核准規則。出現或共現不等於同人證據；身分未知不得猜本名。',
            'stage_instruction':STAGE_INSTRUCTIONS[stage]}
    result['semantic_hash']=digest(result)
    return result

def attach(store,bid,snapshot,stage):
    units=[];observations=[]
    if 'draft_chapters' in snapshot:
        for chapter in snapshot['draft_chapters']:
            for row in chapter['units']:
                source=snapshot['_sources'][row['unit_id']]
                units.append(dict(row,chapter=chapter['chapter'],source_text=source['text'],source_sha256=source['source_sha256']))
                observations.extend(dict(n,unit_id=row['unit_id']) for n in row.get('draft_signals',{}).get('names',[]))
    else:
        units=[snapshot]
    if 'draft_chapters' in snapshot and stage in ('understand','audit','recheck'):
        import source_index
        clues=source_index.attach(snapshot,store,bid)
        observations.extend(dict(r,target=None) for r in clues['items'])
    else:
        snapshot.pop('source_name_candidates',None);snapshot.pop('_source_name_occurrences',None)
    terms=snapshot.get('_glossary',snapshot.get('terms'))
    if terms is None:terms=store.terms(bid)
    if store is not None and hasattr(store,'unit'):
        import name_rules
        scope=snapshot.get('_paragraph_scope')
        inputs=[dict(u,_selected_blocks=scope['blocks']) for u in units] if scope else units
        snapshot['_machine_name_rules']=name_rules.effective(store,bid,inputs)
    snapshot['person_context']=project(terms,units,stage,observations,snapshot.get('_machine_name_rules',[]))
    if store is not None and hasattr(store,'unit'):
        import person_search,understanding
        decisions=[]
        for unit in units:
            original=store.unit(unit['unit_id'])
            view=understanding.plain(original)
            decisions.extend(value for _,value in person_search.choices(store,bid,unit['unit_id'],digest(view)).values() if value)
        if snapshot.get('_paragraph_scope'):
            from knowledge_route import paragraph_choices
            decisions=paragraph_choices(original,snapshot['_paragraph_scope']['blocks'],decisions)
        snapshot['_occurrence_choices']=decisions
    ids={unit['unit_id'] for unit in units}
    decisions=[v for v in snapshot.get('_occurrence_choices',[]) if v['unit_id'] in ids]
    if decisions:
        snapshot['person_context']['confirmed_occurrences']=decisions
        fragment=snapshot.get('_analysis_fragment') or snapshot.get('window_scope',{})
        if 'source_cp' in fragment:snapshot['person_context']['source_offset_cp']=fragment['source_cp'][0]
        snapshot['person_context']['stage_instruction']+=' 人工逐處判定優先於一般稱呼對應。位置以去除格式記號後的原文計算，只套用到指定原句。'
        snapshot['person_context']['semantic_hash']=digest({k:v for k,v in snapshot['person_context'].items() if k!='semantic_hash'})
    if stage in ('audit','recheck','repair','verify'):
        import name_alignment,scoped_names
        if store is not None and snapshot.get('_pipeline_check'):
            snapshot['_sources']=dict(snapshot['_sources'])
        alignments=[]
        for unit in units:
            target=unit.get('proposed_translation',unit.get('current_translation',unit.get('translation')))
            if not isinstance(target,str):continue
            scope=scoped_names.frozen(store,snapshot,unit,target)
            alignment=name_alignment.inspect(snapshot['person_context'],unit['unit_id'],target,unit['source_text'],scope=scope)
            if alignment['state']!='no_applicable_forms':alignments.append(alignment)
        snapshot['person_context']['alignments']=alignments
        snapshot['person_context']['semantic_hash']=digest({k:v for k,v in snapshot['person_context'].items() if k!='semantic_hash'})
    import name_policy
    name_policy.attach(snapshot,units,terms,stage)
    # Re-scoping without a Store must not retain a manifest for the old scope.
    snapshot.pop('_person_manifest',None)
    if store is not None:
        import knowledge_store
        manifest=knowledge_store.record_projection(store,bid,snapshot['person_context'],units)
        snapshot['person_context']=knowledge_store.read_projection(store,bid,manifest,units)
        snapshot['_person_manifest']=manifest
    if stage=='translate':
        snapshot.pop('name_consistency_context',None)
        # Full graphs contain other forms, tentative identities and later facts.
        # Do not bypass this stage's minimal view through a parallel memory field.
        # Scoped automatic rules will be supplied by the effective-rule store;
        # legacy graphs are not silently promoted to book-wide name mappings.
        snapshot.pop('machine_reviewed_context',None)
        snapshot.pop('machine_context_coverage',None)
        snapshot.pop('_memory_catalog',None)
        # Do not leak full names/aliases through the old parallel glossary field.
        snapshot['terms']=[t for t in snapshot.get('terms',[]) if t.get('kind')!='人物']+[
            {'source':f['source'],'target':f['target'],'kind':'人物','aliases':[],
             'name_forms':[],'note':'保留此原表記的稱呼形式','form_ref':f['id']}
            for f in snapshot['person_context']['name_forms']]
    return snapshot

def translation_rules(assignment,text):
    return [{k:f[k] for k in ('source','target','form_type')} for f in assignment.get('person_context',{}).get('name_forms',[])
            if f['approval'] in ('editorial_registered','machine_checked') and name_count(text,f['source'])]
