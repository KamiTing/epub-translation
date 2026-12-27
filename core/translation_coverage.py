"""TC01–03. The denominator is the source, never the number of model replies."""
import json
import re
import unicodedata
import coverage_explanations
import epub
import segmentation
import understanding
import name_policy
from review_context import digest

VERSION = 'tc.1'
KANA = re.compile(r'[\u3041-\u3096\u309d-\u309f\u30a1-\u30fa\u30fc-\u30ff\u31f0-\u31ff]+')
WORDS = re.compile(r'[\w一-鿿]')
BOUNDARIES = re.compile('[「」『』（）]')
NOTES = {
    'missing':'尚無選稿', 'format':'段落或行內標記不符', 'empty':'應譯位置沒有正文',
    'kana':'仍有日文，需補譯或逐處核准保留', 'name':'中文暫譯待核准',
    'conflict':'稱呼對應衝突', 'mismatch':'指定稱呼未對上', 'copy':'整段與原文一致，請確認是否同形詞',
    'short':'篇幅明顯縮短，請核對原意', 'number':'請核對數量與單位',
    'condition':'請核對否定或限制', 'dialogue':'對話或心聲邊界不同', 'omission':'已確認缺譯',
    'route':'語言未分流', 'repeat':'重複句可能漏譯'
}


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS tc_decisions(
        unit TEXT NOT NULL REFERENCES units(id) ON DELETE CASCADE,
        basis TEXT NOT NULL, spot TEXT NOT NULL, action TEXT NOT NULL,
        reason TEXT NOT NULL, created REAL NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS tc_repairs(
        unit TEXT NOT NULL REFERENCES units(id) ON DELETE CASCADE,
        basis TEXT NOT NULL, owner TEXT NOT NULL, PRIMARY KEY(unit,basis))""")
    db.execute('CREATE INDEX IF NOT EXISTS tc_lookup ON tc_decisions(unit,basis)')


def kana(text):
    """Keep original offsets, including markup between two kana."""
    chars, positions = [], []
    for m in re.finditer(r'\[\[[a-f0-9]{8}:\d+\]\]|.',text,re.S):
        if len(m[0])>1 or m[0] in '\u200b\ufeff':
            continue
        for c in unicodedata.normalize('NFKC', m[0]):
            chars.append(c)
            positions.append(m.start())
    for m in KANA.finditer(''.join(chars)):
        yield positions[m.start()],positions[m.end()-1]+1


def trace(part, target, offset, *, aligned=False):
    src = understanding.plain(part)
    plain = segmentation.plain(target)
    if not WORDS.search(src) and not KANA.search(plain):
        return
    if not WORDS.search(plain) and not segmentation.SCENE.fullmatch(src):
        yield 'empty',offset,offset+len(target)
        return
    for a,b in kana(target):
        yield 'kana',a+offset,b+offset
    # Discrepancies below are review cues only. Do not edit the text.
    if not KANA.search(src):
        return
    flags=[]
    if plain.strip()==src.strip():
        flags.append('copy')
    if len(src)>24 and len(plain.strip())*3<len(src.strip()):
        flags.append('short')
    if re.findall(r'\d+',src)!=re.findall(r'\d+',plain) and re.search(r'\d',src):
        flags.append('number')
    if (re.search('ない|なかった|だけ|のみ|なければ|限り',src) and
            not re.search('不|沒|未|無|別|僅|只|才|限|除非|唯|光是',plain)):
        flags.append('condition')
    # Sealed review prompts use the original conservative opening counts.
    # At paragraph alignment we can also check closing marks and nesting.
    changed=(BOUNDARIES.findall(src)!=BOUNDARIES.findall(plain) if aligned
             else any(src.count(q)!=plain.count(q) for q in '「『（'))
    if changed:
        flags.append('dialogue')
    if re.search(r'([^。！？]{2,}[。！？])\1',src) and not re.search(r'([^。！？]{1,}[。！？])\1',plain):
        flags.append('repeat')
    for key in flags:
        yield key,offset,offset+len(target)


def inspect(u,text,terms=(),choices=(),rules=(),language='ja',decisions=None):
    """All offsets are local to the unit. Source positions use the plain view."""
    src=understanding.plain(u)
    names=list(name_policy.rules(src,u['id'],terms,choices,rules)) if KANA.search(src) else []
    basis=digest([VERSION,u['id'],u['version'],u['selected'],u['source_text'],u.get('mapping'),text,language,
                  [r['rule_id'] for r in names]])
    actions=(decisions or {}).get((u['id'],basis),{})
    parts=u.get('parts') or [u]
    records=[]
    findings=[]
    explained=[]
    def peers(index):
        for j,other in enumerate(parts):
            if j!=index:
                yield understanding.plain(other),segmentation.plain(values[j])
    def add(kind,a,b,block,source_span,explanation=None,**extra):
        key=digest([block,kind,a,b,source_span])[:24]
        action=actions.get(key,{})
        if explanation and not action:
            explained.append(dict(key=key,kind=kind,block=block,source_cp=source_span,
                                  target_cp=[a,b],reason=explanation))
            return
        findings.append(dict(key=key,kind=kind,block=block,source_cp=source_span,
            target_cp=[a,b],reason=NOTES[kind],action=action.get('action'),note=action.get('reason'),**extra))
    fail=None
    if text is None:
        fail='missing'
    else:
        try:
            epub.validate_text(dict(u,parts=[]),text)
            values=segmentation.split_parts(u,text)
            if len(values)!=len(parts):
                fail='format'
        except (ValueError,epub.EpubError):
            fail='format'
    si=ti=0
    for i,part in enumerate(parts):
        block=part.get('block_id') or part.get('id') or u['id']
        source=understanding.plain(part)
        pos=[si,si+len(source)]
        si=pos[1]+4
        value=None if fail else values[i]
        start=text.index(value,ti) if value else ti
        end=start+len(value or '')
        records.append(dict(block=block,source_cp=pos,target_cp=None if fail else [start,end],
                            path=part.get('resource') or part.get('path'),xpath=part.get('xpath')))
        if fail:
            add(fail,0,0,block,pos)
        else:
            for kind,a,b in trace(part,value,start,aligned=language=='ja'):
                reason=(coverage_explanations.explain(kind,source,segmentation.plain(value),peers(i))
                        if language=='ja' and kind in ('dialogue','condition') else None)
                add(kind,a,b,block,pos,explanation=reason,excerpt=text[a:b] if kind=='kana' else '')
            if i<len(parts)-1:
                ti=text.index(u['boundaries'][i],end)+len(u['boundaries'][i])
    if language=='mixed' and text:
        add('route',0,len(text),u['id'],[0,len(src)])
    if not fail:
        for row in name_policy.assess(names,text,src)['positions']:
            pos=[row['start_cp'],row['end_cp']]
            rec=next((r for r in records if r['source_cp'][0]<=pos[0]<r['source_cp'][1]),None)
            if rec is None:
                add('format',0,0,u['id'],pos)
                continue
            a,b=row.get('target_cp',rec['target_cp'])
            if row['state']=='pending':
                kind='name'
            elif row['state']=='conflict':
                kind='conflict'
            elif row['match']!='literal':
                kind='mismatch'
            else:
                continue
            add(kind,a,b,rec['block'],pos,source=row['source'],suggestion=row.get('provisional'),
                literal=row['match']=='literal')
    if actions.get('meaning',{}).get('action')=='omission':
        add('omission',0,len(text or ''),u['id'],[0,len(src)])
    active=[f for f in findings if f['action'] not in ('allow','approve','clear')]
    hard={'missing','empty','format','kana','omission','route'}
    labels={'name','conflict','mismatch'}
    gaps={f['block'] for f in active if f['kind'] in hard}
    if any(f['kind'] in ('omission','route') for f in active):
        gaps.update(r['block'] for r in records)
    pending=any(f['kind'] in labels for f in active)
    checked=actions.get('meaning',{}).get('action')=='verified'
    cues=any(f['kind'] not in hard|labels for f in active) and not checked
    return dict(unit_id=u['id'],language=language,version=u['version'],selected=u['selected'],basis=basis,
                target_digest=epub.digest((text or '').encode()),
                blocks=records,findings=findings,explained=explained,missing=len(gaps),advisory=cues,
                translation_complete=not gaps,terminology_resolved=False if pending else True if names else None,
                semantic_verified=False if gaps else True if checked else None,
                decision=actions.get('meaning'),authority=digest(actions))


def decisions_for(store,bid,cid):
    result={}
    for r in store.rows("""SELECT t.* FROM tc_decisions t JOIN units u ON t.unit=u.id
                            WHERE u.book=? AND u.chapter=? ORDER BY t.rowid""",(bid,cid)):
        result.setdefault((r['unit'],r['basis']),{})[r['spot']]=r
    return result

class AdoptionGuard:
    """Check the proposed text independently of model votes. One chapter per transaction."""
    def __init__(self, store, book, chapter):
        self.store = store
        self.decisions = decisions_for(store, book, chapter)
        self.decided = {key for key, _ in self.decisions}
        self.selected = {}

    def _current(self, unit, text):
        # Exceptions belong to the exact selected revision, occurrence rules and language.
        key = unit['id']
        if key not in self.decided or not unit['selected']:
            return None
        cache_key = (key, unit['selected'], unit['version'], text)
        if cache_key not in self.selected:
            import chapter_routes, name_rules, person_search
            store, book, chapter = self.store, unit['book'], unit['chapter']
            row = store.db.execute('SELECT text FROM revisions WHERE id=? AND unit=?',
                                   (unit['selected'], key)).fetchone()
            if not row or row[0] != text:
                return None
            choices = person_search.chapter_choices(store, book, chapter, {key:unit})
            rules = name_rules.effective(store, book, [dict(unit, unit_id=key)], matching_only=True)
            route = chapter_routes._index(store, book).get(chapter, {})
            language = chapter_routes._saved(store, book).get(str(chapter),
                        route.get('detected') or route.get('declared'))
            self.selected[cache_key] = inspect(unit, text, store.terms(book), choices.get(key, []),
                                                rules, language, self.decisions)
        return self.selected[cache_key]

    def retained(self, unit, text):
        current = self._current(unit, text)
        return bool(current and current['translation_complete'] and
                    any(f['kind']=='kana' and f['action']=='allow' for f in current['findings']))

    def block(self, unit, text, *, candidate=False):
        # An unselected candidate cannot borrow an exception from another revision.
        current = None if candidate else self._current(unit, text)
        checked = current or inspect(unit, text)
        if checked['translation_complete']:
            return None
        subject = '候選稿' if candidate else '目前譯稿'
        if any(f['kind']=='kana' and f['action']!='allow' for f in checked['findings']):
            return subject + '仍有未核准的日文，已保留現稿，請核對原文。'
        return subject + '有缺譯或格式問題，已保留現稿，請核對原文。'


def rollup(rows,proofs):
    values={}
    for key,raw in rows.items():
        r=dict(raw)
        proof=proofs.get(key)
        if proof:
            r['application']=proof.get('application')
            if proof.get('pending'):
                r['requires_human']=True
            r['omissions']=proof.get('omissions',[])
            if r['translation_complete'] and (not r['decision'] or r['decision']['action']=='revoke'):
                r['semantic_verified']=proof['passed']
                if r['omissions']:
                    r['translation_complete']=False
                    r['missing']=len(r['blocks'])
        r['needs_check']=bool(r['advisory'] and r['semantic_verified'] is not True)
        r['blocked']=bool(r['missing'] or r['terminology_resolved'] is False or
                          r['semantic_verified'] is False or r['needs_check'] or r.get('requires_human',False))
        values[key]=r
    result=dict(total=sum(len(r['blocks']) for r in values.values()),
                gaps=sum(r['missing'] for r in values.values()),
                pending_names=sum(r['terminology_resolved'] is False for r in values.values()),
                blocked=sum(r['blocked'] for r in values.values()),
                verified=sum(r['semantic_verified'] is True for r in values.values()),
                unchecked=sum(r['semantic_verified'] is None for r in values.values()),
                warnings=sum(r['needs_check'] for r in values.values()),
                protected=sum(r['protected'] for r in values.values()),
                first=next((k for k,r in values.items() if r['blocked']),None),
                revision=digest([(k,r['basis'],r['authority'],r['semantic_verified']) for k,r in values.items()]))
    return result,values


def detail(store,key):
    import review_state
    with store.lock:
        u=store.unit(key)
        view=review_state.projection(store,u['book'])['_coverage']
        row=view[key]
        keys=list(view)
        i=keys.index(key)
        following=next((k for k in keys[i+1:]+keys[:i] if view[k]['blocked']),None)
        text=store.db.execute('SELECT text FROM revisions WHERE unit=? AND id=?',(key,u['selected'])).fetchone()
        previous=store.rows('SELECT action,reason,created,basis,spot FROM tc_decisions WHERE unit=? ORDER BY rowid DESC LIMIT 50',(key,))
        timeline=[]
        if store.db.execute("SELECT 1 FROM sqlite_master WHERE name='provider_artifacts'").fetchone():
            for layer,data in store.db.execute("""SELECT a.kind,a.data FROM provider_artifacts a
                    JOIN revisions r ON r.request=a.request WHERE r.id=? AND r.unit=?
                    AND a.kind IN ('adapted_output','converted_output','tw_result') ORDER BY a.id""",(u['selected'],key)):
                value=json.loads(data)
                for field,label in ([('before','轉繁前'),('after','轉繁後')] if layer=='tw_result' else
                                    [('text','初譯組裝' if layer=='adapted_output' else '字形轉換')]):
                    if isinstance(value.get(field),str):
                        timeline.append(dict(stage=label,kana=len(list(kana(value[field]))),
                                             cues=cues(understanding.plain(u),value[field])))
        if text:
            timeline.append(dict(stage='目前選稿',kana=len(list(kana(text[0]))),
                                 cues=cues(understanding.plain(u),text[0])))
        candidate=store.db.execute("""SELECT text FROM revisions WHERE unit=? AND id<>?
                        AND created>(SELECT created FROM revisions WHERE id=?)
                        ORDER BY created DESC,rowid DESC LIMIT 1""",(key,u['selected'],u['selected'])).fetchone()
        return dict(row,timeline=timeline,candidate=candidate[0] if candidate else None,next=following,chapter=u['chapter'],number=u['ordinal']+1,source=understanding.plain(u),target=text[0] if text else '',history=previous)


def decide(store,key,body):
    from store import Conflict
    import book_pipeline,time
    with store.atomic_write():
        u=store.unit(key)
        book_pipeline.block_manual(store,u['book'])
        row=detail(store,key)
        if (not u['selected'] or body.get('basis')!=row['basis'] or body.get('authority')!=row['authority']
                or store.db.execute('SELECT 1 FROM workspace_drafts WHERE unit=?',(key,)).fetchone()):
            raise Conflict('請先保存並重新載入目前選稿和判定')
        action=body.get('action')
        spot=body.get('spot')
        reason=body.get('reason','')
        if not isinstance(reason,str) or len(reason)>500 or not reason.strip():
            raise ValueError('請說明本次判定理由（最多 500 字）')
        issue=next((r for r in row['findings'] if r['key']==spot),None)
        if spot=='meaning':
            if action not in ('verified','omission','revoke') or (
                    action=='verified' and any(r['kind'] in ('missing','format','empty','kana','route')
                    and r['action']!='allow' for r in row['findings'])):
                raise ValueError('請先處理缺譯或逐處核准保留')
        elif not issue or (action!='revoke' and
             not (action=='allow' and issue['kind']=='kana' and
                  segmentation.plain(issue['excerpt']) in row['source']) and
             not (action=='approve' and issue['kind']=='name' and not row['missing']) and
             not (action=='clear' and issue['kind'] in ('copy','short','condition','number','dialogue','repeat'))):
            raise ValueError('這項問題必須先修改譯文或核對稱呼對應')
        store.db.execute('INSERT INTO tc_decisions VALUES(?,?,?,?,?,?)',
                         (key,row['basis'],spot,action,reason.strip(),time.time()))
        return detail(store,key)

CONTRACT = """
完整性 tc.1。逐句查每個動作、限定、否定、因果與重複強調，再反查譯文有沒有補寫。可合譯。coverage_cues 只供定位，必須自行核對。確定漏譯須 rejected，缺資料用 uncertain。整段 unit 的 rejected 可加 omissions 陣列，每項形如 {"quote":"漏掉的逐字原句","at":5,"left":"插入點左側原有文字","right":"右側原有文字"}。at 是 proposed_translation 的 Unicode 碼位，從 0 起算。左右引句必須緊鄰且合起來唯一，開頭或結尾才可單側為空。定位不唯一只報 reason 及 evidence。不可同時提供 repair_span。"""


def cues(source,target):
    return sorted({k for k,_,_ in trace(dict(source_text=source,mapping={}),target,0)})


def anchor(text,span):
    from store import Conflict
    a,left,right=span['at'],span['left'],span['right']
    if (type(a)!=int or not 0<=a<=len(text) or not isinstance(left,str) or not isinstance(right,str)
            or not 0<len(left+right)<=200 or (not left and a!=0) or (not right and a!=len(text))
            or not text[:a].endswith(left) or not text[a:].startswith(right)
            or text.find(left+right)!=text.rfind(left+right)
            or any(m.start()<a<m.end() for m in segmentation.MARKER.finditer(text))
            or '[[' in left+right or ']]' in left+right):
        raise Conflict('補譯插入點無法唯一對回受驗稿')
    return a,a


def validate_omissions(snapshot,item,decision):
    from store import Conflict
    import chapter_review
    rows=decision['omissions']
    if (item['kind']!='unit' or not item['id'].startswith('unit:') or decision['verdict']!='rejected'
            or not isinstance(rows,list) or not 1<=len(rows)<=6):
        raise ValueError('缺句必須對應未通過的完整區塊')
    key=item['unit_id']
    target=chapter_review.units(snapshot)[key]['proposed_translation']
    source=snapshot['_sources'][key]['text']
    seen=set()
    for row in rows:
        if (not isinstance(row,dict) or set(row)!={'quote','at','left','right'}
                or not isinstance(row['quote'],str) or not 0<len(row['quote'].strip())<=3000
                or source.count(row['quote'])!=1):
            raise ValueError('缺句原文無法唯一定位')
        try:
            pos=anchor(target,row)
        except Conflict as e:
            raise ValueError(str(e)) from e
        if pos in seen or row['quote'] in seen:
            raise ValueError('缺句位置重複')
        seen.update([pos,row['quote']])

def reserve(store,unit,context,owner):
    """Resume the same sealed step only. A provider change is not new evidence."""
    from store import Conflict
    quotes=sorted({gap['quote'] for votes in context['prior_checks'].values()
                   for vote in votes for gap in vote.get('omissions',[])})
    basis=digest([unit['source_sha256'],context['current_translation'],quotes])
    params=(unit['id'],basis)
    store.db.execute('INSERT OR IGNORE INTO tc_repairs VALUES(?,?,?)',(*params,owner))
    if store.db.execute('SELECT owner FROM tc_repairs WHERE unit=? AND basis=?',params).fetchone()[0]!=owner:
        raise Conflict('相同證據已嘗試補譯，保留現稿待確認')
