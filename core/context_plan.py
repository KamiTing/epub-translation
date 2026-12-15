"""Reversible source windows; model chunks never redefine EPUB paragraphs."""
import hashlib,re,json,unicodedata
from input_integrity import InputBlocked
from review_context import digest

SENTENCE_END=re.compile(r'[。！？!?]+[」』”’]*|\r\n|\r|\n')
TOKEN=re.compile(r'\[\[[a-f0-9]{8}:\d+\]\]')
CLAUSE_END=re.compile(r'[、，,；;：:]+|[ \t]+')
FRAGMENT_RULE='正文的相邻行可能是同一段的连续片段。逐行翻译，只翻译给出的文字，不补全未出现的内容，不添加标点来结束未完的句子；程序会还原原段落。\n'

def protected_forms(assignment):
    from term_forms import mappings
    from person_context import translation_rules
    source=assignment.get('source_text','')
    terms={s for term in assignment.get('terms',[]) for s,_ in mappings(term) if s}
    terms.update(r['source'] for r in translation_rules(assignment,source) if r.get('source'))
    terms.update(assignment.get('_immutable_spans',()))
    terms.update(r['source'] if assignment.get('_line_origins') and 'end_cp' in r else r['context']
                 for r in assignment.get('person_context',{}).get('confirmed_occurrences',[]) if r.get('context'))
    return terms

def safe_boundaries(text,protected_terms=()):
    """Code-point offsets outside tokens, approved forms and Unicode clusters."""
    spans=[(m.start(),m.end()) for m in TOKEN.finditer(text)]
    for term in set(protected_terms):
        if not isinstance(term,str) or not term:continue
        start=0
        while (pos:=text.find(term,start))>=0:
            spans.append((pos,pos+len(term)));start=pos+1
    # Latin identifiers and numeric expressions are indivisible too.
    spans.extend((m.start(),m.end()) for m in re.finditer(r'[A-Za-z0-9]+(?:[._\-\u2019\'][A-Za-z0-9]+)*',text))
    blocked=set()
    for start,end in spans:blocked.update(range(start+1,end))
    regional=0
    for i,ch in enumerate(text):
        cp=ord(ch)
        if i and (unicodedata.category(ch) in ('Mn','Mc','Me') or ch=='\u200d' or text[i-1]=='\u200d'
                  or 0x1f3fb<=cp<=0x1f3ff or 0xe0020<=cp<=0xe007f
                  or (text[i-1]=='\r' and ch=='\n')):blocked.add(i)
        if 0x1f1e6<=cp<=0x1f1ff:
            if regional%2:blocked.add(i)
            regional+=1
        else:regional=0
    return [i for i in range(1,len(text)+1) if i not in blocked]

def budgets(config):
    """Explicit proxy limits, not invented provider context-window metadata."""
    def number(key,default,minimum=1):
        value=config.get(key,default)
        if type(value) is not int or not minimum<=value<=16000000:raise ValueError('上下文預算設定無效：'+key)
        return value
    reserve=number('output_reserve_tokens',4096)
    requested=number('input_budget_tokens',config.get('max_source_chars',80000)*4)
    window=config.get('context_window_tokens')
    if window is not None:
        window=number('context_window_tokens',None)
        if window<=reserve:raise InputBlocked('模型容量不足以保留設定的輸出空間')
        requested=min(requested,window-reserve)
    return {'model_context_tokens':window,'context_limit_source':'explicit_configuration' if window else 'not_reported',
            'effective_input_budget_tokens':requested,'output_reserve_tokens':reserve,
            'input_budget_source':'explicit_configuration' if 'input_budget_tokens' in config else 'legacy_character_guard_times_four',
            'estimate_method':'utf8_byte_proxy_not_tokenizer','max_total_input_tokens':number('max_total_input_tokens',min(16000000,requested*4)),
            'max_tool_result_bytes':6144,'max_integrity_rounds':number('max_integrity_rounds',64),
            'unobserved_provider_overhead':'unknown; this is an application budget, not a provider guarantee'}

