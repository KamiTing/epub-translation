"""Durable local translation subtrees. Only complete validated leaves are reused."""
import copy,json,time
from dataclasses import dataclass
from review_context import digest
from input_integrity import InputBlocked
from context_plan import sentence_windows

def access(store,scope,request,key,value=None):
    store.db.execute('CREATE TABLE IF NOT EXISTS translation_fragments(scope TEXT,key TEXT,request TEXT,data TEXT,created REAL,PRIMARY KEY(scope,key))')
    row=store.db.execute('SELECT data FROM translation_fragments WHERE scope=? AND key=?',(scope,key)).fetchone()
    if value is None:return json.loads(row[0]) if row else None
    if row and json.loads(row[0]).get('state')=='complete':
        if json.loads(row[0])!=value:raise InputBlocked('已完成的初譯片段不可被不同結果覆寫')
        return
    store.db.execute('INSERT OR REPLACE INTO translation_fragments VALUES(?,?,?,?,?)',(scope,key,request,json.dumps(value,ensure_ascii=False),time.time()))

@dataclass(frozen=True)
class Prefix:
    """Only closed, position-verified rows preceding an explicit truncation."""
    rows: list


class Runner:
    def __init__(self,config,adapter,protected,usage,make_body,invoke,validate,*,join=None,numbered=False):
        self.join=join or ''.join
        self.numbered=numbered
        self.config=config;self.adapter=adapter;self.protected=protected;self.usage=usage
        self.make_body=make_body;self.invoke=invoke;self.validate=validate
        self.checkpoint=config.get('_fragment_checkpoint');self.local={}
    def state(self,key,value=None):
        if callable(self.checkpoint):return self.checkpoint(key,value)
        if value is not None:self.local[key]=copy.deepcopy(value)
        return copy.deepcopy(self.local.get(key))
    def run(self,lines,path,depth=0,*,offset=0,origins=None):
        if origins is not None:
            if len(origins)!=len(lines):raise InputBlocked('初譯片段與原文座標不一致')
            body=self.make_body(lines,origins)
        else:
            body=self.make_body(lines,offset) if self.numbered else self.make_body(lines)
        key=digest([self.adapter,self.config.get('base_url'),path,body])
        saved=self.state(key)
        if saved and saved['state']=='blocked':raise InputBlocked(saved['message'],code='OUTPUT_REPLAN_BLOCKED')
        if saved and saved['state']=='complete':
            result=saved['translated'];self.validate(lines,result);self.usage.reuse(len(lines))
            return result
        if not saved:
            from http_dispatch import fragment
            token=fragment.set(key)
            try:
                result=self.invoke(body,lines,origins) if origins is not None else self.invoke(body,lines)
            finally:
                fragment.reset(token)
            prefix=result.rows if isinstance(result,Prefix) else []
            if result is not None and not isinstance(result,Prefix):
                self.validate(lines,result)
                self.state(key,{'state':'complete','translated':result})
                return result
            try:
                if depth>=6:raise InputBlocked('初譯輸出分段重試已達上限，已完成片段保留，未採用半成品')
                if prefix:
                    if len(prefix)>=len(lines):
                        raise InputBlocked('截斷的回覆缺少完整結尾，未保存候選。')
                    self.validate(lines[:len(prefix)],prefix)
                    children=[lines[len(prefix):]]
                    join=False
                elif len(lines)>1:
                    middle=len(lines)//2;children=[lines[:middle],lines[middle:]];join=False
                else:
                    text=lines[0];limit=len(text)//2
                    pieces=sentence_windows(text,lambda s:len(s)<=limit,self.protected)
                    children=[[p['text']] for p in pieces];join=True
                    if len(children)<2:raise InputBlocked('輸出片段無法再安全切分，未採用半成品')
            except InputBlocked as error:
                self.state(key,{'state':'blocked','message':str(error)})
                raise InputBlocked(str(error),code='OUTPUT_REPLAN_BLOCKED') from error
            saved={'state':'split','children':children,'join':join,'prefix':prefix}
            # Persist the failed parent's replacement before sending children.
            self.state(key,saved)
        elif saved.get('prefix'):
            self.usage.reuse(len(saved['prefix']))
        result=list(saved.get('prefix',[]))
        if result:
            self.validate(lines[:len(result)],result)
        # Recompute positions even for saved splits. Identical text is not a position.
        cp=0
        for i,child in enumerate(saved['children']):
            start=offset if saved['join'] else offset+len(result)
            positions=None
            if origins is not None:
                if saved['join']:
                    positions=[origins[0]+cp]
                    cp+=len(child[0])
                else:
                    positions=origins[len(result):len(result)+len(child)]
            result.extend(self.run(child,path+[i],depth+1,offset=start,origins=positions))
        if saved['join']:result=[self.join(result)]
        self.validate(lines,result)
        self.state(key,{'state':'complete','translated':result})
        return result
