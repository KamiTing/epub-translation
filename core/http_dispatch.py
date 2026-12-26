"""Bounded replay of the provider envelope, before domain-specific parsing.

Only the response fields the adapters consume are kept. The wire identity
binds each reply to the body, endpoint, contract, fragment and call order.
Offline execution has no transport fallback.
"""
from contextvars import ContextVar
import json
import re
import time
import zlib

import dispatch_state as state
import usage
from review_context import digest
from store import Conflict, dumps

fragment = ContextVar('translation_fragment',default='')
LIMIT = 2*1024*1024
PER_REQUEST = 16*1024*1024
SECRET = re.compile(r'(?i)(?:\bBearer\s+[\w./+~-]{6,}|\bsk-[A-Za-z0-9_-]{12,}|(?:api[_-]?key|authorization|access_token|refresh_token)["\x27 ]*[:=])')


class NeedMore(Exception):
    """All available responses were consumed. No new call was made."""

    def __init__(self,wire):
        self.wire=wire
        super().__init__('尚有未派送內容')


def _count(v):
    return v if type(v) is int and 0<=v<=2**53 else None


def _content(value):
    if value is None:
        return None
    if not isinstance(value,str) or SECRET.search(value):
        raise ValueError('unsafe content')
    return value


def _enum(value):
    return value if value in ('stop','length','content_filter','word','eos','limit','max_tokens',
         'incomplete','completed','failed','max_output_tokens','cancelled') else None if value is None else 'other'


def _measure(value):
    data=usage.normalize(value)
    return dict(input_tokens=_count(data['input_tokens']),output_tokens=_count(data['output_tokens']),
                input_tokens_details=dict(cached_tokens=_count(data['cached_input_tokens'])),
                output_tokens_details=dict(reasoning_tokens=_count(data['reasoning_output_tokens'])))


def project(route,reply,key):
    """Exclude headers, URL, reflections, tool data, logprobs and hidden thinking."""
    if not isinstance(reply,dict) or reply.get('error'):
        raise ValueError('invalid envelope')
    result={k:reply[k] is True for k in ('input_truncated','truncated') if k in reply}
    if route=='chat/completions':
        choices=reply.get('choices')
        if not isinstance(choices,list) or len(choices)!=1 or not isinstance(choices[0],dict):
            raise ValueError('invalid choice')
        choice=choices[0]
        message=choice.get('message')
        if not isinstance(message,dict):
            raise ValueError('invalid message')
        result.update(choices=[dict(finish_reason=_enum(choice.get('finish_reason')),
                     message=dict(content=_content(message.get('content')),refusal=bool(message.get('refusal'))))],
                     usage=_measure(reply.get('usage')))
    elif route=='responses':
        from output_adapter import response_content
        content=[]
        for item in response_content(reply['output']):
            if item.get('type')=='output_text':
                content.append(dict(type='output_text',text=_content(item['text'])))
            elif item.get('type')=='refusal':
                content.append(dict(type='refusal'))
        reason=(reply.get('incomplete_details') or {}).get('reason')
        result.update(output=[dict(content=content)],status=_enum(reply.get('status')),
                      incomplete_details=dict(reason=_enum(reason)),usage=_measure(reply.get('usage')))
    elif route in ('generate','chat'):
        result.update(done=reply.get('done') is True,done_reason=_enum(reply.get('done_reason')),
                      prompt_eval_count=_count(reply.get('prompt_eval_count')),eval_count=_count(reply.get('eval_count')))
        if route=='generate':
            result['response']=_content(reply['response'])
        else:
            result['message']=dict(content=_content(reply['message'].get('content')))
    elif route=='completion':
        timings=reply.get('timings') or {}
        result.update(content=_content(reply['content']),stop_type=_enum(reply.get('stop_type')),
                 tokens_evaluated=_count(reply.get('tokens_evaluated',timings.get('prompt_n'))),
                 tokens_predicted=_count(reply.get('tokens_predicted',timings.get('predicted_n'))))
        for k in ('stop','stopped_eos','stopped_limit','stopped_word'):
            result[k]=reply.get(k) is True
    else:
        raise ValueError('unsupported reply route')
    body=json.dumps(result,ensure_ascii=False,separators=(',',':')).encode('utf8')
    if key and len(key)>=6 and json.dumps(key,ensure_ascii=False)[1:-1].encode() in body:
        raise ValueError('reflected credentials')
    if len(body)>LIMIT:
        raise ValueError('response too large')
    return result,zlib.compress(body,3)


def metering(route,reply):
    if route in ('chat','generate'):
        data=usage.normalize(usage.ollama(reply))
    elif route=='completion':
        data=usage.normalize(dict(input_tokens=reply.get('tokens_evaluated'),
                                  output_tokens=reply.get('tokens_predicted')))
    else:
        data=usage.normalize(reply.get('usage'))
    return dict(data,calls=1)


