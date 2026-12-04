"""Preserve reported totals and optional cache/reasoning subsets; never estimate."""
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
    return {'known':known,'input_tokens':i if known else None,'output_tokens':o if known else None,'cached_input_tokens':cached,'reasoning_output_tokens':reasoning}
