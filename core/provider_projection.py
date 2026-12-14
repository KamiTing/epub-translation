"""Visible provider inputs and outputs, without credentials or hidden reasoning."""
import hashlib,json,time

def emit(config,kind,data):
    callback=config.get('_artifact_callback')
    if callable(callback):callback(kind,data)

def save(store,request,kind,data):
    if kind not in ('tw_input','tw_result','context_plan','source_plan','provider_input','provider_wire_input','raw_output','adapted_output','converted_output','aligned_output'):raise ValueError('不支援的模型資料層')
    body=json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(',',':'))
    store.db.execute('CREATE TABLE IF NOT EXISTS provider_artifacts(id INTEGER PRIMARY KEY,request TEXT,kind TEXT,hash TEXT,data TEXT,created REAL)')
    store.db.execute('CREATE INDEX IF NOT EXISTS provider_artifacts_request_kind ON provider_artifacts(request,kind,id)')
    store.db.execute('INSERT INTO provider_artifacts(request,kind,hash,data,created) VALUES(?,?,?,?,?)',
                     (request,kind,hashlib.sha256(body.encode('utf8')).hexdigest(),body,time.time()))

def input_record(adapter,prompt,assignment,consumed,context_tokens,output_reserve):
    offered={k for k in ('terms','book_guidance','previous_source','chapter_context','previous_chapter_summary',
                         'human_checked_context','machine_reviewed_context','machine_context_coverage','person_context','name_consistency_context') if assignment.get(k)}
    consumed={k for k in consumed if k.split('.')[0] in offered}
    return {'schema_version':'provider_projection.v1','adapter':adapter,'consumed_fields':sorted(consumed|{'source_text'}),
            'unsupported_fields':sorted(offered-{k.split('.')[0] for k in consumed}),'rendered_bytes':len(prompt.encode('utf8')),
            'estimated_tokens':len(prompt.encode('utf8')),'estimate_method':'utf8_byte_proxy_not_tokenizer',
            'model_context_tokens':context_tokens,'output_reserve_tokens':output_reserve,
            'limit_source':'local_num_ctx_option','prompt':prompt}
