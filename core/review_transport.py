"""Immutable render artifacts and delivered evidence, shared by MCP and APIs."""
from input_integrity import InputBlocked
import json,copy
from review_context import canonical,digest
from review_render import lookup_text,lookup_response_payload,lookup_wire_bytes

def setup(db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS review_render_artifacts(request TEXT PRIMARY KEY REFERENCES requests,data TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS review_deliveries(request TEXT REFERENCES requests,render_hash TEXT NOT NULL,kind TEXT NOT NULL,key TEXT NOT NULL,data TEXT NOT NULL,PRIMARY KEY(request,render_hash,kind,key));
    ''')

def enabled(snapshot):return snapshot.get('transport_version')=='review_text.1'

def prepare(snapshot,config):
    """Apply the selected presentation without replacing the stage contract."""
    if enabled(snapshot):return snapshot
    presentation=config.get('input_presentation')
    if presentation is None:
        limits = snapshot.get('_transport_limits') or {}
        if (config.get('backend') == 'codex' and snapshot.get('_analysis_plan')
                and limits.get('version') == 'bounded_legacy.1'):
            # Pin the encoding at dispatch, not at page read time. Historical
            # requests retain their exact offsets and evidence receipts.
            from mcp_wire import JSON_PAGE, REPEAT_NOTICE
            return dict(snapshot, _transport_limits=dict(limits, review_page=JSON_PAGE,
                        repeat_page=REPEAT_NOTICE))
        return snapshot
    if presentation not in ('markdown','json'):raise ValueError('不支援的模型閱讀格式')
    if config.get('instruction_role','system') not in ('system','compat'):raise ValueError('不支援的 API 規則模式')
    import page_capacity
    result=copy.deepcopy(snapshot)
    result.update(input_presentation=presentation,transport_version='review_text.1')
    result['data_contract_version']='review_data.v3'
    result.setdefault('output_contract_version','review_output.v1')
    result['_render']=page_capacity.render(result,presentation,config)
    return result

def bind(store,rid,snapshot):
    bundle=snapshot['_render']
    old=store.db.execute('SELECT data FROM review_render_artifacts WHERE request=?',(rid,)).fetchone()
    if old and json.loads(old[0])!=bundle:raise ValueError('核對呈現版本已變更')
    store.db.execute('INSERT OR IGNORE INTO review_render_artifacts VALUES(?,?)',(rid,canonical(bundle)))
    return bundle

def delivered(store,rid,snapshot,kind,key,spans):
    store.db.execute('INSERT OR IGNORE INTO review_deliveries VALUES(?,?,?,?,?)',(rid,snapshot['_render']['render_hash'],kind,str(key),canonical(spans)))

def page(store,rid,snapshot,number):
    bundle=bind(store,rid,snapshot)
    if type(number) is not int or not 0<=number<len(bundle['pages']):raise ValueError('核對頁碼無效')
    p=bundle['pages'][number];delivered(store,rid,snapshot,'page',number,p['source_spans'])
    return {'_presentation_kind':'review_text','page':number,'total_pages':len(bundle['pages']),'render_hash':bundle['render_hash'],'content_sha256':p['content_sha256'],'content_type':p['content_type'],'text':p['text']}

def deliver_initial(store,rid,snapshot):
    bundle=bind(store,rid,snapshot)
    for p in bundle['pages']:delivered(store,rid,snapshot,'page',p['page'],p['source_spans'])

def deliver_lookup(store,rid,snapshot,result):
    rows=result.get('hits',result.get('occurrences',[result]));spans=[]
    for row in rows:
        if 'source_text' not in row:continue
        uid=row['unit_id'];text=row['source_text'];offset=row.get('offset',0)
        source=snapshot['_sources'].get(uid)
        if source is None or source['text'][offset:offset+len(text)]!=text:raise ValueError('回查內容與原文位置不符')
        spans.append({'unit_id':uid,'start_cp':offset,'end_cp':offset+len(text),'text':text,'source_sha256':source['source_sha256']})
    delivered(store,rid,snapshot,'lookup',digest(result),spans)

def lookup_response(store,rid,snapshot,result):
    bounds=snapshot.get('_transport_limits',{})
    if bounds.get('version')=='bounded_legacy.1' and lookup_wire_bytes(snapshot,result)>bounds['max_tool_result_bytes']:
        raise InputBlocked('回查呈現超過傳輸預算；未記錄為已交付，請細分資料')
    payload=lookup_response_payload(snapshot,result)
    deliver_lookup(store,rid,snapshot,result)
    return payload

def complete(store,rid,snapshot):
    from mcp_wire import evidence_ready
    if not evidence_ready(store,rid):return False
    got={r['key'] for r in store.rows("SELECT key FROM review_deliveries WHERE request=? AND render_hash=? AND kind='page'",(rid,snapshot['_render']['render_hash']))}
    return got=={str(p['page']) for p in snapshot['_render']['pages']}

def exposed(store,rid,snapshot):
    groups={}
    for row in store.rows('SELECT data FROM review_deliveries WHERE request=? AND render_hash=?',(rid,snapshot['_render']['render_hash'])):
        for span in json.loads(row['data']):groups.setdefault(span['unit_id'],[]).append(span)
    result={}
    for uid,spans in groups.items():
        merged=[]
        for s in sorted(spans,key=lambda s:(s['start_cp'],s['end_cp'])):
            if merged and s['start_cp']<=merged[-1][1]:merged[-1][1]=max(merged[-1][1],s['end_cp'])
            else:merged.append([s['start_cp'],s['end_cp']])
        result[uid]=[snapshot['_sources'][uid]['text'][a:b] for a,b in merged]
    if snapshot.get('_text_projection') and snapshot.get('check_stage') and complete(store,rid,snapshot):
        # Only a completed request proves delivery of both the reference
        # and the original, even when they fall on different MCP pages.
        import chapter_review
        visible=chapter_review.public(snapshot)
        if visible.get('content_refs'):
            by_id=chapter_review.units(visible)
            for row in (u for c in visible['draft_chapters'] for u in c['units']):
                uid=row['unit_id']
                if isinstance(row['source_text'],dict):
                    value=by_id[uid]['source_text']
                    if snapshot['_sources'][uid]['text']==value:
                        result[uid]=[value]
    return result

def messages(snapshot,contract):
    import review_contracts
    bundle=snapshot['_render']
    rules=snapshot.get('output_contract',contract)+'\n'+snapshot.get('context_contract','')+'\n資料頁依 path 與範圍排列；讀完所有頁面，跨頁是同一內容的續文。只回傳原指定 JSON，不要回傳 Markdown。'
    if snapshot.get('data_contract_version')=='review_data.v3':rules+='\nreference 區塊表示其 path 的文字逐字等同 target_path，請讀取該目標完整文字；這不是缺漏。不同譯稿仍分開呈現，原文不以譯文代替。'
    rules=review_contracts.contract(snapshot,rules)
    data='\n\n'.join('資料頁 '+str(p['page']+1)+'/'+str(len(bundle['pages']))+'\n'+p['text'] for p in bundle['pages'])
    return [{'role':'system','content':rules},{'role':'user','content':data}]
