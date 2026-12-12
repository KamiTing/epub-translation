"""Preserve reported totals and optional cache/reasoning subsets; never estimate."""

class OllamaUsage:
    """Count every attempt; missing counters are unknown, not free tokens."""
    def __init__(self):
        self.details={'cached_tokens':0,'reasoning_tokens':0}
        self.calls=0;self.reused_fragments=0;self.sums={'prompt_tokens':0,'completion_tokens':0};self.missing={k:0 for k in self.sums}
    def reuse(self,count):self.reused_fragments+=count
    def add(self,response):
        self.calls+=1
        for target,source in (('prompt_tokens','prompt_eval_count'),('completion_tokens','eval_count')):
            value=response.get(source)
            if type(value) is int and value>=0:self.sums[target]+=value
            else:self.missing[target]+=1
        return self.value()
    def add_api(self,raw):
        self.api_usage=True
        info=normalize(raw)
        for key,field in (('cached_tokens','cached_input_tokens'),('reasoning_tokens','reasoning_output_tokens')):
            self.details[key]=None if self.details[key] is None or info[field] is None else self.details[key]+info[field]
        return self.add(dict(prompt_eval_count=info['input_tokens'],eval_count=info['output_tokens']))
    def value(self):
        result={k:None if self.missing[k] or (not self.calls and not self.reused_fragments) else v for k,v in self.sums.items()}
        result['total_tokens']=sum(result.values()) if all(v is not None for v in result.values()) else None
        result.update(calls=self.calls,reported_subtotals=dict(self.sums),unreported_calls=dict(self.missing))
        result['reused_fragments']=self.reused_fragments
        if getattr(self,'api_usage',False):
            result['prompt_tokens_details']={'cached_tokens':self.details['cached_tokens']}
            result['completion_tokens_details']={'reasoning_tokens':self.details['reasoning_tokens']}
        return result

def ollama(value):return OllamaUsage().add(value)
def normalize(value):
    if not isinstance(value,dict):value={}
    value=value.get('total',value)
    if not isinstance(value,dict):value={}
    def count(v):return v if type(v) is int and v>=0 else None
    i=count(value.get('input_tokens',value.get('prompt_tokens',value.get('inputTokens'))))
    o=count(value.get('output_tokens',value.get('completion_tokens',value.get('outputTokens'))))
    ins=value.get('input_tokens_details',value.get('prompt_tokens_details',{}));outs=value.get('output_tokens_details',value.get('completion_tokens_details',{}))
    cached=count(value.get('cachedInputTokens',(ins if isinstance(ins,dict) else {}).get('cached_tokens')))
    reasoning=count(value.get('reasoningOutputTokens',(outs if isinstance(outs,dict) else {}).get('reasoning_tokens')))
    if i is not None and cached is not None and cached>i:cached=None
    if o is not None and reasoning is not None and reasoning>o:reasoning=None
    known=i is not None and o is not None
    result={'known':known,'input_tokens':i if known else None,'output_tokens':o if known else None,'cached_input_tokens':cached,'reasoning_output_tokens':reasoning}
    if type(value.get('calls')) is int and value['calls']>=0:
        result['calls']=value['calls']
        if count(value.get('reused_fragments')) is not None:result['reused_fragments']=value['reused_fragments']
        for field in ('reported_subtotals','unreported_calls'):
            raw=value.get(field)
            if isinstance(raw,dict):result[field]={k:count(raw.get(k)) for k in ('prompt_tokens','completion_tokens')}
    return result