def size(value):
    return len(json.dumps(value,ensure_ascii=False,separators=(',',':')).encode('utf8'))

def local_config(config,context,reserve):
    effective=dict(config,output_reserve_tokens=config.get('output_reserve_tokens',reserve))
    original=budgets(effective)
    effective.update(context_window_tokens=min(context,config.get('context_window_tokens',context)),
                     max_total_input_tokens=original['max_total_input_tokens'])
    budgets(effective)
    return effective

def initial_budget_config(config):
    if config.get('backend')!='chat':return config
    mode=config.get('output_mode')
    if mode in ('sakura','galtransl'):
        return local_config(config,4096 if mode=='sakura' else 8192,2048 if mode=='sakura' else 4096)
    if mode=='structured':
        from model_routes import ollama_schema
        if ollama_schema(config):
            return local_config(config,8192,1024)
    return config

def local_payload(config,prompt,context,reserve):
    effective=local_config(config,context,reserve)
    options={'num_ctx':effective['context_window_tokens'],
             'num_predict':effective['output_reserve_tokens'],'temperature':0.2}
    # Validate explicit values before they reach a local inference service.
    budgets(dict(config,context_window_tokens=options['num_ctx'],output_reserve_tokens=options['num_predict']))
    return {'model':config['model'],'prompt':prompt,'raw':True,'stream':False,'keep_alive':'5m','options':options}

def local_fits(config,prompt,context,reserve,legacy_limit):
    payload=local_payload(config,prompt,context,reserve)
    effective=budgets(dict(config,context_window_tokens=payload['options']['num_ctx'],output_reserve_tokens=payload['options']['num_predict']))
    return len(prompt.encode('utf8'))<=legacy_limit and size(payload)<=effective['effective_input_budget_tokens']

def build(snapshot,config,stage=None,request_id=None,book_id=None):
    import check_targets
    if check_targets.modern(snapshot):
        import chapter_review
        public=chapter_review.public(snapshot)
    else:
        import memory_wire
        public=memory_wire.present({k:v for k,v in snapshot.items() if not k.startswith('_')})
    optional={'previous_source','previous_chapter_summary','prior_examples'}
    targets=[]
    for chapter in snapshot.get('draft_chapters',[]):
        for unit in chapter['units']:
            targets.append({'unit_id':unit['unit_id'],'chapter':chapter['chapter'],
                            'candidate_ref':unit.get('revision'),'write_basis':{'selected_revision':unit.get('revision'),'unit_version':unit.get('version')}})
    if not targets and snapshot.get('unit_id'):targets=[{'unit_id':snapshot['unit_id'],'write_basis':snapshot.get('replacement_basis')}]
    readonly=[u['unit_id'] for c in snapshot.get('readonly_context',[]) for u in c['units']]
    sources=snapshot.get('_sources',{})
    refs=[{'field':k,'content_ref':'ctx:'+digest([k,v]),'bytes':size(v),'requirement':'optional' if k in optional else 'mandatory'} for k,v in sorted(public.items())]
    plan={'schema_version':'context_plan.v3','request_id':request_id,'book_id':book_id,'stage':stage or snapshot.get('check_stage',config.get('_pipeline_stage',snapshot.get('task','translate'))),
          'scope':{'target_unit_ids':[t['unit_id'] for t in targets],'readonly_unit_ids':readonly,'authorized_source_ids':snapshot.get('_scene_read',list(sources) or [t['unit_id'] for t in targets])},
          'targets':targets,'context_refs':refs,'mandatory_context_refs':[r['content_ref'] for r in refs if r['requirement']=='mandatory'],
          'optional_context_refs':[r['content_ref'] for r in refs if r['requirement']=='optional'],'omitted_optional_refs':[],
          'required_coverage':[{'unit_id':uid,'source_sha256':row.get('source_sha256'),'source_chars':len(row['text'])} for uid,row in sources.items() if uid in snapshot.get('window_scope',{}).get('required_source_ids',[t['unit_id'] for t in targets])],
          'budget':budgets(initial_budget_config(config) if snapshot.get('task')!='review_chapters' else config),'semantic_hash':digest(public),'observation':'refs describe stored material; they do not prove model delivery'}
    if check_targets.modern(snapshot):
        obligations={item['unit_id']:item for item in snapshot['check_items'] if item['kind']=='unit'}
        for row in targets:
            item=obligations[row['unit_id']]
            row.update(candidate_ref=item['target_version'],target_kind=item['target_kind'])
        plan['check_versions']={i['id']:i['target_version'] for i in snapshot['check_items']}
        plan['required_proofs']=[{k:v for k,v in e.items() if k!='quote'} for p in snapshot['proofs'].values()
                                for e in p['support']+p['counter']]
    if snapshot.get('_resolution',{}).get('graph_version'):
        context=snapshot['resolution_context']
        plan['scope']['readonly_unit_ids']=snapshot['window_scope']['required_source_ids']
        plan['check_versions']={i['id']:i['target_version'] for i in context['graph_items']}
        plan['required_coverage']=[dict(unit_id=e['unit_id'],start_cp=e['start_cp'],end_cp=e['end_cp'],
            source_sha256=sources[e['unit_id']]['source_sha256'],source_chars=e['end_cp']-e['start_cp'])
            for e in context['citations'].values()]
    if snapshot.get('_render'):
        from mcp_wire import limit_for,VERSION
        plan['budget']['review_page_bytes']=limit_for(snapshot)
        plan['budget']['wire_version']=VERSION
    plan['plan_id']='plan:'+digest(plan)
    return plan

