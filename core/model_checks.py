"""Explicit synthetic tests only. No book path, free-form prompt or remote model accepted."""
import json
import secrets
import threading
import time

import local_services
import model_routes
import model_reports
import probe_stream
from providers import ProviderError, api_call, translate_api

_lock = threading.Lock()
_checks = {}
_SCHEMA = {'type':'object','properties':{'value':{'type':'integer'}},
           'required':['value'],'additionalProperties':False}


def _json_probe(config, thinking, cancel):
    if cancel.is_set():
        raise ProviderError('已取消測試。')
    payload = {'model':config['model'],'max_tokens':1024,'temperature':0,'stream':False,
               'messages':[{'role':'user','content':'請計算 17 加 25。以 JSON 回傳整數 value。'}],
               'response_format':{'type':'json_schema','json_schema':{'name':'check','strict':True,'schema':_SCHEMA}}}
    if thinking is not None:
        payload['enable_thinking'] = thinking
    r = api_call(config['base_url'],'chat/completions',payload,config.get('api_key',''),True,timeout=90)
    try:
        c = r['choices'][0]
        if c.get('finish_reason') != 'stop' or json.loads(c['message']['content']) != {'value':42}:
            raise ValueError()
        if r.get('model') not in (None,config['model']):
            raise ValueError()
    except (ValueError,TypeError,IndexError,KeyError):
        raise ProviderError('測試未通過結構化 JSON 或模型身分驗證。') from None
    usage = r.get('usage') or {}
    count = (usage.get('completion_tokens_details') or {}).get('reasoning_tokens')
    return {'sent': ('on' if thinking else 'off') if thinking is not None else None,
            'reported':model_reports.level(r.get('reasoning_effort')),
            'reasoning_tokens': count if type(count) is int and count>=0 else None,
            'reasoning_visible':bool(c['message'].get('reasoning_content') or c['message'].get('reasoning'))}


def run(root, profile, cancel, stats, notify):
    role = profile.get('profile_role','translation')
    model_routes.validate(role,profile)
    if not local_services.target(profile) or role not in ('reference','translation'):
        raise ProviderError('啟動測試僅限本機專用轉接。')
    result = {'efforts':[]}
    with model_reports.observe(profile,stats=stats), probe_stream.enabled():
        with local_services.pool.hold(root,profile,cancel,stats,notify,release=True):
            if role=='translation' and (model_routes.service_kind(profile)=='llama_cpp'
                    or profile.get('output_mode')!='structured'):
                text=translate_api(profile,{'task':'translate','source_language':'ja',
                        'source_text':'今日はいい天気ですね。','terms':[]})
                if not isinstance(text,str) or not text.strip() or '今日' in text and 'ですね' in text:
                    raise ProviderError('測試沒有產生有效的初譯文字。')
                result['message']='選定的初譯格式已回傳一行譯文。'
            elif role == 'reference':
                # Controls are verified independently from the separate draft preset.
                notify('用固定算式測試結構化輸出與思考開關')
                pairs = []
                for value in (False,True):
                    pairs.append(_json_probe(profile,value,cancel))
                result['probes']=pairs
                off,on=pairs
                confirmed = ((off['reported']=='off' and on['reported']=='on') or
                             (off['reasoning_tokens']==0 and (on['reasoning_tokens'] or 0)>0))
                if confirmed:
                    result.update(efforts=['off','on'],message='結構化 JSON 通過。已由兩次服務回報驗證思考開關。')
                else:
                    result['message']='結構化 JSON 通過。沒有足夠回報證實思考開關，提取保留服務預設。'
                stats.update(sent=None,reported=None)
            else:
                _json_probe(profile,False,cancel)
                result['message']='結構化 JSON 通過。初譯已送出關閉思考要求。'
            if cancel.is_set():
                raise ProviderError('測試已取消。')
    return result


def start(root, profile):
    from session_schema import validate
    role = profile.get('profile_role')
    validate('setup',{'profiles':{role:{k:v for k,v in profile.items() if k!='api_key'}}})
    if not local_services.target(profile) or not profile.get('model'):
        raise ValueError('請選擇本機模型。')
    token=secrets.token_hex(16)
    cancel=threading.Event()
    with _lock:
        for k in list(_checks):
            if time.monotonic()-_checks[k]['updated']>900 and _checks[k]['done']:
                del _checks[k]
        if sum(not c['done'] for c in _checks.values())>=8:
            raise ValueError('已有多項測試排隊，請稍後再試。')
        item=_checks[token]={'identity':local_services.target(profile),'cancel':cancel,'done':False,'updated':time.monotonic(),'state':'waiting',
                             'message':'等待本機模型資源'}
    def notify(message):
        with _lock:
            if not cancel.is_set():
                item.update(message=message,state='running')
    def worker():
        stats={}
        try:
            result=run(root,profile,cancel,stats,notify)
            result['state']='passed'
        except Exception as e:
            result=dict(state='failed',message=str(e)[:240] if isinstance(e,ProviderError) else '本機測試失敗，請確認服務和可用資源。')
        with _lock:
            if cancel.is_set():
                result=dict(state='cancelled',message='已取消測試。')
            item.update(result,metrics=stats,updated=time.monotonic(),done=True)
    threading.Thread(target=worker,daemon=True).start()
    return {'id':token}


def status(token,cancel=False):
    with _lock:
        if token not in _checks:
            raise ValueError('找不到這次測試，請重新測試。')
        item=_checks[token]
        if cancel and not item['done']:
            item['cancel'].set()
            item.update(state='cancelling',message='已要求取消，等待目前的本機請求結束。')
        return {k:v for k,v in item.items() if k not in ('cancel','updated','identity')}


def verified_reference(profile,effort):
    with _lock:
        return any(c.get('identity')==local_services.target(profile) and c.get('state')=='passed'
                   and effort in c.get('efforts',()) and time.monotonic()-c['updated']<900
                   for c in _checks.values())
