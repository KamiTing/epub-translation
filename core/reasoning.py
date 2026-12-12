"""Reasoning options come from the selected provider's model catalog."""
def efforts(model):
    result=[]
    for row in model.get('efforts',[]):
        value=row.get('reasoningEffort') if isinstance(row,dict) else row
        if isinstance(value,str) and value and value not in result:result.append(value)
    return result

def choose(models,model_id,requested='auto'):
    model=next((m for m in models if m['id']==model_id),None)
    if not model:
        raise ValueError('無法確認此模型的思考程度，請重新取得模型清單並選擇可用模型')
    supported=efforts(model)
    if requested not in ('auto',None,''):
        if requested not in supported:raise ValueError('所選模型不支援此思考程度，請重新選擇')
        return requested
    default=model.get('default_effort')
    if default in supported:return default
    if 'medium' in supported:return 'medium'
    if supported:return supported[0]
    raise ValueError('模型未提供可用思考程度，無法安全覆蓋本機預設設定；請更新模型清單')