def save(store,request,plan):
    store.db.execute('CREATE TABLE IF NOT EXISTS context_plans(request TEXT PRIMARY KEY,data TEXT)')
    store.db.execute('CREATE TABLE IF NOT EXISTS context_delivery_usage(request TEXT PRIMARY KEY,delivered_proxy INTEGER,calls INTEGER)')
    store.db.execute('INSERT INTO context_plans VALUES(?,?)',(request,json.dumps(plan,ensure_ascii=False)))

def charge_read(store,request,name,args,result,*,meta=None,cap=6144):
    import mcp_wire
    from input_integrity import operation
    if not mcp_wire.read(name):return
    response_bytes=mcp_wire.reserved(result);argument_bytes=size([name,args])
    amount=mcp_wire.envelope_bytes(response_bytes,meta)+argument_bytes
    has_plan=store.db.execute("SELECT 1 FROM sqlite_master WHERE name='context_plans'").fetchone()
    row=store.db.execute('SELECT data FROM context_plans WHERE request=?',(request,)).fetchone() if has_plan else None
    if row:
        plan=json.loads(row[0]);budget=plan['budget']
        old=store.db.execute('SELECT delivered_proxy,calls FROM context_delivery_usage WHERE request=?',(request,)).fetchone()
        delivered,calls=old if old else (0,0)
        if delivered+amount>budget['effective_input_budget_tokens']:raise InputBlocked('累計工具交付超過本次上下文預算，須分窗接續；未交付此頁')
        store.db.execute('INSERT OR REPLACE INTO context_delivery_usage VALUES(?,?,?)',(request,delivered+amount,calls+1))
    # Reserve the encoded response here. The bridge confirms the write separately.
    # Hash only: do not duplicate source text, query strings or credentials here.
    store.db.execute('CREATE TABLE IF NOT EXISTS context_tool_reads(id INTEGER PRIMARY KEY,request TEXT,tool TEXT,argument_bytes INTEGER,response_bytes INTEGER,delivery_hash TEXT)')
    seq=store.db.execute('INSERT INTO context_tool_reads(request,tool,argument_bytes,response_bytes,delivery_hash) VALUES(?,?,?,?,?)',
                     (request,name,argument_bytes,response_bytes,digest([name,args,result]))).lastrowid
    mcp_wire.stage(store,request,seq,operation(name,args),result,meta,cap)

