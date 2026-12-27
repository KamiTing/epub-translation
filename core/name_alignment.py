"""Occurrence-level lexical coverage, never a claim of semantic alignment."""
import re,json
from collections import Counter
from review_context import digest

REVIEW_INSTRUCTION='''若 resolution_context.name_alignment 存在，驗證輸出另加 name_alignments:{mentions:[{mention_id,kind:"translated|pronominal|omitted|wrong|uncertain",start_cp:譯文起點或null,end_cp:譯文終點或null,quote:"逐字譯文或空字串",reason:"逐次語意理由"}],extras:[{start_cp,end_cp,quote,verdict:"justified|unjustified|uncertain",reason}]}。mentions 完整涵蓋指定每次原文出現，各一次；translated 必須保留適用譯名；pronominal 是語意有依據的代名詞；omitted 須解釋省略為何不失去原意，位置用 null、quote 用空字串。wrong／uncertain 不得整體 approved。extras 涵蓋所有未被 mentions 的非空譯文範圍對應到的核准稱呼字面位置，每處須解釋，不得漏掉額外人名。所有位置是 proposed_translation 的 Unicode 字元位置，不是 bytes；不可把同一段譯文重複指派給兩次原名。若有 target_range，只能在該段核對。draft_status 的 present 表示現稿已有，added 表示候選新增，ambiguous 表示無法區分。preceding_occurrence 只是前段線索，須分辨各人物的指代與施受角色，不得視為身分證明。人工指定（mention_id 以 confirmed: 開頭）須對回指定譯名才能核准。只要有 unjustified／uncertain，不得整體 approved。'''

def requirement(conflicts,source,text):
    relevant=[c for c in conflicts if c.get('kind')=='name_alignment']
    if not relevant:return None
    mentions={m['id']:m for c in relevant for m in c['mentions']}
    targets={(h['start_cp'],h['end_cp']):h for c in relevant for h in c['target_mentions']}
    value={'version':'name_alignment_review.v1','source_hash':digest(source),'target_hash':digest(text),
           'mentions':sorted(mentions.values(),key=lambda m:(m['start_cp'],m['id'])),
           'target_mentions':[targets[k] for k in sorted(targets)]}
    value['basis']=digest(value)
    return value

def validate_review(required,text,value,verdict):
    if digest(text)!=required['target_hash']:raise ValueError('稱呼判定譯稿版本不符')
    if not isinstance(value,dict) or set(value)!={'mentions','extras'} or not isinstance(value['mentions'],list) or not isinstance(value['extras'],list):raise ValueError('逐次稱呼判定格式錯誤')
    expected={m['id']:m for m in required['mentions']};seen=set();occupied=[];unresolved=False
    def rationale(row):
        if not isinstance(row['reason'],str) or not 1<=len(row['reason'].strip())<=2000:raise ValueError('逐次稱呼判定須說明理由')
    def span(row,empty=False):
        a,b,q=row['start_cp'],row['end_cp'],row['quote']
        if empty and a is None and b is None and q=='':return None
        if type(a) is not int or type(b) is not int or not 0<=a<b<=len(text) or not isinstance(q,str) or text[a:b]!=q:raise ValueError('稱呼判定位置與譯文引句不符')
        return a,b
    for row in value['mentions']:
        if not isinstance(row,dict) or set(row)!={'mention_id','kind','start_cp','end_cp','quote','reason'}:raise ValueError('逐次稱呼項目欄位錯誤')
        mid=row['mention_id'];kind=row['kind']
        if not isinstance(mid,str) or mid not in expected or mid in seen or kind not in ('translated','pronominal','omitted','wrong','uncertain'):raise ValueError('逐次稱呼項目缺漏、重複或越界')
        seen.add(mid);rationale(row);position=span(row,kind in ('omitted','uncertain'))
        if verdict=='approved' and mid.startswith('confirmed:') and kind!='translated':
            raise ValueError('人工逐處指定的稱呼須對回指定譯名，不能自動略過')
        if kind=='omitted' and position is not None:raise ValueError('省略的稱呼不應指定譯文位置')
        if kind=='translated' and row['quote'] not in expected[mid]['targets']:raise ValueError('逐次稱呼沒有使用適用譯名')
        if position:
            bounds=expected[mid].get('target_range')
            if bounds and not bounds[0]<=position[0]<position[1]<=bounds[1]:
                raise ValueError('稱呼位置不在指定的對應段落')
            if kind=='pronominal' and any(h['start_cp']<position[1] and position[0]<h['end_cp'] for h in required['target_mentions']):
                raise ValueError('不可把譯名當作代詞以略過額外稱呼')
            if any(position[0]<b and position[1]>a for a,b in occupied):raise ValueError('同一譯文位置不能重複核對不同原名')
            occupied.append(position)
        unresolved|=kind in ('wrong','uncertain')
    if seen!=set(expected):raise ValueError('逐次稱呼判定未涵蓋每次出現')
    extras={(h['start_cp'],h['end_cp']):h for h in required['target_mentions'] if not any(a<=h['start_cp'] and h['end_cp']<=b for a,b in occupied)}
    seen=set()
    for row in value['extras']:
        if not isinstance(row,dict) or set(row)!={'start_cp','end_cp','quote','verdict','reason'} or row['verdict'] not in ('justified','unjustified','uncertain'):raise ValueError('額外稱呼判定格式錯誤')
        position=span(row);rationale(row)
        if position not in extras or position in seen:raise ValueError('額外稱呼位置重複或越界')
        seen.add(position);unresolved|=row['verdict']!='justified'
    if seen!=set(extras):raise ValueError('額外譯名未完整核對')
    if verdict=='approved' and unresolved:raise ValueError('仍有錯誤或不確定稱呼，不得核准')
    return required['basis']

