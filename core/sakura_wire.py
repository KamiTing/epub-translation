"""Sakura v3 user-only translation contract; structural tokens stay in the host."""
from term_forms import mappings

LIMIT=5000

def prompt(assignment,lines):
    from context_plan import FRAGMENT_RULE
    source='\n'.join(lines)
    terms=[f'{s}->{t}' for term in assignment.get('terms',[]) for s,t in mappings(term) if s and s in source]
    user=('根据以下术语表（可以为空）：\n'+'\n'.join(terms)+'\n将下面的日文文本根据对应关系和备注翻译成中文：') if terms else '将下面的日文文本翻译成中文：'
    # Never send unpaired previous translations or unapproved alias mappings.
    guidance=assignment.get('book_guidance')
    if guidance:user='翻译要求：\n'+str(guidance)+'\n'+user
    if assignment.get('human_checked_context'):user='已确认的人工要求：\n'+str(assignment['human_checked_context'])+'\n'+user
    from person_context import translation_rules
    scoped=assignment.get('person_context',{}).get('confirmed_occurrences',[])
    if scoped:
        rules=[f"原句「{r['context']}」中这一处「{r['source']}」译作「{r['target']}」" for r in scoped if r['source'] in source
               and ('_immutable_spans' not in assignment or r['context'] in source)]
        if rules:user='仅在对应原句采用下列称呼：\n'+'\n'.join(rules)+'\n'+user
    if translation_rules(assignment,source):user='人物称呼：保留原文的简称、昵称和敬称，不展开为全名，不猜测假名对应的汉字姓名。\n'+user
    return '<|im_start|>user\n'+FRAGMENT_RULE+user+source+'<|im_end|>\n<|im_start|>assistant\n'

def translate(config,assignment,system,lines,call,token_pattern):
    from providers import ProviderError
    from context_plan import expand_lines,merge_lines,protected_forms,local_fits,local_payload
    fits=lambda part:local_fits(config,prompt(assignment,part),4096,2048,LIMIT)
    plan=expand_lines(lines,lambda text:fits([text]),protected_forms(assignment))
    from provider_projection import emit,input_record
    if config.get('_fragment_route'):
        plan['route']=config['_fragment_route']
    emit(config,'source_plan',plan)
    lines=plan['lines']
    batches=[];part=[]
    for line in lines:
        if part and (assignment.get('_gal_linewise') or not fits(part+[line])):
            batches.append(part);part=[]
        if not fits([line]):raise ProviderError('Sakura 單行正文與核准詞庫超過上下文預算，請縮小區塊')
        part.append(line)
    if part:batches.append(part)
    from usage import OllamaUsage
    usage=config.get('_inline_usage') or OllamaUsage()
    def make_body(lines):
        return local_payload(config,prompt(assignment,lines),4096,2048)
    def invoke(body,lines):
        import urllib.parse
        consumed=['book_guidance','human_checked_context']
        source='\n'.join(lines)
        if any(s and s in source for t in assignment.get('terms',[]) for s,_ in mappings(t)):consumed.append('terms.mappings')
        from person_context import translation_rules
        if translation_rules(assignment,source):consumed.append('person_context.name_forms')
        parsed=urllib.parse.urlparse(config.get('base_url',''))
        from model_routes import protocol
        llama_server=protocol(config)=='llama_completion'
        adapter_name='sakura.v3.llama' if llama_server else 'sakura.v3'
        emit(config,'provider_input',input_record(adapter_name,body['prompt'],assignment,consumed,body['options']['num_ctx'],body['options']['num_predict']))
        root_url=config['base_url'].rstrip('/')[:-3]
        if llama_server:
            llama_body={'prompt':body['prompt'],'n_predict':body['options']['num_predict'],'temperature':body['options']['temperature'],'stop':['<|im_end|>','<|im_start|>'],'cache_prompt':False}
            r=call(root_url,'completion',llama_body,config.get('api_key',''),True,timeout=900)
            timings=r.get('timings') if isinstance(r.get('timings'),dict) else {}
            usage.add({'prompt_eval_count':r.get('tokens_evaluated',timings.get('prompt_n')),'eval_count':r.get('tokens_predicted',timings.get('predicted_n'))})
            truncated=bool(r.get('stopped_limit') or r.get('stop_type') in ('limit','length'))
            finished=bool(r.get('stop_type') in ('eos','word') or (r.get('stop_type') is None and (r.get('stop') or r.get('stopped_eos') or r.get('stopped_word'))))
            raw_text=r.get('content','')
            emit(config,'raw_output',{'adapter':adapter_name,'text':raw_text,'stop_reason':'length' if truncated else r.get('stop_type','stop'),'done':finished})
            if r.get('truncated') is True:
                from input_integrity import InputBlocked
                raise InputBlocked('Sakura 回報輸入被截斷，未採用譯文。',state='known_truncated')
            if truncated:return None
            if not finished:raise ProviderError('Sakura 輸出未完成；原稿已保留')
            text=raw_text.strip()
        else:
            r=call(root_url+'/api','generate',body,config.get('api_key',''),True,timeout=900)
            emit(config,'raw_output',{'adapter':adapter_name,'text':r.get('response'),'stop_reason':r.get('done_reason'),'done':r.get('done')})
            usage.add(r)
            if r.get('done') and r.get('done_reason')=='length':return None
            if not r.get('done') or r.get('done_reason')!='stop':raise ProviderError('Sakura 輸出未完成；原稿已保留')
            text=r.get('response','').strip()
        if not text or text.startswith(('{','```','<think>')):raise ProviderError('Sakura 未回傳純文字譯文；原稿已保留')
        translated=[x.strip() for x in text.splitlines() if x.strip()]
        if len(translated)!=len(lines):
            if len(lines)==1:raise ProviderError('Sakura 譯文行數不符；原稿已保留')
            return None
        return translated
    def validate(lines,translated):
        if config.get('_fragment_route'):
            from inline_groups import check_visible
            for row in translated:check_visible(row)
        if len(translated)!=len(lines) or any(not isinstance(v,str) or not v.strip() for v in translated):raise ProviderError('Sakura 片段覆蓋不完整；原稿已保留')
        if any(token_pattern.findall(v) for v in translated):raise ProviderError('Sakura 產生非預期格式標記；原稿已保留')
    from translation_fragments import Runner
    runner=Runner(config,'sakura.v3',protected_forms(assignment),usage,make_body,invoke,validate)
    result=[]
    try:
        for index,batch in enumerate(batches):result.extend(runner.run(batch,config.get('_fragment_route',[])+[index]))
    except Exception:
        if callable(config.get('_usage_callback')):config['_usage_callback'](usage.value())
        raise
    merged=merge_lines(plan,result)
    if callable(config.get('_aligned_lines')):config['_aligned_lines'](plan,result)
    return '\n'.join(merged),usage.value()
