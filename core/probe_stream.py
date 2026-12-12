"""Measure first visible output for synthetic local tests only.

Actual translation and recovery keep their original non-streaming, journaled wire
format. This reader does not save a reasoning delta, even for the fixed sum.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import json

import model_reports

_enabled=ContextVar('local_test_stream',default=False)


@contextmanager
def enabled():
    token=_enabled.set(True)
    try:
        yield
    finally:
        _enabled.reset(token)


def active():
    return _enabled.get()


def read(response, prefix, start, path, limit):
    from providers import ProviderError
    chat=path=='chat/completions'
    total=0
    result={}
    output=[]
    reasoning=False
    reason=None
    try:
        while True:
            line=prefix+response.readline(limit+1-total-len(prefix))
            prefix=b''
            if not line:
                break
            total+=len(line)
            if total>limit:
                raise ProviderError('本機測試回覆超過上限。')
            line=line.strip()
            if not line or line.startswith((b':',b'event:',b'id:',b'retry:')):
                continue
            if not line.startswith(b'data:'):
                raise ValueError()
            data=line[5:].strip()
            if data==b'[DONE]':
                break
            packet=json.loads(data)
            if not isinstance(packet,dict) or packet.get('error'):
                raise ValueError()
            if chat:
                for field in ('model','usage','reasoning_effort'):
                    if packet.get(field) is not None:
                        if field=='model' and result.get(field,packet[field])!=packet[field]:
                            raise ValueError()
                        result[field]=packet[field]
                choices=packet.get('choices')
                if not choices:
                    continue
                if len(choices)!=1 or choices[0].get('index',0)!=0:
                    raise ValueError()
                delta=choices[0].get('delta') or {}
                reasoning |= bool(delta.get('reasoning') or delta.get('reasoning_content'))
                text=delta.get('content')
                reason=choices[0].get('finish_reason') or reason
            else:
                text=packet.get('content')
                if packet.get('stop'):
                    result=packet
            if text:
                if not isinstance(text,str):
                    raise ValueError()
                if text.strip():
                    model_reports.first_output(start)
                output.append(text)
    except (ValueError,TypeError,KeyError,IndexError,AttributeError,RecursionError):
        raise ProviderError('本機測試串流格式無效，未確認模型能力。') from None
    if chat:
        result['choices']=[dict(finish_reason=reason,message=dict(content=''.join(output),reasoning=reasoning))]
        model_reports.reported(result.get('reasoning_effort'))
    else:
        result['content']=''.join(output)
    if not (reason if chat else result.get('stop')):
        raise ProviderError('本機測試串流中斷，未確認模型能力。')
    return result