def remaining(conflicts,source,text,checks,stages):
    required=requirement(conflicts,source,text)
    if not required or not stages:return conflicts
    for stage in stages:
        check=checks.get(stage,{})
        if check.get('verdict')!='approved' or check.get('name_alignment_basis')!=required['basis']:return conflicts
        try:validate_review(required,text,check.get('name_alignments'),'approved')
        except (ValueError,TypeError,KeyError):return conflicts
    return [c for c in conflicts if c.get('kind')!='name_alignment']

def setup(store):
    store.db.execute('CREATE TABLE IF NOT EXISTS name_alignment_reviews(unit TEXT,basis TEXT,data TEXT,state TEXT,PRIMARY KEY(unit,basis))')

def invalidate(store,unit):
    setup(store);store.db.execute("UPDATE name_alignment_reviews SET state='stale' WHERE unit=?",(unit,))

def record(store,unit,required,result):
    if not required or result.get('status')!='approved':return
    setup(store)
    store.db.execute("INSERT OR REPLACE INTO name_alignment_reviews VALUES(?,?,?,'approved')",(unit,required['basis'],json.dumps(result,ensure_ascii=False)))

def filter_saved(store,unit,source,text,conflicts,*,approvals=None):
    required=requirement(conflicts,source,text)
    if not required:return conflicts
    if approvals is not None:
        data=approvals().get((unit,required['basis']))
    else:
        row=store.db.execute("SELECT data FROM name_alignment_reviews WHERE unit=? AND basis=? AND state='approved'",(unit,required['basis'])).fetchone()
        data=row[0] if row else None
    if data is None:return conflicts
    result=json.loads(data)
    return remaining(conflicts,source,text,result.get('checks',{}),result.get('requirements',[]))

