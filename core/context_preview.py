"""Local, non-dispatching preview of the paragraph-based window plan.

These plans are not provider wire payloads. No prompt text, API keys, model
sessions, or continuation handles are accepted from the renderer.
"""
from model_routes import API_BACKENDS
from bisect import bisect_left
from dataclasses import replace
import json
from urllib.parse import urlsplit

import chapter_labels
import context_access as access
import context_boundaries as boundaries
import context_plan
import context_positions as positions
import dispatch_state
import name_rules
import person_search
import term_forms
import translation_plan
import volume_plan
from store import Conflict


# role, allowed output, target span count, neighbour turns, planning cap (bytes)
STAGES = {
    'preread': ('source_only','僅供檢視原文',16,2,4608),
    'translate': ('translation','提出初稿',16,2,4608),
    'understand': ('understanding','提出章節大綱、關係與修正候選',72,5,24000),
    'audit': ('audit','獨立判定候選與證據',8,3,5600),
    'recheck': ('understanding','核對待採用版本',4,2,3900),
    'repair': ('understanding','僅提出指定問題的修正候選',1,2,2600),
}
REASONS = {
    'locked':'人工鎖定','finalized':'已人工定案','stale':'人工定案依據已變動，仍受保護',
    'draft':'有未儲存的人工稿','unknown':'派送結果未確認，禁止重送','scene':'場景分隔線',
    'contents':'目錄','publication':'出版資訊','reuse':'沿用已選初稿',
    'unsafe':'此範圍不能安全拆分或對齊',
}
PROFILE_KEYS = {'protocol','service_kind','backend','model','base_url','local_only','output_mode','draft_policy',
                'max_source_chars','context_window_tokens','output_reserve_tokens',
                'input_budget_tokens','max_total_input_tokens','max_integrity_rounds'}


def destination(profile):
    backend = profile.get('backend','')
    if backend=='convert':
        return '本機文字轉換'
    if backend in ('codex','antigravity','external','external_mcp','mcp'):
        if profile.get('local_only'):
            return '已限制僅本機，禁止外送'
        return {'codex':'Codex 遠端','antigravity':'Antigravity 遠端',
                'external':'外部 MCP，實際目的地未知','external_mcp':'外部 MCP，實際目的地未知','mcp':'外部 MCP，實際目的地未知'}[backend]
    if backend not in API_BACKENDS:
        return '尚未選擇服務'
    url = urlsplit(profile.get('base_url',''))
    if url.scheme not in ('http','https') or not url.hostname or url.username or url.password:
        raise ValueError('服務網址無效或包含憑證')
    local = url.hostname in ('127.0.0.1','localhost','::1')
    if not local and profile.get('local_only'):
        return '已限制僅本機，禁止外送'
    host = '['+url.hostname+']' if ':' in url.hostname else url.hostname
    return ('本機端點 ' if local else '遠端端點 ')+host+(':'+str(url.port) if url.port else '')


