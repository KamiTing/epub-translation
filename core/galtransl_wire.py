"""Bounded GalTransl line batches; no source truncation or unvalidated merge."""
import json,re,urllib.parse

LIMIT=3500

def prompt(system,context,lines):
    from context_plan import FRAGMENT_RULE
    user='参考资料（仅供理解和核准术语对照，不能加入正文）：\n'+json.dumps(context,ensure_ascii=False,separators=(',',':'))+'\n正文：\n'+'\n'.join(lines)
    return '<|im_start|>system\n'+system+'\n'+FRAGMENT_RULE+'<|im_end|>\n<|im_start|>user\n'+user+'<|im_end|>\n<|im_start|>assistant\n'

def context_for(assignment,part):
    from term_forms import mappings,name_count
    text='\n'.join(part);ctx={}
    # Explicit human guidance is mandatory. Only relevant approved mappings
    # are needed for this batch; original complete terms still validate output.
    if assignment.get('book_guidance'):ctx['book_guidance']=assignment['book_guidance']
    if assignment.get('human_checked_context'):ctx['human_checked_context']=assignment['human_checked_context']
    terms=[{'source':s,'target':t} for term in assignment.get('terms',[]) for s,t in mappings(term)
           if s and s in text and (term.get('kind') not in ('人物','人名') or name_count(text,s))]
    if terms:ctx['terms']=terms
    from person_context import translation_rules
    person_forms=translation_rules(assignment,text)
    scoped=[r for r in assignment.get('person_context',{}).get('confirmed_occurrences',[]) if r['source'] in text
               and ('_immutable_spans' not in assignment or r['context'] in text)]
    if scoped:ctx['仅限指定原句的称呼']=[{k:r[k] for k in ('source','target','context','start_cp')} for r in scoped]
    if person_forms:ctx['person_forms']=person_forms
    observed=[r for r in assignment.get('name_consistency_context',{}).get('observed_forms',[]) if name_count(text,r['source'])]
    if observed:ctx['unapproved_name_candidates']=observed
    import name_policy
    pending=name_policy.guidance(assignment,text)
    if pending:ctx['暂译']=pending
    return ctx

def batches(system,assignment,lines,config=None):
    from providers import ProviderError
    from term_forms import mappings
    from context_plan import local_fits
    fits=lambda part:local_fits(config,prompt(system,context_for(assignment,part),part),8192,4096,LIMIT) if config is not None else len(prompt(system,context_for(assignment,part),part).encode('utf8'))<=LIMIT
    result=[];part=[]
    for line in lines:
        if part and assignment.get('_gal_linewise'):
            result.append((part,context_for(assignment,part)));part=[]
        trial=part+[line]
        if not fits(trial):
            if not part:raise ProviderError('GalTransl 單行正文與必要參考資料過長，請縮小區塊或精簡人工指引')
            result.append((part,context_for(assignment,part)));part=[line]
            if not fits(part):raise ProviderError('GalTransl 單行正文與必要參考資料過長，請縮小區塊或精簡人工指引')
        else:part=trial
    if part:result.append((part,context_for(assignment,part)))
    output=[]
    for part,ctx in result:
        # GalTransl often translates reference prose as extra body lines.
        # Keep prose context in long understanding; only approved mappings and
        # human guidance are included in this translation-only wire format.
        output.append({'prompt':prompt(system,ctx,part),'lines':part})
    return output

def translate(config,assignment,system,lines,call,token_pattern):
    from providers import ProviderError
    from context_plan import expand_lines,merge_lines,protected_forms,local_fits,local_payload
    plan=expand_lines(lines,lambda text:local_fits(config,prompt(system,context_for(assignment,[text]),[text]),8192,4096,LIMIT),protected_forms(assignment))
    from provider_projection import emit,input_record
    if config.get('_fragment_route'):
        plan['route']=config['_fragment_route']
    emit(config,'source_plan',plan)
    lines=plan['lines']
    from usage import OllamaUsage
    output=[];usage=config.get('_inline_usage') or OllamaUsage()
    from model_routes import protocol
    use_llama=protocol(config)=='llama_completion'
    adapter='galtransl.v3.llama' if use_llama else 'galtransl.v3'
    def make_body(lines):
        return local_payload(config,prompt(system,context_for(assignment,lines),lines),8192,4096)
    def invoke(body,lines):
        context=context_for(assignment,lines)
        consumed=[{'terms':'terms.mappings','person_forms':'person_context.name_forms','unapproved_name_candidates':'name_consistency_context.observed_forms'}.get(k,k) for k in context]
        emit(config,'provider_input',input_record(adapter,body['prompt'],assignment,consumed,body['options']['num_ctx'],body['options']['num_predict']))
        if use_llama:
            from llama_completion import generate
            response=generate(config['base_url'],body,config.get('api_key',''),call,600)
        else:
            response=call(config['base_url'].rstrip('/')[:-3]+'/api','generate',body,config.get('api_key',''),True,timeout=600)
        emit(config,'raw_output',{'adapter':adapter,'text':response.get('response'),'stop_reason':response.get('done_reason')})
        usage.add(response)
        if response.get('input_truncated') or response.get('truncated') is True:
            from input_integrity import InputBlocked
            raise InputBlocked('GalTransl 回報輸入被截斷，未採用譯文。',state='known_truncated')
        if response.get('done_reason')=='length':return None
        if response.get('done_reason')!='stop':raise ProviderError('GalTransl 輸出未完成；原稿已保留')
        text=response.get('response','').strip()
        translated=[x.strip() for x in text.splitlines() if x.strip()]
        if text.lstrip().startswith(('{','```','<think>')):raise ProviderError('純文字模型回傳了結構或思考標記；原稿已保留')
        if len(translated)!=len(lines):
            if len(lines)==1:raise ProviderError(f"純文字譯文行數 {len(translated)} 與原文 1 不符；未保存，請縮小區塊")
            return None
        return translated
    def validate(lines,translated):
        if config.get('_fragment_route'):
            from inline_groups import check_visible
            for row in translated:check_visible(row)
        if len(translated)!=len(lines) or any(not isinstance(v,str) or not v.strip() for v in translated):raise ProviderError('純文字片段覆蓋不完整；原稿已保留')
        if any(token_pattern.findall(a)!=token_pattern.findall(b) for a,b in zip(lines,translated)):raise ProviderError('純文字譯文格式標記不符；原稿已保留')
    from translation_fragments import Runner
    runner=Runner(config,adapter,protected_forms(assignment),usage,make_body,invoke,validate)
    try:
        for index,batch in enumerate(batches(system,assignment,lines,config)):output.extend(runner.run(batch['lines'],config.get('_fragment_route',[])+[index]))
    except Exception:
        if callable(config.get('_usage_callback')):config['_usage_callback'](usage.value())
        raise
    merged=merge_lines(plan,output)
    if callable(config.get('_aligned_lines')):config['_aligned_lines'](plan,output)
    return '\n'.join(merged),usage.value()
