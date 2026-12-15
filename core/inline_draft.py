"""Bind a local draft to its immutable source. Host-only data never enter a prompt."""
import json
import re
from context_positions import cluster_edges
import epub
import inline_groups
from input_integrity import InputBlocked
from provider_projection import emit
from review_alignment import adapter_manifest
from segmentation import MARKER
from usage import OllamaUsage


def bind(store,unit,config):
    """Do not serialize the source tree, markup or evidence into the assignment."""
    mode=config.get('output_mode','legacy')
    if (config.get('task','translate')!='translate' or config.get('backend') not in ('chat','responses')
            or mode not in ('galtransl','sakura','structured','plain','legacy')):
        return config
    import name_rules
    import finalization
    with store.lock:
        now=store.unit(unit['id'])
        if now['version']!=unit['version'] or now['source_text']!=unit['source_text']:
            raise InputBlocked('來源或已選稿已改變，請重新檢查這一段。',state='version_conflict')
        finalization.guard_model_edit(store,now)
        import draft_context
        others=draft_context.adjacent(store,now) if mode in ('structured','legacy') and not config.get('_selected_only') else []
        rules=[]
        if store.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='machine_name_rules'").fetchone():
            rules=name_rules.effective(store,now['book'],[dict(u,unit_id=u['id']) for u in [now,*others]])
        near=draft_context.neighbours(now,others,rules) if mode in ('structured','legacy') else {}
    return dict(config,output_mode=mode,_format_unit=now,_format_rules=rules,_format_near=near)


def _repair(lines,run):
    """One bounded local retry of the unresolved rows, never the whole window.

    Each source slot receives its own output. Preserve layout-only / punctuation
    slots and whitespace locally. Results from the previous draft are not mixed in.
    """
    values=[]
    requests=[]
    ids=[]
    for i,line in enumerate(lines):
        pieces=list(line.pieces())
        edges=set(cluster_edges(line.text))
        if any(p not in edges for p,_ in line.slots):
            raise InputBlocked('第 %d 段的行內標記位於組合字中間，請手動核對。'%line.paragraph)
        values.append(pieces)
        for j,part in enumerate(pieces):
            if re.search(r'[\w]',part):
                ids.append((i,j))
                requests.append(part.strip())
    if requests:
        replies=run(requests)
        for (i,j),reply in zip(ids,replies,strict=True):
            original=values[i][j]
            values[i][j]=original[:len(original)-len(original.lstrip())]+reply+original[len(original.rstrip()):]
    return [line.interleave(pieces) for line,pieces in zip(lines,values,strict=True)]


def _wire_view(assignment,lines,visible):
    """Keep occurrence-specific rules local to the supplied full sentence."""
    source='\n'.join(lines)
    view={k:assignment[k] for k in ('terms','book_guidance','human_checked_context','person_context','prior_examples') if assignment.get(k)}
    people=view.get('person_context')
    if people and people.get('confirmed_occurrences'):
        allowed=[item for item in people['confirmed_occurrences'] if item.get('context') and
                 item['context'] in source and visible.count(item['context'])==1]
        view['person_context']=dict(people,confirmed_occurrences=allowed)
    return dict(view,source_text=source)


