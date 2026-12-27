"""One immutable, explicit public context for both model presentations."""
import hashlib,json
import check_projection

FIELDS={'machine_context_coverage','check_stage','check_items','resolution_phase','resolution_context','analysis_reports','machine_reviewed_context','analysis_window','window_scope','readonly_graph','fact_context','source_name_candidates','person_context','readonly_context','human_checked_context','task','mode','source_language','target_language','draft_chapters','terms','book_guidance','automatic_flags','sample','lookup_limit','max_lookup_calls'}
CONTROL={'_analysis_fragment','_fragment_choices_basis','_occurrence_choices','_memory_catalog','_fact_entities','_analysis_node','_analysis_plan','_window_basis','_context_plan','_machine_name_rules','_person_manifest','_fact_review','_verification_stage','_source_name_occurrences','_transport_limits','_reused_units','output_contract','context_contract','data_contract_version','output_contract_version','input_presentation','transport_version','_glossary','_book','_render','_candidate_occurrences'}
FIELDS.update({'content_refs','scene_context','prior_examples','approved_series_forms','proofs'})
CONTROL.update({'_check_review','_checked_candidates','_check_zones','_check_anchors','_check_dependencies',
                '_volume_grant','_limited_scope','_machine_evidence'})
CONTROL.update({'_reference_pins','_reference_pool','_knowledge_pool','_proof_index'})
CONTROL.update({'_coverage_contract','_text_projection','_lead_receipt','_analysis_intermediate','_scene_index','_scene_read','_scene_recall','_derived_from','_unit_origins','_graph_origin','_read_memory_chapters'})
CONTROL.update({'_volume_signal','_pipeline_check','_resolution','_repair_scope_version','_fact_source_basis','_candidate_edits'})

def canonical(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def digest(value):return hashlib.sha256(canonical(value).encode('utf8')).hexdigest()

def build_context(snapshot):
    unknown=set(snapshot)-FIELDS-CONTROL-{'_sources','term_candidates'}
    if unknown:raise ValueError('未定義的核對資料欄位：'+','.join(sorted(unknown)))
    import check_targets
    independent=check_targets.modern(snapshot)
    if independent:
        import check_windows
        snapshot=dict(snapshot,**check_windows.present(snapshot))
    import memory_wire
    snapshot=memory_wire.present(snapshot)
    blocks=[]
    def add(kind,path,payload,source=None):
        row={'id':'b'+str(len(blocks)),'kind':kind,'path':path,'payload':payload}
        if source:row['source']=source
        blocks.append(row)
    for key in sorted(FIELDS-{'draft_chapters'}):
        if key in snapshot:
            value=snapshot[key]
            if key=='resolution_context':
                value=check_projection.repair_context(snapshot,value)
            if key=='person_context' and snapshot.get('_transport_limits'):
                from context_encoding import model_view
                value=model_view(value)
            add('metadata',[key],value)
    for ci,c in enumerate(snapshot['draft_chapters']):
        add('chapter',['draft_chapters',ci],{k:v for k,v in c.items() if k!='units'})
        for ui,u in enumerate(c['units']):
            p=['draft_chapters',ci,'units',ui]
            fields=('translation','editable_translation','proposed_translation','current_translation') if snapshot.get('data_contract_version')=='review_data.v3' else ('translation',)
            add('unit',p,{k:v for k,v in u.items() if k not in (*fields,'source_text')})
            if independent:
                if isinstance(u['source_text'],dict):
                    add('reference',p+['source_text'],u['source_text'])
                else:
                    add('source',p+['source_text'],u['source_text'],{'unit_id':u['unit_id'],'source_sha256':snapshot['_sources'][u['unit_id']]['source_sha256']})
            written={}
            for field in fields:
                if field not in u:continue
                value=u[field];path=p+[field]
                reference={'version':'content_reference.v1','target_path':written.get(value) if isinstance(value,str) else None,
                           'meaning':'此欄位逐字等同 target_path 的完整文字，不是空白或省略。'}
                if reference['target_path'] is not None and len(canonical(reference))<len(value):add('reference',path,reference)
                else:
                    add('reference' if isinstance(value,dict) and 'same_as' in value else 'draft',path,value)
                    if isinstance(value,str):written.setdefault(value,path)
            if not independent and 'source_text' in u:add('source',p+['source_text'],u['source_text'],{'unit_id':u['unit_id'],'source_sha256':snapshot['_sources'][u['unit_id']]['source_sha256']})
    if 'term_candidates' in snapshot:add('candidates',['term_candidates'],snapshot['term_candidates'])
    return {'blocks':blocks,'semantic_hash':digest(blocks)}