def budget(profile,stage):
    config = context_plan.initial_budget_config(profile) if stage=='translate' else profile
    values = context_plan.budgets(config)
    limit = min(values['effective_input_budget_tokens'],values['max_total_input_tokens'])
    # Leave room for a future rendered envelope. This is an allowance, not
    # an assertion about the provider's hidden token costs.
    allowance = min(2048,max(128,limit//8))
    usable = max(0,limit-allowance)
    size = min(usable*2//3,STAGES[stage][-1])
    if stage in ('translate','repair'):
        size = min(size,values['output_reserve_tokens'])
    return dict(input_limit=limit,available=usable,allowance=allowance,
                model_context=values['model_context_tokens'],output_reserve=values['output_reserve_tokens'],
                page_bytes=values['max_tool_result_bytes'],total_limit=values['max_total_input_tokens'],
                source=values['input_budget_source'],target_limit=max(1,size),
                actual_tokens=None,provider_overhead=None,dispatched=0)


def protect(store,book,blocks,stage,config):
    unresolved = set()
    if store.db.execute("SELECT 1 FROM sqlite_master WHERE name='request_dispatches'").fetchone():
        for row in store.db.execute(f"""SELECT DISTINCT r.snapshot,r.unit FROM request_dispatches d
                JOIN requests r ON r.id=d.request JOIN jobs j ON j.id=r.job
                WHERE j.book=? AND d.state IN {dispatch_state.OPEN} AND r.receipt IS NULL""",(book,)):
            unresolved.update(dispatch_state.targets(json.loads(row[0]),row[1]))
    reuse = stage=='translate' and translation_plan.policy(config)!='retranslate'
    for b in blocks:
        if not b.protection:
            if b.unit in unresolved:
                b.protection='unknown'
            elif b.revision and reuse:
                b.protection='reuse'


def region(spans, ids):
    """Merge adjacent sentences only where the same physical block owns them."""
    result = []
    for i in ids:
        s = spans[i]
        if result and result[-1].index==s.index and result[-1].end==s.start and result[-1].scope==s.scope:
            last = result[-1]
            result[-1] = replace(last,end=s.end,flags=tuple(sorted(set(last.flags+s.flags))))
        else:
            result.append(s)
    return result


def entry(span, stage, *, readonly=False, later=False):
    b = span.block
    source = span.text
    item = dict(paragraph=span.index+1,cp=[span.start,span.end],source=source,
                flags=list(span.flags),reason=REASONS.get(span.protect,''),id=b.key,
                revision=b.revision if not later else None)
    # A clipped view must not reveal a reading from the next span. These
    # editor-only notes are intentionally not included in the model material.
    import inline_groups
    notes=[]
    for obj in b.attachments:
        a,z=obj['cp']
        if obj['kind']=='ruby' and span.start<=a<z<=span.end:
            notes.append(dict(cp=[a,z],**inline_groups.ruby_note(b.text[a:z],obj.get('reading',''))))
    if notes:
        item['ruby']=notes
    if '說話者提示' in span.flags:
        hint = boundaries.speaker_hint(source)
        if hint:
            item['speaker_hint'] = hint
    # Neither unsaved text nor later translations enter an earlier context.
    if stage not in ('translate','preread') and not later and span.protect not in ('draft','unknown'):
        if not readonly:
            pairs = dict(b.ruby_pairs)
            for note in notes:
                pair = pairs.get(tuple(note['cp']))
                if tuple(note['cp']) in b.source_only_ruby:
                    note['source_only']=True
                if pair:
                    note.update(selected=b.target[slice(*pair)],selected_cp=list(pair))
            if any(a<span.end and z>span.start for a,z in b.local_retries):
                item['local_retry']=True
        link = b.aligned(span.start,span.end)
        if link:
            item.update(draft=b.draft_at(link),draft_ref=link)
        elif not readonly:
            item['missing'] = ('尚無初稿' if b.alignment=='missing' else
                               '缺少可靠的雙邊對齊，未按字數切取譯文')
    return item


def evidence(store,book,scope,units,targets,terms,rules,stage,*,display_sources=None):
    """Only matching approved spellings. No global aliases or free-form notes."""
    result = []
    seen = set()
    def add(kind,original,target,location,required=True,chapter=None):
        key = (kind,original,target,location)
        if key not in seen:
            result.append(dict(kind=kind,source=original,target=target,location=location,required=required))
            if chapter is not None and display_sources is not None:
                display_sources[location] = chapter
            seen.add(key)
    for span in targets:
        text = span.text
        for term in terms:
            if term['kind']=='記憶':
                continue
            for original,target in term_forms.mappings(term):
                if original and original in text:
                    add('核准'+term['kind'],original,target,'第 %d 段'%(span.index+1))
        block = span.block
        for rule in rules:
            if rule['source'] not in text:
                continue
            if any(m['unit_id']==block.unit and block.source_offsets[span.start]>=m['minimum_cp']
                   for m in rule['eligible_mentions']):
                add('章內已核對稱呼',rule['source'],rule['target'],'第 %d 段'%(span.index+1))
        unit = units[block.unit]
        # Occurrence decisions use the normalized review view. A position that
        # cannot be proven in the current view is never guessed from a name.
        for choice in person_search.current_choices(store,unit):
            x,y = [bisect_left(block.source_offsets,name_rules.raw_boundary(unit,choice[k]))
                   for k in ('start_cp','end_cp')]
            if span.start<=x<y<=span.end and block.text[x:y]==choice['source']:
                from knowledge_route import occurrence_details
                placed=occurrence_details(text,choice['source'],x-span.start,y-span.start)
                location='第 %d 段第 %d～%d 字，片內第 %d 個「%s」'%(
                    span.index+1,x+1,y,placed['ordinal'],choice['source'])
                add('人工逐處指定',choice['source'],choice['target'],location)
    if stage=='translate' and scope['before']:
        from understanding import approved_context
        previous = approved_context(store,book,access=scope)
        for chapter,summary in access.approved_summaries(previous,scope).items():
            add('前情參考','核准章摘',summary['chapter_summary'],'第 %d 章'%(chapter+1),False,chapter)
    if stage!='translate' and scope['before'] and store.db.execute(
            'SELECT 1 FROM pipeline_memory WHERE book=? AND chapter<? LIMIT 1',(book,scope['before'])).fetchone():
        from book_pipeline import memory
        source = '\n'.join(s.text for s in targets)
        for item in memory(store,book,access=scope):
            access.require(scope,[item])
            for entity in item['graph'].get('entities',[]):
                name = entity.get('canonical_source')
                if name and name in source and entity.get('target'):
                    add('前章機器核對，僅供參考',name,entity['target'],'第 %d 章'%(item['chapter']+1),False,item['chapter'])
                    if sum(not e['required'] for e in result)>=2:
                        break
            if sum(not e['required'] for e in result)>=2:
                break
    return result


def planning_index(store,book,units,blocks,limit):
    terms = store.terms(book)
    names = {s for t in terms if t['kind']!='記憶' for s in term_forms.sources(t) if s}
    rules = []
    if store.db.execute("SELECT 1 FROM sqlite_master WHERE name='machine_name_rules'").fetchone():
        rules = name_rules.effective(store,book,[dict(u,unit_id=u['id']) for u in units])
    reveals = boundaries.rule_edges(blocks,rules,{u['id']:u for u in units})
    spans = boundaries.index(blocks,names,reveals,limit=limit)
    return terms,rules,spans


def _select(spans, blocks, request, costs, stage):
    key = request.get('position')
    if key is None:
        uid = request.get('unit')
        part = request.get('part')
        focus = next((i for i,s in enumerate(spans) if uid==s.block.unit and (not part or part==s.block.block)),None)
        if focus is not None and 'source_cp' in request:
            block = spans[focus].block
            raw = request['source_cp']
            if type(raw) is not int or raw<0 or block.revision:
                raise Conflict('定位游標與原稿版本不符')
            cp = min(len(block.text)-1,bisect_left(block.source_offsets,raw))
            focus = next(i for i in range(focus,len(spans)) if spans[i].end>cp)
            key = dict(id=block.key,cp=cp)
    else:
        if not isinstance(key,dict) or set(key)!={'id','cp'} or type(key['cp']) is not int:
            raise ValueError('請重新選擇段落')
        focus = next((i for i,s in enumerate(spans) if s.block.key==key['id'] and s.start<=key['cp']<s.end),None)
    if focus is None:
        raise Conflict('找不到該章的有效段落，請重新選取')
    # Keep the exact anchor when switching tasks even if the window is regrouped.
    cursor = key or dict(id=spans[focus].block.key,cp=spans[focus].start)
    cap = costs['target_limit']
    previous_window = -1
    for selected in boundaries.windows(spans,cap,max_items=STAGES[stage][2]):
        if selected[0]<=focus<=selected[-1]:
            break
        previous_window = selected[0]
    def at(i):
        return dict(id=spans[i].block.key,cp=spans[i].start) if 0<=i<len(spans) else None
    anchor = spans[focus]
    loc = anchor.block.locate(anchor.start,anchor.end)
    where = dict(cursor=cursor,paragraph=anchor.index+1,total=len(blocks),
                 location=loc,scene=anchor.scene+1,flags=list(anchor.flags),
                 previous=at(previous_window),following=at(selected[-1]+1),
                 previous_paragraph=dict(id=blocks[anchor.index-1].key,cp=0) if anchor.index else None,
                 next_paragraph=next((at(i) for i in range(focus+1,len(spans)) if spans[i].index>anchor.index),None))
    return where,selected


def _neighbours(spans, selected, stage):
    left,right = selected[0],selected[-1]
    scope = spans[left].scope
    earlier,later = [],[]
    # A later draft, any source beyond a release, or a protected workspace
    # draft is not a search result. Extra read candidates are source-only.
    for direction,idx,out in ((-1,left-1,earlier),(1,right+1,later)):
        maximum = 32 if stage=='understand' else (10 if direction<0 else 2)
        while len(out)<maximum and 0<=idx<len(spans):
            s = spans[idx]
            if s.scope!=scope or s.protect in ('draft','unknown','unsafe'):
                break
            out.append(idx)
            idx += direction
    radius = STAGES[stage][3]
    for distance in range(max(len(earlier),len(later))):
        for indices in (earlier,later):
            if distance>=len(indices):
                continue
            i = indices[distance]
            linked = distance==0 and spans[max(left,i)].join>=6
            yield i,linked,distance<radius


def prior_candidates(store,book,chapter,units,targets,entries,stage):
    """Only the newest review with an intact revision may contribute a candidate.

    Limit the query to reviews covering this chapter alone. Never show an
    earlier proposal, a different chapter's rationale, or speculative text
    located by similarity. An audit must not see its own previous verdict.
    """
    if stage not in ('audit','recheck','repair'):
        return 0
    ids = {s.block.unit for s in targets}
    latest = {}
    for row in store.db.execute("""
        SELECT cr.id,f.unit,f.state,f.candidate,rv.text,
               json_extract(cr.snapshot,'$._sources."' || f.unit || '".source_sha256') AS hash,
               json_extract(u.value,'$.revision') AS base,
               json_extract(u.value,'$.version') AS version,
               pc.audit, CASE WHEN json_valid(bp.config)
                   THEN json_type(bp.config,'$.workflow.audit')='false'
                   ELSE 0 END AS audit_skipped
        FROM review_findings f JOIN chapter_reviews cr ON cr.id=f.review
        JOIN revisions rv ON rv.id=f.candidate AND rv.unit=f.unit
        JOIN json_each(cr.snapshot,'$.draft_chapters[0].units') u
             ON json_extract(u.value,'$.unit_id')=f.unit
        LEFT JOIN pipeline_chapters pc ON pc.review=f.review AND pc.chapter=?
        LEFT JOIN book_pipelines bp ON bp.id=pc.run AND bp.book=cr.book
        WHERE cr.book=? AND f.unit IN (SELECT value FROM json_each(?))
          AND json_array_length(cr.snapshot,'$.draft_chapters')=1
          AND json_extract(cr.snapshot,'$.draft_chapters[0].chapter')=?
          AND NOT EXISTS (
            SELECT 1 FROM chapter_reviews n, json_each(n.snapshot,'$.draft_chapters') c,
                          json_each(c.value,'$.units') target
            WHERE n.book=cr.book AND n.rowid>cr.rowid
              AND json_extract(c.value,'$.chapter')=?
              AND json_extract(target.value,'$.unit_id')=f.unit)
        ORDER BY cr.rowid DESC, f.rowid DESC, pc.rowid DESC
        """,(chapter,book,json.dumps(sorted(ids)),chapter,chapter)):
        import reference_examples
        if reference_examples.current_review(store,book,row['id']):
            latest.setdefault(row['unit'],row)
    count = 0
    for s,entry_ in zip(targets,entries,strict=True):
        b = s.block
        row = latest.get(b.unit)
        if not row or b.protection or not entry_.get('draft') or row['state']!='generated':
            continue
        u = units[b.unit]
        if (row['hash'],row['base'],row['version'])!=(u['source_sha256'],u['selected'],u['version']):
            continue
        if (s.start,s.end)!=(0,len(b.text)):
            continue
        proposed = dict(u,selected=row['candidate'],selected_text=row['text'],_verified_cuts=())
        block = next((t for t in positions.project([proposed],b.source_version,b.section)
                      if t.key==b.key),None)
        if not block or not block.target or block.ref()!=b.ref():
            continue
        if stage=='recheck':
            # Missing or partial results never count as a passed audit. Only
            # an explicit opt-out in the stored workflow permits direct review.
            decision = next((d for d in json.loads(row['audit'] or '{}').get('decisions',[])
                            if d['id']=='unit:'+b.unit),None)
            if decision:
                entry_['verdict'] = decision['verdict']
                if decision['verdict']!='approved':
                    continue
            elif not row['audit_skipped']:
                continue
        entry_.update(candidate=block.target,candidate_ref=block.aligned(0,len(block.text)))
        count += 1
    return count


def _render(store,book,chapter,units,blocks,scope,request,config,stage):
    costs = budget(config,stage)
    protect(store,book,blocks,stage,config)
    terms,rules,spans = planning_index(store,book,units,blocks,costs['target_limit'])
    where,ids = _select(spans,blocks,request,costs,stage)
    focus = spans[ids[0]]
    targets = region(spans,ids)
    by_id = {u['id']:u for u in units}
    # Keep the legacy location byte cost and lookup binding. Resolve the
    # user-facing caption only after the packet and plan ID are final.
    display_sources = {}
    import role_preview
    role = role_preview.classify(stage, config, scope['language'])
    evidence_rows = [] if role == 'preread' else evidence(
        store,book,scope,by_id,targets,terms,rules,stage,display_sources=display_sources)
    if role in ('sakura','convert','plain'):
        evidence_rows = [row for row in evidence_rows if row['required']]
    import reference_examples
    target_units=[by_id[k] for k in dict.fromkeys(span.block.unit for span in targets)]
    references=reference_examples.preview(store,book,target_units,scope['language'],config,
                                          stage if role not in ('sakura','convert','plain') else 'none',
                                          '\n'.join(s.text for s in targets))
    series_pins=[]
    if stage=='understand':
        import analysis_forms,reference_delivery
        keys=[u['id'] for u in target_units]
        # This view only projects the contiguous selection. A full analysis
        # checks all writable and context units again before any dispatch.
        matches=analysis_forms.eligible(store,book,keys,scope['language'],
                reference_delivery.review_destination(store,book,config),scope=keys)
        for pin,item in matches:
            match=next((s for s in targets if s.block.unit==pin['unit'] and
                        analysis_forms._matches(s.text,item)),None)
            if match:
                series_pins.append(pin)
                evidence_rows.append(dict(kind='長篇核對'+item['kind'],source=item['source'],
                    target=item['target'],location='第 %d 段'%(match.index+1),required=True))
    if stage=='translate' and (role!='convert' or scope['language']=='zh-Hans'):
        import reference_delivery
        for key in dict.fromkeys(span.block.unit for span in targets):
            for m in reference_delivery.rules(store,by_id[key],scope['language'],
                                              reference_delivery.is_remote(config),terms,positioned=role=='sakura'):
                term=m['term']
                match=next((s for s in targets if s.block.unit==key and
                            reference_delivery.span_hit(store,by_id[key],m,s)),None)
                if match:
                    series_pins.append(m['pin'])
                    kind='本段人工指定' if m['pin'].get('manual_id') else '系列核准'+term['kind']
                    evidence_rows.append(dict(kind=kind,source=term['source'],
                        target=term['target'],location='第 %d 段'%(match.index+1),required=True))
    notices,blocked = [],[]
    selected = [entry(s,stage) for s in targets]
    matched = prior_candidates(store,book,chapter['id'],by_id,targets,selected,stage)
    if focus.protect:
        blocked.append(REASONS[focus.protect]+'，僅供檢視')
    blocked.extend(e['missing'] for e in selected if e.get('missing'))
    if stage in ('audit','recheck','repair'):
        notices.append({'audit':'審核要比對現稿與修正候選。','recheck':'複查比對原文和待採用版本。啟用審核時，只帶入已通過的修正候選。',
                        'repair':'實際修正需指定問題與可改區間。'}[stage]+('可對照 %d 段同版本候選。'%matched if matched else '沒有可安全對照的同版候選。'))
    if stage=='recheck' and any(e.get('candidate') and not e.get('verdict') for e in selected):
        notices.append('原工作未啟用審核，這些候選由複查直接核對。')
    provider = destination(config)
    if '禁止外送' in provider:
        blocked.append('此服務不符合僅本機限制')
    if role!='preread' and not config.get('model') and config.get('backend')!='convert':
        notices.append('未選模型，按目前設定試算。')
    if stage=='translate' and config.get('output_mode') in ('sakura','galtransl','plain'):
        notices.append('純文字通道的唯讀內容僅供本機參照，不併入待譯正文。')
    if stage=='translate' and config.get('backend') in API_BACKENDS and config.get('output_mode','legacy') in ('structured','legacy'):
        notices.append('JSON 初譯只接受待譯行號。視容量附同場景前後各一段原文，僅供參照。')
    if stage=='translate' and any(e.get('ruby') for e in selected):
        notices.append('段落下方可核對原稿的讀音或著重號，中文譯文保留著重號。')
        if config.get('backend') in API_BACKENDS:
            notices.append('初譯連讀底字與前後文。一般日文讀音若無法精確對位，會保留整句譯文。其他格式只補譯受影響的行。')
    # Count each projected field once. Diagnostic UI, raw offsets and hashes
    # are not a proposal to send them to a model.
    def material(e):
        return {k:e[k] for k in ('paragraph','cp','source','draft','candidate','verdict','speaker_hint') if k in e}
    required = [e for e in evidence_rows if e['required']]
    first = dict(stage=stage,targets=[material(e) for e in selected],context=[],evidence=required)
    optional = []
    nearby = []
    for i,mandatory,preferred in _neighbours(spans,ids,stage):
        span = spans[i]
        if mandatory:
            row = entry(span,stage,readonly=True,later=i>ids[-1])
            row['required']=True
            first['context'].append(material(row))
            nearby.append((i,row))
        else:
            optional.append((i,preferred))
    costs['required_bytes'] = context_plan.size(first)
    if costs['required_bytes']>costs['available']:
        blocked.append('目標和必讀資料超出輸入預算 %d bytes，需縮小範圍。'%(costs['required_bytes']-costs['available']))
    skipped = 0
    for evidence_item in (e for e in evidence_rows if not e['required']):
        first['evidence'].append(evidence_item)
        if context_plan.size(first)>costs['available']:
            first['evidence'].pop()
            skipped += 1
    if skipped:
        notices.append('預算不足，省略 %d 筆前章參考。'%skipped)
    lookups = []
    for i,preferred in optional:
        span = spans[i]
        if preferred:
            row = entry(span,stage,readonly=True,later=i>ids[-1])
            first['context'].append(material(row))
            if context_plan.size(first)<=costs['available']:
                nearby.append((i,row))
                continue
            first['context'].pop()
        lookups.append((i,dict(paragraph=span.index+1,cp=[span.start,span.end],
                               reason='首包預算不足' if preferred else '較遠的同場景原文',
                               bytes=len(span.text.encode()),id=access.digest(span.ref))))
    if not first['evidence'] and role!='preread':
        notices.append('沒有符合這段原文及可見範圍的核准對應或參考。')
    if references['channel'] and references['items']:
        first['prior_examples']=dict(instruction=reference_examples.RULES,items=[])
        for item in references['items']:
            first['prior_examples']['items'].append(item['example'])
            item['in_budget']=context_plan.size(first)<=costs['available']
            if not item['in_budget']:
                first['prior_examples']['items'].pop()
        if not first['prior_examples']['items']:
            first.pop('prior_examples')
    costs.update(first_bytes=context_plan.size(first),source_bytes=sum(len(e['source'].encode()) for e in selected),
                 lookup_bytes=sum(item['bytes'] for _,item in lookups))
    if costs['first_bytes']+costs['lookup_bytes']>costs['total_limit']:
        notices.append('若讀完全部補讀資料，預估超過累計上限。')
    # The preview is a read-only host view. Only these source references may
    # be proposed for future drafting. No accept/write grant is issued here.
    propose = not blocked and stage in ('translate','understand','repair')
    refs = [s.ref for s in targets] if propose else []
    decision = '僅供檢視' if blocked else STAGES[stage][1]
    used = sorted(set(ids+[i for i,_ in nearby+lookups]))
    versions = [(spans[i].block.key,spans[i].block.revision,spans[i].protect,
                 by_id[spans[i].block.unit]['version']) for i in used]
    import hierarchy_context
    permissions=hierarchy_context.describe(store,book,chapter['id'],stage,config) if role!='preread' else dict(
        read='本段及同場景可見原文',write='無，只試算原文範圍',prior_chapters=0,volume_note=None)
    projection=role_preview.describe(role,permissions,first,selected,references,blocked,skipped,len(series_pins))
    position_hash = access.digest([scope,permissions,where['cursor'],stage,provider,config.get('model'),costs,first,
                                   versions,blocked,[r for _,r in lookups],series_pins,references])
    if request.get('lookup') is not None:
        if request.get('plan_id')!=position_hash:
            raise Conflict('取用範圍或版本已改變，請重新預覽')
        idx = next((i for i,item in lookups if item['id']==request['lookup']),None)
        if idx is None:
            raise ValueError('位置不在可補讀範圍')
        span = spans[idx]
        return lookup_page(span,request.get('offset',0),costs['page_bytes'],position_hash,request['lookup'])
    series = store.db.execute('SELECT s.title,b.volume_order FROM series_books b JOIN series s ON s.id=b.series WHERE b.book=?',(book,)).fetchone()
    volume = next(v['title'] for v in volume_plan.view(store,book,include_signals=False) if chapter['id'] in v['chapters'])
    import knowledge_route
    selection=[knowledge_route.route(stage,'mapping',hit=r.get('required',False)) for r in evidence_rows]
    selection.extend(('lookup','context') for _ in lookups)
    selection.extend(('forbidden','scope') for _ in blocked)
    visible_evidence = first['evidence']
    if display_sources:
        titles = chapter_labels.for_book(store,book)
        visible_evidence = [dict(e, location=titles.get(display_sources[e['location']], '章名未載入'))
                            if e['location'] in display_sources else e for e in visible_evidence]
    return dict(hierarchy=permissions,retrieval=knowledge_route.summary(selection),projection=projection,
                references=references if series else None,version='window_preview.v1',plan_id=position_hash,stage=stage,where=where,
                series=series[0] if series else None,volume=volume,chapter=chapter['id'],
                language=scope['language'],role=STAGES[stage][0],decision=decision,
                destination=provider,model=config.get('model',''),budget=costs,
                targets=selected,proposable=refs,readonly=[v for _,v in sorted(nearby)],
                evidence=visible_evidence,lookups=[v for _,v in sorted(lookups)],
                notices=notices,blocked=list(dict.fromkeys(blocked)),
                restriction='僅限本書及本場景，後文只讀原文。已知揭露點、他章原文、未存稿、未授權對照本皆排除。')


def lookup_page(span,offset,limit,plan,key):
    if type(offset) is not int or not 0<=offset<len(span.text):
        raise ValueError('補讀位置無效')
    from evidence_paging import bounded_prefix
    def packet(chunk):
        end = offset+len(chunk)
        return dict(plan_id=plan,lookup=key,offset=offset,source=chunk,
                    cp=[span.start+offset,span.start+end],total=len(span.text),
                    next_offset=end if end<len(span.text) else None)
    edges = list(positions.cluster_edges(span.text))
    if offset not in edges:
        raise ValueError('補讀不可切開字素')
    prefix = bounded_prefix(span.text[offset:],packet,limit)
    stop = max(pos for pos in edges if pos<=offset+len(prefix))
    if stop<=offset:
        raise ValueError('單一字素超過補讀上限，請人工核對')
    return packet(span.text[offset:stop])


def preview(store,book,request):
    if not isinstance(request,dict) or set(request)-{'stage','chapter','unit','part','version','source_cp','profile','position','plan_id','lookup','offset'}:
        raise ValueError('預覽欄位不符')
    stage = request.get('stage')
    if not isinstance(stage,str) or stage not in STAGES:
        raise ValueError('不支援的預覽階段')
    profile = request.get('profile',{})
    if not isinstance(profile,dict) or set(profile)-PROFILE_KEYS:
        raise ValueError('預覽只接受模型類型與容量設定')
    for key,value in profile.items():
        if key=='local_only':
            if type(value) is not bool:
                raise ValueError('本機限制無效')
        elif key=='service_kind':
            if value not in ('llama_cpp','basalt'):
                raise ValueError('本機服務設定無效')
        elif key in ('protocol','backend','model','base_url','output_mode','draft_policy'):
            if not isinstance(value,str) or len(value)>2048:
                raise ValueError('模型設定無效')
        elif type(value) is not int or not 1<=value<=16000000:
            raise ValueError('容量設定無效')
    with store.lock:
        store.db.execute('SAVEPOINT context_preview')
        try:
            scope = access.scope(store,book,[request.get('chapter')])
            import chapter_routes
            language = chapter_routes._saved(store,book).get(str(request['chapter']))
            if language in chapter_routes.LANGUAGES:
                scope = dict(scope,language=language)
            chapter,units,blocks = positions.load(store,book,request['chapter'])
            if request.get('position') is None and 'source_cp' in request and not any(
                    u['id']==request.get('unit') and type(request['source_cp']) is int and
                    0<=request['source_cp']<=len(u['source_text']) for u in units):
                raise ValueError('原文游標超出範圍')
            if 'version' in request and not any(u['id']==request.get('unit') and
                    u['version']==request['version'] for u in units):
                raise Conflict('游標所在稿件已更新，請重新開啟預覽')
            return _render(store,book,chapter,units,blocks,scope,request,profile,stage)
        finally:
            store.db.execute('ROLLBACK TO context_preview')
            store.db.execute('RELEASE context_preview')