def translate(config,assignment,system,wire,call,convert):
    unit=config['_format_unit']
    if (unit['id']!=assignment['unit_id'] or unit['source_text']!=assignment['source_text'] or
            unit['source_sha256']!=assignment['source_sha256'] or
            unit.get('book')!=assignment.get('source_revision') or
            unit.get('boundaries',[])!=assignment.get('segmentation',{}).get('boundary_tokens',[])):
        raise InputBlocked('初譯目標已更動，已停止回寫。',state='version_conflict')
    terms=assignment.get('terms',[])
    plan=inline_groups.plan(unit,terms,config.get('_format_rules',()),limit=wire.LIMIT)
    approved=inline_groups.approved_targets(terms)
    visible='\n'.join(line.text for line in plan.lines)
    # Different mappings for a single surface are deliberately not guessed.
    verified=[]
    adapted=[]
    retries=[]
    source_only=set()
    usage=OllamaUsage()
    recorded_groups=[]
    signals=[]
    def send(lines,index,phase,bases):
        view=_wire_view(assignment,lines,visible)
        if config.get('output_mode')=='sakura' and phase=='read':
            # Coordinates, not a substring search, distinguish repeated sentences.
            rows=assignment.get('person_context',{}).get('confirmed_occurrences',[])
            if rows and all('end_cp' in row and 'start_cp' in row for row in rows):
                from understanding import plain
                resolved=[]
                for line in plan.groups[index]:
                    start=len(plain(dict(unit,source_text=unit['source_text'][:line.start])))
                    for row in rows:
                        a,b=row['start_cp']-start,row['end_cp']-start
                        if not 0<=a<b<=len(line.text):
                            continue
                        if line.text[a:b]!=row['source']:
                            raise InputBlocked('逐處指定與這一行原文位置不符，未送出。')
                        context=line.text[max(0,a-18):b+18]
                        if '\n'.join(lines).count(context)!=1:
                            raise InputBlocked('同句有多處相同稱呼，無法安全套用逐處指定。')
                        resolved.append(dict(row,context=context))
                view['person_context']=dict(view['person_context'],confirmed_occurrences=resolved)
        view['_immutable_spans']=bases
        if phase=='read' and config.get('_format_near'):
            from draft_context import for_group
            view['_readonly']=for_group(config['_format_near'],plan.groups[index])
        view['source_language']=assignment['source_language']
        view['draft_signals_requested']=phase=='read' and bool(assignment.get('draft_signals_requested'))
        options=dict(config,_inline_usage=usage,_inline_signals=signals,_fragment_route=['inline.v2',index,phase])
        options.pop('_usage_callback',None)
        options.pop('_aligned_lines',None)
        raw,_=wire.translate(options,view,system,lines,call,MARKER)
        rows=raw.split('\n')
        if len(rows)!=len(lines):
            raise InputBlocked('初譯行數不符，未保存候選。')
        for row in rows:
            inline_groups.check_visible(row)
        adapted.append(raw)
        return [convert(row) for row in rows]

    try:
        for i,group in enumerate(plan.groups):
            bases=inline_groups.atomic_forms(group,approved)
            replies=send([line.text for line in group],i,'read',bases)
            bound=[line.restore(reply,approved) for line,reply in zip(group,replies,strict=True)]
            for j,line in enumerate(group):
                if (bound[j] is None and assignment.get('source_language')=='ja' and
                        inline_groups.phonetic_only(line,unit,plan.annotations)):
                    bound[j]=replies[j]+''.join(tags for _,tags in line.slots)
                    source_only.update((line.block,line.cp+a,line.cp+b) for a,b,_ in line.spans)
            missing=[j for j,v in enumerate(bound) if v is None]
            if missing:
                unresolved=[group[j] for j in missing]
                retries.extend(r.record() for r in unresolved)
                try:
                    repaired=_repair(unresolved,lambda texts:send(texts,i,'slots',bases))
                except InputBlocked as error:
                    numbers='、'.join(str(n) for n in sorted({row.paragraph for row in unresolved}))
                    raise InputBlocked('此區塊第 '+numbers+' 段補譯未完成。'+str(error),
                                       state=error.input_state,code=error.code) from error
                for j,result in zip(missing,repaired,strict=True):
                    bound[j]=result
            verified.extend(bound)
            recorded_groups.append([r.record() for r in group])
    finally:
        if callable(config.get('_usage_callback')):
            config['_usage_callback'](usage.value())
    original,translated=plan.compose(verified)
    result=''.join(translated)
    epub.validate_text(unit,result)
    manifest=adapter_manifest(unit['id'],original,translated,{})
    notes=inline_groups.annotated_draft(unit,result,plan.annotations,source_only)
    manifest['inline']={'version':1,'groups':recorded_groups,'annotations':notes,'local_retries':retries}
    if signals:
        missing=sum(row is None for row in signals)
        manifest['inline']['signal_coverage']=dict(fragments=len(signals),unreported=missing)
        if missing and callable(config.get('_signals_incomplete')):
            config['_signals_incomplete']()
    emit(config,'aligned_output',manifest)
    emit(config,'adapted_output',dict(text='\n'.join(adapted),adapter=config['output_mode'],stage='continuous_and_local_retries'))
    conversion='opencc_s2tw_preserve_approved_terms' if config['output_mode'] in ('sakura','galtransl') else 'none'
    if not config.get('_tw_pending'):emit(config,'converted_output',dict(text=result,adapter=config['output_mode'],conversion=conversion))
    if not assignment.get('draft_signals_requested'):
        return result
    reply={'text':result}
    if signals:
        from draft_wire import collect_signals
        reply.update(collect_signals(signals,unit,result))
    return json.dumps(reply,ensure_ascii=False)
