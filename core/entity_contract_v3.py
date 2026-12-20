"""Cross-span evidence with explicit fact and summary dependencies."""
import copy
from store import dumps
import entity_contract_v2

INSTRUCTION='''
使用 entity-relations-v3。保留上述 entities/aliases/relations/patches/outline/chapters/uncertainties 的欄位，另增加：
合併時逐項回查原句的主體、職稱、時期、否定、關係方向及數量。前任與現任不可互換。描述及摘要不可擴張主張，無據或有反證則保留未決，不以另一窗的摘要為證。
evidence:[{id:"ev1",unit_id:"原文區塊",start_cp:0,end_cp:10,quote:"此範圍逐字原文"}]；位移為 Unicode 字元，不是 bytes。
claims:[{id:"c1",kind:"identity|same_person|relation|event|attribute|location|other",subject:"entity id 或事件主體",object:"對象或原表記",statement:"單一可核對事實",certainty:"explicit|contextual|hypothesis",evidence_refs:["ev1"]}]。
summary_sentences:[{id:"s1",chapter:0,text:"一句章節摘要",claim_refs:["c1"]}]。
entities 另加 claim_refs（支撐 description 的事實）；aliases 另加 identity_claim_ref；relations 另加 claim_ref。
每個描述、別名與關係須有上述 Claim。aliases 的 same_person Claim.subject=entity_id，object=source；支援證據可在不同區塊，但各引句必須分開逐字定位，合起來須涵蓋 canonical_source 與 source；共現不代表同人，交由獨立檢查判斷。aliases.evidence 仍保留一個含 source 的真實代表引句供介面定位。
同一人不同全名／簡稱／小名仍保留各自 target，不能猜假名漢字。hypothesis 只能作待確認線索。
不同人物可以有相同 canonical_source 或共用別名拼寫，必須保留不同 entity id、各自身分主張及證據，不能以相同拼寫合併。別名只在所屬 entity_id 內唯一且不能等於該人物的 canonical_source。相同表記不構成可直接套用的全章替換規則；位置未能消歧時保留疑點。
chapters.summary 必須依序以換行串接該章 summary_sentences.text；outline 必須以換行串接全部 summary_sentences.text。摘要不可另加沒有 claim_refs 的事實。沒有足夠證據就留空摘要與陣列，不能補造。所有新增陣列最多 100 項。
'''