def outcome(reply):
    if reply.get('input_truncated') or reply.get('truncated'):
        return 'input_truncated'
    reason=(reply.get('choices') or [{}])[0].get('finish_reason') or reply.get('status') or reply.get('stop_type') or reply.get('done_reason')
    if reply.get('stopped_limit') or reason in ('length','limit','incomplete','max_tokens'):
        return 'output_truncated'
    return 'received'


def require_complete_input(response):
    # Use this after recording the reply, on both live and offline paths,
    # even for tasks that do not use one of the inline draft adapters.
    if response.get('truncated') is True or response.get('input_truncated') is True:
        from input_integrity import InputBlocked
        raise InputBlocked('服務回報輸入遭截斷，未採用結果。請縮小處理範圍。',state='known_truncated')
    return response


def _decode(record):
    if not record:
        raise Conflict('本機回覆已過期或遺失，未重新派送')
    stream=zlib.decompressobj()
    data=stream.decompress(record,LIMIT+1)
    if not stream.eof or stream.unused_data or len(data)>LIMIT:
        raise Conflict('本機回覆無法安全讀回')
    return json.loads(data)


class Journal:
    def __init__(self,store,rid,task,*,mode='live'):
        self.store=store
        self.rid=rid
        self.task=task
        self.mode=mode
        self.next_op=0
        self.http_count=0
        self.cache=[]
        self.used=0
        self.resumed=False
        if mode not in ('live','offline','continue'):
            raise ValueError('未知復原模式')
        if mode!='live':
            with store.lock:
                self.cache=store.rows("""SELECT a.attempt,a.wire,a.expires,a.answer FROM dispatch_answers a
                    JOIN request_dispatches d ON d.id=a.attempt WHERE a.request=? AND d.state IN ('stored','partial')
                    ORDER BY a.number""",(rid,))
                self.http_count=store.db.execute('SELECT count(*) FROM dispatch_answers WHERE request=?',(rid,)).fetchone()[0]

    def bind_inputs(self,scope,options):
        # The neighbours and the applicable name rules are read at execution
        # time and do not occur in the request snapshot. Pin that input too.
        near=options.get('_format_near',{})
        key=digest([options.get('_format_rules',[]),sorted(near.items())])
        db=self.store.db
        with self.store.atomic_write():
            state.live(self.store,self.rid)
            if self.mode=='live':
                db.execute('UPDATE dispatch_context SET local_inputs=? WHERE request=?',(key,self.rid))
                return
            row=db.execute('SELECT local_inputs FROM dispatch_context WHERE request=?',(self.rid,)).fetchone()
            if not row or row[0]!=key:
                raise Conflict('前後文或人物規則已更新，不能沿用先前的回覆')
            completed=db.execute("""SELECT a.fragment FROM dispatch_answers a
                    JOIN request_dispatches d ON d.id=a.attempt
                    WHERE a.request=? AND d.state='checkpoint'""",(self.rid,)).fetchall()
            if completed:
                if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='translation_fragments'").fetchone():
                    raise Conflict('找不到已保存的翻譯片段，未重新派送')
                if any(not db.execute('SELECT 1 FROM translation_fragments WHERE scope=? AND key=?',
                                  (scope,row[0])).fetchone() for row in completed):
                    raise Conflict('已保存的片段不完整，未重新派送')

    def _size(self):
        return self.store.db.execute("""SELECT
            (SELECT coalesce(sum(length(answer)),0) FROM dispatch_answers WHERE request=?) +
            (SELECT coalesce(sum(length(result)),0) FROM dispatch_access WHERE request=?)""",
            (self.rid,self.rid)).fetchone()[0]

    def __call__(self,phase,attempt=None):
        # Compatibility with existing transports that only report send events.
        with self.store.atomic_write():
            if phase=='started':
                state.live(self.store,self.rid)
            elif phase=='returned':
                # An unjournaled adapter cannot attest to a durable answer.
                return
            return state.event(self.store,self.rid,phase,attempt)

    def begin_http(self,base,route,payload,body_bytes=None):
        mark=fragment.get()
        wire=digest([state.CONTRACT,base.rstrip('/'),route,payload,mark])
        with self.store.atomic_write():
            job=state.live(self.store,self.rid)
            if self.used<len(self.cache):
                entry=self.cache[self.used]
                if entry['wire']!=wire or entry['expires']<time.time():
                    raise Conflict('原派送參數、片段或有效期限不同，未重新派送')
                self.used+=1
                return None,_decode(entry['answer'])
            if self.mode=='offline':
                raise NeedMore(wire)
            if self.mode=='continue' and not self.resumed:
                if not self.store.db.execute("""SELECT 1 FROM dispatch_context
                                    WHERE request=? AND remaining_wire=?""",(self.rid,wire)).fetchone():
                    raise Conflict('接續內容與剛才的本機驗證結果不同，未重新派送')
                self.resumed=True
            now=time.time()
            # Serial RPCs per request. An uncertain predecessor always wins.
            if self.store.db.execute("SELECT 1 FROM request_dispatches WHERE request=? AND state='started'",(self.rid,)).fetchone():
                raise state.DeliveryUnknown('尚有派送未確認，不可再送出請求')
            attempt=state.event(self.store,self.rid,'started')
            self.http_count+=1
            self.store.db.execute('INSERT INTO dispatch_answers VALUES(?,?,?,?,?,?,NULL,NULL,?)',
                (attempt,self.rid,self.http_count,wire,mark,route,now+state.RETENTION))
            # A replay returns before this point. Count storable replies apart
            # from rejected and unknown attempts, without storing extra text.
            size=len(json.dumps(payload).encode()) if body_bytes is None else body_bytes
            delivery=dict(round=self.http_count,body_bytes=size,state='unknown')
            self.store.db.execute('INSERT INTO model_usage VALUES(?,?,?,?,?,?)',
                (attempt,job,self.rid,self.task,dumps(dict(usage.normalize(None),calls=1,http_input=delivery)),now))
            return attempt,None

    def failed_http(self,attempt,reason):
        with self.store.atomic_write():
            db=self.store.db
            changed=db.execute("""UPDATE request_dispatches SET state='rejected',updated=?
                WHERE id=? AND request=? AND state='started'""",(time.time(),attempt,self.rid)).rowcount
            if changed:
                db.execute('UPDATE dispatch_answers SET outcome=? WHERE attempt=?',(reason,attempt))
                db.execute("UPDATE model_usage SET data=json_set(data,'$.http_input.state','rejected') WHERE id=?",
                           (attempt,))

    def receive(self,attempt,route,reply,key):
        from providers import ProviderError
        try:
            projected,compressed=project(route,reply,key)
        except (TypeError,KeyError,AttributeError,ValueError,OverflowError):
            self.failed_http(attempt,'invalid_envelope')
            raise ProviderError('模型回覆格式無效或含敏感欄位，已拒絕保存') from None
        db=self.store.db
        with self.store.atomic_write():
            changed=db.execute("""UPDATE request_dispatches SET state='stored',updated=?
                WHERE id=? AND request=? AND state='started'""",(time.time(),attempt,self.rid)).rowcount
            if not changed:
                raise Conflict('派送已失效，未採用晚到回覆')
            if self._size()+len(compressed)>PER_REQUEST:
                raise Conflict('本機回覆暫存已達上限，保留未解派送')
            db.execute('UPDATE dispatch_answers SET outcome=?,answer=? WHERE attempt=?',
                       (outcome(projected),compressed,attempt))
            totals=dict(metering(route,projected),round=self.http_count)
            prior=db.execute('SELECT data FROM model_usage WHERE id=?',(attempt,)).fetchone()
            if prior and (delivery:=json.loads(prior[0]).get('http_input')):
                totals['http_input']=dict(delivery,state='reply')
            db.execute('UPDATE model_usage SET data=? WHERE id=?',(dumps(totals),attempt))
        return projected

    def completed_fragment(self,key):
        # In the same transaction as the validated split or translated leaf.
        # Replays now read the durable fragment, never charge this attempt twice.
        db=self.store.db
        db.execute("""UPDATE request_dispatches SET state='checkpoint',updated=? WHERE request=?
                    AND state IN ('stored','partial') AND id IN
                    (SELECT attempt FROM dispatch_answers WHERE request=? AND fragment=?)""",
                   (time.time(),self.rid,self.rid,key))
        db.execute("UPDATE dispatch_answers SET answer=NULL WHERE request=? AND fragment=?",(self.rid,key))

    def operation(self,kind,args,fn):
        """Replay only identical, authorized tool results; never charge lookup twice."""
        step=self.next_op
        self.next_op+=1
        identity=digest([kind,args])
        db=self.store.db
        with self.store.atomic_write():
            state.live(self.store,self.rid)
            prior=db.execute('SELECT operation,result FROM dispatch_access WHERE request=? AND number=?',
                            (self.rid,step)).fetchone()
            if prior:
                if prior[0]!=identity:
                    raise Conflict('原回查順序已變更，未重複執行')
                return _decode(prior[1])
            result=fn()
            data=dumps(result).encode()
            compressed=zlib.compress(data,3)
            if len(data)>LIMIT or self._size()+len(compressed)>PER_REQUEST:
                raise Conflict('回查內容超出可保存上限')
            db.execute('INSERT INTO dispatch_access VALUES(?,?,?,?)',
                       (self.rid,step,identity,compressed))
            return result

    def require_consumed(self):
        if self.used!=len(self.cache):
            raise Conflict('復原順序不符，仍有回覆尚未驗證')
