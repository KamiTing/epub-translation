"""Narrow event lookup over the existing pinned, authorized chapter catalog."""
from knowledge_route import size
from review_context import digest
from store import Conflict
import re

VERSION='events.v1'
PREFIX='@event:'
GUIDE=('MCP 用 epub_review_memory，API 用 {"need_memory":{"query":"…","offset":0}}。'
       '可查精確原表記，或 @event:人名|物品或事件詞|時期（後兩欄可空，時期可填 #章次，從 1 起算）。'
       '事件清單每頁可獨立選擇，只是索引。用選中項的 @proof: 識別碼從 0 開始，依 next_offset 讀齊證據。'
       '查無結果不能作反證。')


def _short(text,n=36):
    text=' '.join(str(text or '').split())
    return text if len(text)<=n else text[:n-1]+'…'


def details(packet):
    """Cues come from the main assertion, not another person's identity proof."""
    facts=packet.get('facts') or {}
    if facts and 'entity_dependencies' not in facts:
        return
    ev={r['id']:r['quote'] for r in facts.get('evidence',[])}
    claims=[r for r in facts.get('claims',[]) if r['kind'] not in ('identity','same_person')]
    for row in claims:
        quotes=[ev[k] for k in row['evidence_refs']]
        yield row['statement'],row.get('object',''),quotes,row.get('certainty','')
    if not claims:
        for edge in packet['graph'].get('relations',[]):
            yield edge.get('relation',edge.get('predicate','')),'',[edge.get('evidence',{}).get('quote','')],edge.get('certainty','')


def summary(packet,query,number):
    people=packet['graph']['entities']
    row=dict(query=query,chapter=packet['chapter'],bytes=size(packet),
             people=[_short(e['canonical_source']) for e in people][:2])
    main=list(details(packet))
    if main:
        action,obj,hints,certainty=main[0]
        row.update(event=number,action=_short(action),cue=_short(next(iter(hints),'')),
                   status='多項主張，須合讀' if len(main)>1 else _short(certainty or packet.get('status'),18))
        if obj and not any(p['id']==obj for p in people):
            row['object']=_short(obj,24)
    return row


def directory_chapters(coverage):
    # An offered event exposes actual information even if its proof is never opened.
    if not coverage or coverage.get('event_lookup')!=VERSION:
        return set()
    return {card['chapter'] for card in coverage.get('proof_queries',[])}


def scope(request,snapshot):
    return digest([request,{k:snapshot.get(k) for k in (
        '_book','_memory_catalog','analysis_window','_analysis_fragment','window_scope',
        'check_stage','resolution_phase','mode','task','machine_context_coverage')}])


def parse(query):
    parts=[s.strip() for s in query[len(PREFIX):].split('|')]
    if not parts[0] or len(parts)>3 or any(len(s)>96 for s in parts):
        raise ValueError('事件查詢請用 @event:人名|事件詞|時期')
    person,keyword,period=(parts+['',''])[:3]
    if period.startswith('#') and not re.fullmatch(r'#[1-9][0-9]{0,7}',period):
        raise ValueError('請按目錄位置輸入，#1 代表目錄第一項')
    return person,keyword,period


def find(store,memories,query):
    from memory_context import relevant_view,ranked_groups
    person,keyword,period=parse(query)
    matches=[]
    for item in memories:
        if period.startswith('#') and item['chapter']!=int(period[1:])-1:
            continue
        graph=item['graph']
        forms={p.get('canonical_source') for p in graph.get('entities',[])}
        forms.update(a.get('source') for a in graph.get('aliases',[]))
        if person not in forms:
            continue
        view=relevant_view(store,item,person)
        if item.get('facts') and 'entity_dependencies' not in view.get('facts',{}):
            # Historical data without a provable closure retain exact-name lookup only.
            continue
        # No query-supplied strings can expand the set of people.
        for *_,key,proof in ranked_groups([view],person):
            names={e['canonical_source'] for e in proof['graph']['entities']}
            names.update(a['source'] for a in proof['graph'].get('aliases',[]))
            if person not in names:
                continue
            if any(all(not term or any(term in field for field in (action,obj,*quotes))
                       for term in (keyword,'' if period.startswith('#') else period))
                   for action,obj,quotes,_ in details(proof)):
                matches.append((item,key,proof))
    return sorted(matches,key=lambda hit:(hit[0]['chapter'],hit[1]))


def ticket(binding,query,key):
    return '@proof:'+digest([binding,query,key])


def offered(store,request,snapshot,memories,handle):
    binding=scope(request,snapshot)
    row=store.db.execute('SELECT query,proof FROM memory_event_offers WHERE request=? AND scope=? AND handle=?',
                         (request,binding,handle)).fetchone()
    if not row or handle!=ticket(binding,*row):
        raise Conflict('這個證據識別碼不屬於目前視窗，或摘要尚未送達')
    for item,key,packet in find(store,memories,row[0]):
        if key==row[1]:
            return [item],[packet]
    raise Conflict('事件證據或版本已變更')
