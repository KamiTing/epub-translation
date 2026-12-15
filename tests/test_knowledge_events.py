"""K10b-8/9 controlled event ranking, no model, no downloaded corpus."""
from collections import Counter
import json
import math
import sqlite3
from time import perf_counter
from types import SimpleNamespace
import unittest

from test_entity_contract_v3 import fixture,normalize
import fact_memory
import memory_context as mem
from knowledge_route import size

objects='銀時計 白手袋 赤手帳 青羽根 黒真珠 金貨 古地図 魔石 指輪 宝剣 紅茶 花束 羊皮紙 薬草 銀貨 水晶 砂時計 鉄鎖'.split()
zh='銀製懷錶 白色手套 紅色筆記本 藍色羽毛 黑珍珠 金幣 老地圖 魔法石 戒指 寶劍 茶葉 鮮花 羊皮卷 草藥 銀幣 晶石 沙漏 鐵鍊'.split()


def prepare(value,sources):
    graph,facts=normalize(value,sources)
    store=SimpleNamespace(db=sqlite3.connect(':memory:'))
    fact_memory.save(store,'r','b',facts)
    fact_memory.activate(store,'r',{c['id'] for c in facts['claims']})
    g={k:graph[k] for k in ('entities','aliases','relations')}
    g['claims']=facts['claims']
    item=dict(chapter=0,graph=fact_memory.project_graph(store,'r',g),
              facts=fact_memory.active(store,'r'),review_id='r',status='依原工作設定通過模型檢查，非人工核准')
    return store,item


def relation_case(n=20):
 v,src=fixture()
 for i in range(n):
  key=f'ur{i}'
  partner='ミオ' if i==n-1 else '同伴'+str(i)
  quote='三原涼と'+partner+'は共に戦った。'
  src[key]=quote
  v['evidence'].append(dict(id=key,unit_id=key,start_cp=0,end_cp=len(quote),quote=quote))
  ev=dict(unit_id=key,quote=quote)
  v['entities'].append(dict(id='e'+str(i+2),kind='person',canonical_source=partner,target='美緒' if i==n-1 else partner,description='昔日的同伴',evidence=ev,claim_refs=['n'+key]))
  v['claims'].append(dict(id='n'+key,kind='identity',subject='e'+str(i+2),object=partner,statement='這是'+partner,certainty='explicit',evidence_refs=[key]))
  v['claims'].append(dict(id='r'+key,kind='relation',subject='e1',object='e'+str(i+2),statement='共同戰鬥的夥伴',certainty='explicit',evidence_refs=[key]))
  v['relations'].append(dict(subject_id='e1',predicate='ally_of',object_id='e'+str(i+2),certainty='explicit',evidence=ev,claim_ref='r'+key))
 return v,src

def events(unseen=False):
    v,src=fixture()
    answers=[]
    who,where='涼','星砂塔'
    if unseen:
        who,where='凜','青葉港'
        v=json.loads(json.dumps(v,ensure_ascii=False).replace('三原涼','桜木凜').replace('涼','凜'))
        src={k:s.replace('三原涼','桜木凜').replace('涼','凜') for k,s in src.items()}
    words=objects if not unseen else '白鈴 黒傘 月石 紅玉 茶碗 金鍵'.split()*2
    for i,word in enumerate(words):
        key='ur'+str(i)
        when=('春祭' if i<6 else '冬祭') if unseen else ''
        quote=f'{who}は{when}{where}で{word}を返すと約束した。'
        if unseen and i%3==0:quote+=('青葉港の市場に立つ。'*5)
        label='返還物品第'+str(i)+'號' if unseen else '歸還'+zh[i]
        src[key]=quote
        v['evidence'].append(dict(id=key,unit_id=key,start_cp=0,end_cp=len(quote),quote=quote))
        v['claims'].append(dict(id='event'+str(i),kind='event',subject='e1',object=label,
            statement='答應在塔中'+label,certainty='explicit',evidence_refs=[key]))
        answers.append((who,when,where,word,key))
    store,item=prepare(v,src)
    return store,item,answers


def legacy(query,docs):
    return [0]*len(docs)


def idf(query,docs):
    df=Counter(t for doc in docs for t in set(doc))
    return [sum(math.log((len(docs)+1)/(df[t]+1)) for t in sorted(query.intersection(doc))) for doc in docs]


def bm25(query,docs,k1=1.2,b=.75):
    df=Counter(t for doc in docs for t in set(doc))
    n=len(docs)
    average=sum(map(len,docs))/max(1,n) or 1
    result=[]
    for doc in docs:
        counts=Counter(doc)
        norm=k1*(1-b+b*len(doc)/average)
        result.append(sum(math.log(1+(n-df[t]+.5)/(df[t]+.5))*counts[t]*(k1+1)/(counts[t]+norm)
                          for t in sorted(query.intersection(counts))))
    return result


def covers(packet,key):
    facts=packet['facts']
    claims={c['id']:c for c in facts['claims']}
    refs={e['id']:e for e in facts['evidence']}
    target=claims.get('event'+key[2:])
    return bool(target and target['subject']=='e1' and key in target['evidence_refs']
                and refs[key]['unit_id']==key and 'c1' in claims and 'c2' in claims
                and all(set(c['evidence_refs'])<=refs.keys() for c in claims.values()))


def compare(unseen=False,common=True):
    store,entry,answers=events(unseen)
    result={}
    try:
        for ranker in (legacy,mem.shared_cues,idf,bm25):
            totals=Counter()
            start=perf_counter()
            for who,when,where,obj,key in answers:
                text=f'{who}は{when}{obj}を持って{where if common else "町"}へ向かった。'
                view=mem.relevant_view(store,entry,text)
                index={}
                rows,stats=mem.select([view],text,max_bytes=12000,index=index,ranker=ranker)
                totals['selected']+=int(any(covers(p,key) for p in rows))
                totals['first']+=int(covers(rows[0],key))
                totals['offered']+=int(any(covers(p,key) for p in index.values()))
                totals['bytes']+=size(rows)+size(stats)
                assert size(rows)<=12000
            totals['ms']=round(1000*(perf_counter()-start),2)
            result[ranker.__name__]=dict(totals)
    finally:
        store.db.close()
    return result


class EventRanking(unittest.TestCase):
    def test_paired_at_same_capacity(self):
        for scope,unseen,common in [('distinct',False,False),('shared',False,True),('holdout',True,True)]:
            result=compare(unseen,common)
            print(scope,result)
            count=12 if unseen else 18
            if scope=='shared':
                self.assertLess(result['legacy']['selected'],count)
            self.assertEqual(result['shared_cues']['selected'],count)
            self.assertEqual(result['shared_cues']['first'],count)

    def test_no_evidence_never_votes_for_identity(self):
        store,entry,_=events()
        self.addCleanup(store.db.close)
        self.assertFalse(mem.select([entry],'青葉港の鉄鎖')[0])
        entry=mem.relevant_view(store,entry,'涼は星砂塔に行った。')
        a=mem.select([entry],'涼は星砂塔に行った。')
        self.assertTrue(a[1]['ambiguous_top'])
        self.assertEqual(mem.shared_cues({'星砂','砂塔'},[['星砂']*30,['星砂','砂塔']]),[1,2])
        self.assertEqual(mem.select([entry,entry],'涼は星砂塔に行った。')[0],a[0])
        # Rebuilding scores from the eligible pool removes withdrawn documents.
        for fn in (mem.shared_cues,idf,bm25):
            self.assertEqual(fn({'紅玉'},[['紅玉'],['波止']])[1],0)
            self.assertEqual(fn({'紅玉'},[['波止']]),[0])