def blocked_read(store,request,tool):
    """An attempt count, separate from receipts, text, budget and billable usage."""
    if not (isinstance(tool,str) and tool.startswith(('epub_get_','epub_review_','epub_lookup_','epub_term_'))):
        return
    store.db.execute("""CREATE TABLE IF NOT EXISTS context_blocked_reads(
        request TEXT,tool TEXT,calls INTEGER NOT NULL,PRIMARY KEY(request,tool))""")
    store.db.execute("""INSERT INTO context_blocked_reads VALUES(?,?,1)
        ON CONFLICT(request,tool) DO UPDATE SET calls=calls+1""",(request,tool))


def delivery_summary(store,request):
    result={'measurement':'conservative_mcp_envelope_bytes','recorded':False,'token_count':None,
            'hidden_provider_context_included':False,'calls':0,'argument_bytes':0,'response_bytes':0,
            'repeated_calls':0,'repeated_bytes':0,'tools':[],'blocked_calls':0,'blocked_tools':{}}
    if store.db.execute("SELECT 1 FROM sqlite_master WHERE name='context_blocked_reads'").fetchone():
        result['blocked_tools']=dict(store.db.execute(
            'SELECT tool,calls FROM context_blocked_reads WHERE request=?',(request,)))
        result['blocked_calls']=sum(result['blocked_tools'].values())
    if not store.db.execute("SELECT 1 FROM sqlite_master WHERE name='context_tool_reads'").fetchone():return result
    v2=store.db.execute("SELECT 1 FROM sqlite_master WHERE name='mcp_writes'").fetchone()
    details={}
    if v2:
        details={row[0]:row[1:] for row in store.db.execute(
            'SELECT read_id,data_bytes,written,elapsed_ms,page,cap,state FROM mcp_writes WHERE request=?',(request,))}
    rows=store.db.execute('SELECT id,tool,argument_bytes,response_bytes,delivery_hash FROM context_tool_reads WHERE request=? ORDER BY id',(request,)).fetchall()
    result.update(recorded=bool(rows),attempts=len(rows),legacy_calls=len(rows)-len(details),
                  written_bytes=0,confirmed_calls=0,pending_calls=0,failed_calls=0,
                  elapsed_ms=0,data_bytes=0,lookup_calls=0,estimated_calls=0,
                  pages=0,page_limit=0,reserved_bytes=0)
    if details:
        result['measurement']='mcp_wire.2' if len(details)==len(rows) else 'mixed'
    seen=set();groups={}
    for seq,tool,arguments,response,key in rows:
        result['reserved_bytes']+=response
        if seq in details:
            data,written,elapsed,page,cap,state=details[seq]
            if state in ('pending','failed'):
                result[state+'_calls']+=1
                continue
            result['confirmed_calls' if state=='written' else 'estimated_calls']+=1
            result['written_bytes']+=written or 0
            result['elapsed_ms']+=elapsed or 0
            result['data_bytes']+=data
            if page is not None:result['pages']+=1
            result['page_limit']=max(result['page_limit'],cap)
            response=written if written is not None else response
        if tool.startswith(('epub_review_','epub_term_','epub_lookup_')):result['lookup_calls']+=1
        group=groups.setdefault(tool,{'tool':tool,'calls':0,'argument_bytes':0,'response_bytes':0,'repeated_calls':0,'repeated_bytes':0})
        for target in (result,group):
            target['calls']+=1;target['argument_bytes']+=arguments;target['response_bytes']+=response
            if key in seen:target['repeated_calls']+=1;target['repeated_bytes']+=arguments+response
        seen.add(key)
    result['tools']=list(groups.values())
    return result

class ConversationBudget:
    def __init__(self,config):
        self.budget=budgets(config);self.total=0;self.rounds=0
    def before_call(self,payload):
        amount=size(payload)
        if amount>self.budget['effective_input_budget_tokens']:raise InputBlocked('本次完整對話與工具資料超過輸入預算，須分窗；未截斷或派送')
        if self.total+amount>self.budget['max_total_input_tokens']:raise InputBlocked('多輪補讀累計輸入預算已達上限，保留工作供分窗接續')
        self.total+=amount;self.rounds+=1
        return {'round':self.rounds,'rendered_bytes':amount,'estimated_tokens':amount,
                'cumulative_input_proxy':self.total,'estimate_method':self.budget['estimate_method'],'budget':self.budget}

