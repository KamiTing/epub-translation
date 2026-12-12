"""Grounded entity contract; candidates never write the approved catalog."""
import re

INSTRUCTION = '''
輸出契約版本 entity-relations-v2。只回傳 JSON，欄位固定為：
{"contract_version":"entity-relations-v2","outline":"簡短章節大綱",
"entities":[{"id":"e1","kind":"person","canonical_source":"一個原文名稱或明確稱號","target":"候選繁中譯名","description":"這一個實體的簡短說明","evidence":{"unit_id":"原文區塊 ID","quote":"該區塊連續逐字引句"}}],
"aliases":[{"entity_id":"e1","source":"另一個原文名稱或稱呼","target":"保留該形式的候選譯名","form_type":"public_name","scope":"chapter","evidence":{"unit_id":"原文區塊 ID","quote":"同時含原名及別名、可證實同一人的連續引句"}}],
"relations":[{"subject_id":"e1","predicate":"parent_of","object_id":"e2","certainty":"explicit","evidence":{"unit_id":"原文區塊 ID","quote":"支持關係的連續原文引句"}}],
"patches":[{"unit_id":"draft id","before":"traditional 中唯一出現的連續字串","after":"繁中替換字串","reason":"簡短原因","evidence":"章節中的連續逐字日文引用"}],
"uncertainties":["待人工確認事項"]}。
entities 每筆只代表一個人或一個專名實體，id 唯一。kind 限 person/place/item/organization/concept。canonical_source 只准一個名稱，禁止 source_forms，也禁止把父女、母女、國王與王妃列為同一實體。不要因章中同時提到兩人便認定同一人。
aliases 只能指向已存在的單一 entity_id，source 不得等於 canonical_source，也不得是另一個實體的 canonical_source。保留每種形式自己的 target：全名不可取代小名。form_type 限 full_name/short_name/nickname/public_name/title；公開活動用名不等於私下小名，原文沒證明不得標 nickname。scope 固定 chapter，禁止建立全書通用對應。別名證據必須同時出現 canonical_source 與 source 並支持同一人；不足就不建 alias，放 uncertainties。私、我、父、父親、母、母親、哥哥等泛稱或代名詞不建 aliases；需描述稱呼時放 description 或 uncertainties。
relations 只表示不同實體間的關係，subject_id 和 object_id 都必須存在且不同。predicate 限 parent_of/child_of/sibling_of/spouse_of/teacher_of/student_of/ally_of/enemy_of。方向例：A 是 B 的父親，應是 A parent_of B，不能反過來。certainty 限 explicit/contextual：逐字明示用 explicit，靠上下文推斷用 contextual。資訊不足不要建立關係，放 uncertainties；不要把推測升格為已證實。parent_of 等親屬與師生關係兩端必須是 person。別名不可用 relation 表示，關係不可用 alias 表示。
所有 evidence 必須來自指定區塊，不得跨區塊拼接。候選名稱、別名、關係都尚未核准，不得自稱已寫入詞庫。不要為填滿結構添加一般詞語、無關人物或無證據關係。
before 不可為空且須唯一，patches 不可重疊，after 不得新增格式標記或更動換行。只修必要錯誤，不輸出整章翻譯，不加 Markdown code fence。
'''

def validate(value, chapter, *, cross_alias_evidence=False, distinct_same_names=False):
    errors=[]
    sources={x['id']:x['source'] for x in chapter}
    def shape(x,keys,label):
        if not isinstance(x,dict) or set(x)!=set(keys):
            errors.append(label+': invalid fields');return False
        return True
    def text(x):return isinstance(x,str) and bool(x.strip()) and len(x)<=6000
    def evidence(e,label,terms=()):
        if not shape(e,('unit_id','quote'),label):return
        if not isinstance(e['unit_id'],str) or e['unit_id'] not in sources or not text(e['quote']) or e['quote'] not in sources.get(e['unit_id'],''):
            errors.append(label+': source quote mismatch');return
        if any(t not in e['quote'] for t in terms):errors.append(label+': name absent from quote')
    if not shape(value,('contract_version','outline','entities','aliases','relations','patches','uncertainties'),'root'):return errors
    if value['contract_version']!='entity-relations-v2':errors.append('wrong version')
    if not isinstance(value['outline'],str):errors.append('invalid outline')
    for key in ('entities','aliases','relations','patches','uncertainties'):
        if not isinstance(value[key],list) or len(value[key])>100:errors.append('invalid '+key)
    if errors:return errors
    entities={};names=set()
    for e in value['entities']:
        if not shape(e,('id','kind','canonical_source','target','description','evidence'),'entity'):continue
        if not all(text(e[k]) for k in ('id','canonical_source','target','description')):errors.append('invalid entity text');continue
        if not re.fullmatch(r'e[1-9][0-9]*',e['id']):errors.append('invalid entity ID')
        if e['id'] in entities or (not distinct_same_names and e['canonical_source'] in names):errors.append('duplicate entity')
        if e['kind'] not in ('person','place','item','organization','concept'):errors.append('invalid kind')
        entities[e['id']]=e;names.add(e['canonical_source']);evidence(e['evidence'],'entity evidence',(e['canonical_source'],))
    seen=set();generic={'私','僕','俺','我','あなた','彼','彼女','父','父親','母','母親','兄','姉','弟','妹','哥哥','姐姐'}
    for a in value['aliases']:
        if not shape(a,('entity_id','source','target','form_type','scope','evidence'),'alias'):continue
        if not all(text(a[k]) for k in ('entity_id','source','target','form_type','scope')):errors.append('invalid alias text');continue
        e=entities.get(a['entity_id'])
        if not e:errors.append('dangling alias');continue
        alias_key=(a['entity_id'],a['source']) if distinct_same_names else a['source']
        collision=a['source']==e['canonical_source'] if distinct_same_names else a['source'] in names
        if collision or alias_key in seen:errors.append('alias collides with entity or alias')
        seen.add(alias_key)
        if a['source'] in generic:errors.append('generic alias prohibited')
        if a['form_type'] not in ('full_name','short_name','nickname','public_name','title') or a['scope']!='chapter':errors.append('invalid alias type/scope')
        evidence(a['evidence'],'alias evidence',(a['source'],) if cross_alias_evidence else (a['source'],e['canonical_source']))
    seen=set()
    for r in value['relations']:
        if not shape(r,('subject_id','predicate','object_id','certainty','evidence'),'relation'):continue
        if not all(text(r[k]) for k in ('subject_id','predicate','object_id','certainty')):errors.append('invalid relation text');continue
        s,o=entities.get(r['subject_id']),entities.get(r['object_id'])
        if not s or not o:errors.append('dangling relation');continue
        if s['id']==o['id']:errors.append('self relation prohibited')
        if r['predicate'] not in ('parent_of','child_of','sibling_of','spouse_of','teacher_of','student_of','ally_of','enemy_of'):errors.append('invalid predicate')
        if r['certainty'] not in ('explicit','contextual'):errors.append('invalid certainty')
        if r['predicate'] not in ('ally_of','enemy_of') and (s['kind']!='person' or o['kind']!='person'):errors.append('relation endpoint type mismatch')
        key=(r['subject_id'],r['predicate'],r['object_id'])
        if key in seen:errors.append('duplicate relation')
        seen.add(key);evidence(r['evidence'],'relation evidence')
    if any(not isinstance(x,str) for x in value['uncertainties']):errors.append('invalid uncertainty')
    return errors