def normalize(value,sources):
    if not isinstance(value,dict):raise ValueError('人物契約須為物件')
    extras={'evidence','claims','summary_sentences'}
    required={'contract_version','outline','chapters','entities','aliases','relations','patches','uncertainties'}|extras
    if set(value)!=required or value['contract_version']!='entity-relations-v3':raise ValueError('人物 v3 根欄位無效')
    for key in extras|{'entities','aliases','relations','patches','uncertainties','chapters'}:
        if not isinstance(value[key],list) or len(value[key])>100:raise ValueError('人物 v3 資料過長或格式錯誤')
    for key,fields in (
        ('entities',{'id','kind','canonical_source','target','description','evidence','claim_refs'}),
        ('aliases',{'entity_id','source','target','form_type','scope','evidence','identity_claim_ref'}),
        ('relations',{'subject_id','predicate','object_id','certainty','evidence','claim_ref'})):
        if any(not isinstance(r,dict) or set(r)!=fields for r in value[key]):raise ValueError('人物 v3 項目欄位無效')
    def text(v):return isinstance(v,str) and bool(v.strip()) and len(v)<=6000
    def refs(v,known):return isinstance(v,list) and bool(v) and all(isinstance(k,str) and k in known for k in v) and len(v)==len(set(v))
    def lookup(known,key):return known.get(key) if isinstance(key,str) else None
    evidence={}
    for e in value['evidence']:
        if not isinstance(e,dict) or set(e)!={'id','unit_id','start_cp','end_cp','quote'} or not text(e['id']) or e['id'] in evidence:raise ValueError('證據識別或欄位無效')
        raw=sources.get(e['unit_id']) if isinstance(e['unit_id'],str) else None
        a,b=e['start_cp'],e['end_cp']
        if raw is None or type(a) is not int or type(b) is not int or not 0<=a<b<=len(raw) or not text(e['quote']) or raw[a:b]!=e['quote']:raise ValueError('證據位置與原文不符；不可拼接引句')
        evidence[e['id']]=e
    claims={}
    for c in value['claims']:
        if not isinstance(c,dict) or set(c)!={'id','kind','subject','object','statement','certainty','evidence_refs'}:raise ValueError('事實主張欄位無效')
        if any(not text(c[k]) for k in ('id','subject','object','statement')) or c['id'] in claims:raise ValueError('事實主張識別或文字無效')
        if c['kind'] not in ('identity','same_person','relation','event','attribute','location','other') or c['certainty'] not in ('explicit','contextual','hypothesis') or not refs(c['evidence_refs'],evidence):raise ValueError('事實主張缺少有效證據')
        claims[c['id']]=c
    normalized=copy.deepcopy({k:v for k,v in value.items() if k not in extras})
    normalized['contract_version']='entity-relations-v2'
    entities={e['id']:e for e in value['entities'] if isinstance(e,dict) and isinstance(e.get('id'),str)}
    for e in normalized['entities']:
        if not refs(e.pop('claim_refs',None),claims):raise ValueError('人物描述缺少事實依賴')
    for a in normalized['aliases']:
        claim=lookup(claims,a.pop('identity_claim_ref',None));entity=lookup(entities,a.get('entity_id'))
        if not claim or not entity or claim['kind']!='same_person' or claim['subject']!=a['entity_id'] or claim['object']!=a['source']:raise ValueError('別名缺少對應同人主張')
        quotes=[evidence[r]['quote'] for r in claim['evidence_refs']]
        if not all(text(name) and any(name in q for q in quotes) for name in (entity['canonical_source'],a['source'])):raise ValueError('跨段別名證據未涵蓋兩個表記')
    for r in normalized['relations']:
        claim=lookup(claims,r.pop('claim_ref',None))
        if not claim or claim['kind']!='relation' or (claim['subject'],claim['object'])!=(r['subject_id'],r['object_id']):raise ValueError('關係缺少對應方向的事實主張')
    legacy={k:v for k,v in normalized.items() if k!='chapters'}
    errors=entity_contract_v2.validate(legacy,[{'id':k,'source':v} for k,v in sources.items()],cross_alias_evidence=True,distinct_same_names=True)
    if errors:raise ValueError('人物 v3 結構無效：'+'；'.join(errors[:5]))
    ids=set();by_chapter={}
    for s in value['summary_sentences']:
        if not isinstance(s,dict) or set(s)!={'id','chapter','text','claim_refs'} or not text(s['id']) or s['id'] in ids or type(s['chapter']) is not int or not text(s['text']) or not refs(s['claim_refs'],claims):raise ValueError('摘要句缺少有效事實依賴')
        ids.add(s['id']);by_chapter.setdefault(s['chapter'],[]).append(s['text'])
    if any(not isinstance(c,dict) or set(c)!={'chapter','summary'} or type(c['chapter']) is not int or c['summary']!='\n'.join(by_chapter.get(c['chapter'],[])) for c in value['chapters']):raise ValueError('章節摘要與有依據的摘要句不一致')
    if set(by_chapter)-{c['chapter'] for c in value['chapters']}:raise ValueError('摘要句超出所選章節')
    if value['outline']!='\n'.join(s['text'] for s in value['summary_sentences']):raise ValueError('大綱包含未登錄的摘要內容')
    return normalized,{'version':'facts.v3','evidence':value['evidence'],'claims':value['claims'],'summary_sentences':value['summary_sentences'],
                       'entity_dependencies':{e['id']:e['claim_refs'] for e in value['entities']},
                       'alias_claims':{a['source']:a['identity_claim_ref'] for a in value['aliases'] if sum(b['source']==a['source'] for b in value['aliases'])==1},
                       'alias_bindings':[{'entity_id':a['entity_id'],'source':a['source'],'claim_ref':a['identity_claim_ref']} for a in value['aliases']],
                       'relation_claims':{dumps([r['subject_id'],r['predicate'],r['object_id']]):r['claim_ref'] for r in value['relations']},
                       'alias_dependencies':[a['identity_claim_ref'] for a in value['aliases']],
                       'relation_dependencies':[r['claim_ref'] for r in value['relations']]}