def inspect(projection,unit_id,text,source_text=None,*,scope=None):
    forms={f['id']:f for f in projection['name_forms'] if f['approval'] in ('editorial_registered','machine_checked')}
    mentions=[]
    for m in projection['mentions']:
        if m['unit_id']!=unit_id:continue
        relevant=[forms[f] for f in m['form_refs'] if f in forms]
        if not relevant:continue
        mentions.append({'id':m['id'],'start_cp':m['start_cp'],'end_cp':m['end_cp'],'source':m['source'],
                         'targets':sorted({f['target'] for f in relevant}),'form_refs':[f['id'] for f in relevant],
                         'rule_hashes':[digest({k:f.get(k) for k in ('id','entity_ref','source','target','form_type','scope','revealed_at','approval')}) for f in relevant]})
    choices=[c for c in projection.get('confirmed_occurrences',[]) if c['unit_id']==unit_id]
    if choices:
        offset=projection.get('source_offset_cp',0)
        indexed={(m['start_cp'],m['end_cp']):m for m in mentions}
        for choice in choices:
            a,b=choice['start_cp']-offset,choice['end_cp']-offset
            ref='confirmed:'+digest(choice)
            indexed[a,b]={'id':ref,'source':choice['source'],'start_cp':a,'end_cp':b,
                          'targets':[choice['target']],'form_refs':[ref],'rule_hashes':[digest(choice)]}
        mentions=[indexed[pos] for pos in sorted(indexed)]
    targets={t for m in mentions for t in m['targets']}
    pattern='|'.join(re.escape(t) for t in sorted(targets,key=lambda t:(-len(t),t)))
    hits=[{'start_cp':m.start(),'end_cp':m.end(),'text':m.group()} for m in re.finditer(pattern,text)] if pattern else []
    expected=Counter(m['targets'][0] for m in mentions if len(m['targets'])==1)
    actual=Counter(m['text'] for m in hits)
    unassigned=Counter()
    if choices and source_text is not None:
        covered={(m['start_cp'],m['end_cp']) for m in mentions}
        for spelling in {c['source'] for c in choices}:
            free=sum(m.span() not in covered for m in re.finditer(re.escape(spelling),source_text))
            for name in {c['target'] for c in choices if c['source']==spelling}:unassigned[name]+=free
    ambiguous=any(len(m['targets'])!=1 for m in mentions)
    missing={t:{'expected':n,'observed':actual[t]} for t,n in expected.items() if actual[t]<n}
    extra={t:{'expected':expected[t],'observed':n} for t,n in actual.items() if n>expected[t]+unassigned[t]}
    ordered=not ambiguous and [m['targets'][0] for m in mentions]==[h['text'] for h in hits]
    state='no_applicable_forms' if not mentions else 'ambiguous_rules' if ambiguous else 'needs_alignment' if missing or extra or not ordered else 'surface_sequence_matches'
    if any(unassigned.values()) and not (ambiguous or missing or extra):
        observed=iter(h['text'] for h in hits)
        if all(m['targets'][0] in observed for m in mentions):state='partial_surface_coverage'
    # A matching bag or sequence of names cannot certify two different people
    # in one sentence. Keep the lexical result, require a scoped alignment.
    ambiguous_people={m['source'] for m in mentions
                      if len({forms[f]['entity_ref'] for f in m['form_refs'] if f in forms})>1}
    needs_position=list(ambiguous_people)
    if source_text is not None:
        for c in choices:
            word=c['source']
            a,b=c['start_cp']-offset,c['end_cp']-offset
            if not 0<=a<b<=len(source_text) or source_text[a:b]!=word:
                needs_position.append(word)
                continue
            left=re.split(r'[。！？!?\r\n]',source_text[:a])[-1]
            right=re.split(r'[。！？!?\r\n]',source_text[b:],1)[0]
            if word in left or word in right:
                same=[m for m in mentions if m['source']==word and a-len(left)<=m['start_cp']<b+len(right)]
                if len(same)<(left+word+right).count(word) or any(m['targets']!=[c['target']] for m in same):
                    needs_position.append(word)
    position={'position_review':sorted(set(needs_position))} if needs_position else {}
    if ambiguous_people:position['ambiguous_people']=sorted(ambiguous_people)
    view={**position,'version':'name_alignment.v1','unit_id':unit_id,'target_hash':digest(text),'state':state,
            'mentions':mentions,'target_mentions':hits,'missing':missing,'extra':extra,
            'order_candidates':[{'mention_id':m['id'],'target_start_cp':h['start_cp'],'target_end_cp':h['end_cp']} for m,h in zip(mentions,hits)] if ordered else [],
            'instruction':'僅為字面覆蓋與順序線索，不證明人物、說話人或語意正確。次數／順序不同可能是省略或重組，須對照原文逐次確認；不可盲目替換。'}

    if scope is not None and not needs_position:
        from scoped_names import compare
        return compare(view,source_text,text,scope)
    return view

def findings(alignment):
    if 'scoped_findings' in alignment:return alignment['scoped_findings']
    verify=set(alignment.get('position_review',[]))
    if alignment['state']!='needs_alignment' and not verify:return []
    result=[]
    for source in dict.fromkeys(m['source'] for m in alignment['mentions']):
        mentions=[m for m in alignment['mentions'] if m['source']==source]
        targets=sorted({t for m in mentions for t in m['targets']})
        reasons=[]
        if alignment.get('invalid_boundaries'):reasons.append('原譯段落標記不符，無法確認稱呼位置')
        elif source in alignment.get('ambiguous_people',[]):reasons.append('同形稱呼涉及不同人物，須核對稱呼對象')
        elif source in verify:reasons.append('同句有同形稱呼，須核對人工指定的位置與稱呼對象')
        elif alignment['state']!='needs_alignment':continue
        if any(t in alignment['missing'] for t in targets):reasons.append('核准稱呼的譯文出現次數不足')
        if any(t in alignment['extra'] for t in targets):reasons.append('核准稱呼的譯文出現次數較多')
        if not reasons and not alignment['missing'] and not alignment['extra']:reasons.append('人物稱呼出現順序不同')
        if not reasons:continue
        result.append({'source':source,'targets':targets,'reason':'；'.join(reasons)+'，需逐次對照原文確認，不能以至少出現一次視為通過',
                       'kind':'name_alignment','target_hash':alignment['target_hash'],
                       'mentions':mentions,'target_mentions':[h for h in alignment['target_mentions'] if h['text'] in targets],
                       'alignment_state':'needs_alignment'})
    return result
