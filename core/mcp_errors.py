"""Bounded, redacted core validation feedback for scoped model tools."""
import json,re,os,urllib.error
from input_integrity import InputBlocked

def tool_failure(error):
    status=error.code if isinstance(error,urllib.error.HTTPError) else None
    detail='服務暫時無法連線，請稍後重試。'
    input_state=None;error_code=None
    if isinstance(error,InputBlocked):detail=str(error);input_state=error.input_state;error_code=error.code
    if status is not None:
        detail='核心拒絕請求。'
        if status in (400,409,422):
            try:
                raw=error.read(8193)
                value=json.loads(raw) if len(raw)<=8192 else {}
                if isinstance(value,dict) and isinstance(value.get('error'),str):detail=value['error']
                if isinstance(value,dict) and value.get('input_state') in ('incomplete','known_truncated','version_conflict'):
                    input_state=value['input_state'];error_code=value.get('error_code','INPUT_INCOMPLETE')
            except (ValueError,OSError):pass
        elif status in (401,403):detail='工作授權已失效，請停止並重新建立工作。'
        else:detail='核心服務暫時失敗；未確認保存，請查詢工作狀態。'
    for key in ('EPUB_SCOPE_TOKEN','OPENAI_API_KEY','EPUB_CORE_URL'):
        secret=os.environ.get(key)
        if secret:detail=detail.replace(secret,'[已隱藏]')
    detail=re.sub(r'(?i)(Bearer\s+)[^\s,;]+',r'\1[已隱藏]',detail)
    detail=re.sub(r'(?i)((?:api[_-]?key|token|secret|authorization)\s*[=:]\s*)[^\s,;]+',r'\1[已隱藏]',detail)
    detail=re.sub(r'(?:[A-Za-z]:[\\/]|/Users/|/home/)[^\s\n]+','[本機路徑]',detail)
    detail=''.join(c for c in detail if c=='\n' or ord(c)>=32)[:800]
    message={'error':'validation_rejected' if status in (400,409,422) else 'tool_failed','http_status':status,'message':detail,'next_step':'依具體原因修正回覆；保留全部格式標記，不可捏造原文證據。若來源或版本已變更，停止並建立新工作。僅成功保存回執可視為完成。'}
    if input_state:message.update(error='blocked_input',error_code=error_code,input_state=input_state,check_state='blocked_input',next_step='先補齊必要資料或拆分工作；這不是譯文未通過，不得依缺漏原文提交判定。')
    return {'content':[{'type':'text','text':json.dumps(message,ensure_ascii=False)}],'isError':True}