def sentence_windows(text,fits,protected_terms=(),*,fits_at=None):
    if not isinstance(text,str):raise ValueError('分窗原文必須是文字')
    def accepts(start,part):
        return fits_at(start,part) if fits_at else fits(part)
    if not accepts(0,''):raise InputBlocked('必要規則與提示本身已超過輸入預算；不可省略人工要求')
    if not text:return []
    result=[];start=0
    ends=[m.end() for m in SENTENCE_END.finditer(text)]+[len(text)]
    safe=safe_boundaries(text,protected_terms);safe_set=set(safe)
    clauses=[m.end() for m in CLAUSE_END.finditer(text)]
    while start<len(text):
        low,high,best=1,len(text)-start,0
        while low<=high:
            size=(low+high)//2
            if accepts(start,text[start:start+size]):best=size;low=size+1
            else:high=size-1
        valid=[end for end in ends if start<end<=start+best and end in safe_set];kind='sentence'
        if not valid:
            valid=[end for end in clauses if start<end<=start+best and end in safe_set];kind='clause'
        if not valid:
            valid=[end for end in safe if start<end<=start+best];kind='fragment'
        if not valid:raise InputBlocked('不可分割的名稱、格式標記或字元組合超過輸入預算；未截斷原文')
        end=max(valid);part=text[start:end]
        if not accepts(start,part):raise InputBlocked('實際分窗模板超過預算，未派送')
        result.append({'start_cp':start,'end_cp':end,'text':part,'boundary_kind':kind,
                       'continues_before':start>0,'continues_after':end<len(text),
                       'source_sha256':hashlib.sha256(part.encode('utf8')).hexdigest()})
        start=end
    return result

def expand_lines(lines,fits,protected_terms=(),*,fits_at=None):
    expanded=[];owners=[];mapping=[]
    for index,line in enumerate(lines):
        check=(lambda start,part:fits_at(index,start,part)) if fits_at else None
        windows=sentence_windows(line,fits,protected_terms,fits_at=check)
        for window in windows:
            expanded.append(window['text']);owners.append(index)
            mapping.append(dict(window,line=index,window=len(mapping)))
    return {'schema_version':'source_windows.v2','lines':expanded,'owners':owners,'mapping':mapping,'original_lines':len(lines),
            'original_sha256':[hashlib.sha256(line.encode('utf8')).hexdigest() for line in lines]}

def merge_lines(plan,translated):
    if len(translated)!=len(plan['owners']):raise InputBlocked('分窗譯文覆蓋不完整，不可合併保存')
    if any(not isinstance(text,str) or not text.strip() for text in translated):raise InputBlocked('分窗譯文有空白或無效片段，不可合併保存')
    if plan.get('schema_version')=='source_windows.v2':
        cursors=[0]*plan['original_lines'];source=['']*plan['original_lines']
        if len(plan['mapping'])!=len(plan['owners']):raise InputBlocked('分窗對齊表缺漏')
        for owner,row in zip(plan['owners'],plan['mapping']):
            if not 0<=owner<len(cursors) or row['line']!=owner or row['start_cp']!=cursors[owner] or row['end_cp']-row['start_cp']!=len(row['text']):raise InputBlocked('分窗對齊位置缺漏或重複')
            if hashlib.sha256(row['text'].encode('utf8')).hexdigest()!=row['source_sha256']:raise InputBlocked('分窗原文內容已變更')
            cursors[owner]=row['end_cp'];source[owner]+=row['text']
        if [hashlib.sha256(line.encode('utf8')).hexdigest() for line in source]!=plan['original_sha256']:raise InputBlocked('分窗原文覆蓋不完整')
    result=['']*plan['original_lines']
    for index,text in zip(plan['owners'],translated):result[index]+=text
    return result
