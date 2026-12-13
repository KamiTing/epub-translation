"""Editorial volumes over stable source sections. No model dispatch or translation writes."""
import hashlib
import json
import re
import unicodedata
from store import Conflict, dumps

VOLUME = re.compile(r'^(?:第?\s*[0-9零〇一二三四五六七八九十百兩]+\s*[巻卷捲]|(?:vol(?:ume)?\.?|巻)\s*\d+|短篇集?|短編集?|外[傳传])(?:$|[\s　:：、／-])',re.I)
INSTRUCTION = """
僅整章理解或全部分窗最終整合，可附頂層 volume_signal={"opening":"new_arc|continues|unknown","ending":"arc_closed|cliffhanger|ongoing|unknown","opening_ref":"本章開頭摘要句ID","ending_ref":"本章結尾摘要句ID"}。每欄選一值。依原文判斷主要事件是否收束、開頭是否另起主線；換場、換視角、暫歇都不足以判定。懸念未解選 cliffhanger。缺乏依據選 unknown，對應 ID 留空。只引用本章既有 summary_sentences.id，不猜出版卷次，不為分卷新增主張或呼叫工具。"""

def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS volume_plans(
        book TEXT PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE,
        revision INTEGER NOT NULL, starts TEXT NOT NULL)""")

def anchor(ch):
    return ch.get('source_section') or 'chapter:'+str(ch['id'])

def source_plan(chapters):
    if not chapters:
        return [],False
    starts=[]
    previous=None
    for ch in chapters:
        label=next((p.strip() for p in (ch.get('parents') or []) if isinstance(p,str) and VOLUME.match(unicodedata.normalize('NFKC',p.strip()))),None)
        if label and label!=previous:
            starts.append({'at':anchor(ch if starts else chapters[0]),'title':label})
            previous=label
    if starts:
        return starts,False
    # A navigation arc and an edition volume have different meanings.
    body=[c for c in chapters if c.get('role','body')=='body']
    published=any(c.get('role')=='publication' for c in chapters)
    web=not published and (len(body)>=20 or (any(c.get('parents') for c in body) and len(body)>=8))
    return [{'at':anchor(chapters[0]),'title':'未分卷' if web else '全卷'}],web

def enable(store,bid,snap):
    if len(snap['draft_chapters'])!=1 or snap.get('_reused_units'):
        return
    row=store.db.execute('SELECT chapters FROM books WHERE id=?',(bid,)).fetchone()
    chapters=json.loads(row[0]) if row else []
    chapter=snap['draft_chapters'][0]['chapter']
    if source_plan(chapters)[1] and any(c['id']==chapter and c.get('role','body')=='body' for c in chapters):
        snap['output_contract']+=INSTRUCTION
        snap['_volume_signal']=True

def capture(snapshot,raw,facts):
    if not snapshot.get('_volume_signal') or snapshot.get('_reused_units') or not isinstance(raw,dict):
        return
    window=snapshot.get('analysis_window')
    if window and (window.get('version')!='analysis_synthesis.v1' or not window.get('final',True)):
        return
    chapter=snapshot['draft_chapters'][0]['chapter']
    allowed={s['id'] for s in facts['summary_sentences'] if s['chapter']==chapter and s['claim_refs']}
    signal={}
    for key,options in [('opening',('new_arc','continues')),('ending',('arc_closed','cliffhanger','ongoing'))]:
        ref=raw.get(key+'_ref')
        if raw.get(key) in options and isinstance(ref,str) and ref in allowed:
            signal[key]=raw[key]
            signal[key+'_ref']=ref
    if signal:
        facts['volume_signal']=signal

def signals(store,bid):
    db=store.db
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='fact_memories'").fetchone():
        return {}
    # Check the latest basis BEFORE accepting an older chapter's evidence.
    rows=db.execute("""
      WITH latest AS (SELECT max(rowid) AS rid FROM pipeline_memory WHERE book=? GROUP BY chapter)
      SELECT m.chapter, json_extract(f.data,'$.volume_signal'),f.active,c.review
      FROM latest JOIN pipeline_memory m ON m.rowid=latest.rid
      JOIN pipeline_chapters c ON c.run=m.run AND c.chapter=m.chapter
      JOIN fact_memories f ON f.review=c.review AND f.book=m.book
      WHERE c.stage='done' AND c.state='completed' AND json_type(f.data,'$.volume_signal')='object'
        AND json_array_length(m.basis)>0
        AND NOT EXISTS (SELECT 1 FROM json_each(m.basis) b LEFT JOIN units u ON u.id=json_extract(b.value,'$.id')
          WHERE u.book IS NOT m.book OR u.chapter IS NOT m.chapter OR u.version IS NOT json_extract(b.value,'$.version')
          OR u.selected IS NOT json_extract(b.value,'$.selected')
          OR json_extract(u.data,'$.source_sha256') IS NOT json_extract(b.value,'$.source_sha256'))
        AND json_array_length(m.basis)=(SELECT count(*) FROM units u WHERE u.book=m.book AND u.chapter=m.chapter
          AND NOT EXISTS (SELECT 1 FROM unit_groups g WHERE g.member=u.id))
    """,(bid,))
    results={}
    import reference_examples
    for chapter,raw,active,review in rows:
        if not reference_examples.current_review(store,bid,review):
            continue
        signal=json.loads(raw)
        refs={s['id']:s['text'] for s in json.loads(active) if s['chapter']==chapter}
        for key in ('opening','ending'):
            text=refs.get(signal.get(key+'_ref'))
            if text:
                results.setdefault(chapter,{})[key]=(signal[key],text)
    return results

def candidates(chapters,signals,starts):
    accepted={s['at'] for s in starts}
    cuts=[]
    for left,right in zip(chapters,chapters[1:]):
        if any(c.get('role','body')!='body' for c in (left,right)):
            continue
        end=signals.get(left['id'],{}).get('ending')
        begin=signals.get(right['id'],{}).get('opening')
        if not end or not begin or end[0]!='arc_closed' or begin[0]!='new_arc' or anchor(right) in accepted:
            continue
        cuts.append(dict(at=anchor(right),closing=end[1],opening=begin[1],
                         nav_change=left.get('parents')!=right.get('parents')))
    return cuts

def expand(chapters,starts,bid):
    labels={s['at']:s['title'] for s in starts}
    result=[]
    for c in chapters:
        at=anchor(c)
        if at in labels:
            result.append(dict(id='vol_'+hashlib.sha256(dumps([bid,at]).encode()).hexdigest()[:24],
                               title=labels[at],at=at,chapters=[]))
        result[-1]['chapters'].append(c['id'])
    return result

def view(store,bid,*,include_signals=True,chapters=None):
    if chapters is None:
        row=store.db.execute('SELECT chapters FROM books WHERE id=?',(bid,)).fetchone()
        if not row:
            raise ValueError('找不到作品')
        chapters=json.loads(row[0])
    source,web=source_plan(chapters)
    saved=store.db.execute('SELECT revision,starts FROM volume_plans WHERE book=?',(bid,)).fetchone()
    revision=saved[0] if saved else 0
    ordered=[anchor(c) for c in chapters]
    starts=json.loads(saved[1]) if saved else []
    stale=bool(starts and not valid(ordered,starts))
    if stale or not starts:
        starts=source
    volumes=expand(chapters,starts,bid)
    if not include_signals:
        return volumes
    evidence=signals(store,bid) if web else {}
    cuts=candidates(chapters,evidence,starts)
    token=hashlib.sha256(dumps([bid,revision,ordered,source,cuts]).encode()).hexdigest()
    return dict(book=bid,revision=token,web=web,stale=stale,custom=bool(saved and json.loads(saved[1]) and not stale),
                volumes=volumes,anchors=ordered,signals=len(evidence),suggestions=cuts)

def valid(order,starts):
    positions={key:i for i,key in enumerate(order)}
    idx=[positions.get(s['at'],-1) for s in starts]
    return bool(idx and idx[0]==0 and idx==sorted(set(idx)) and len(positions)==len(order))

def save(store,bid,body):
    with store.lock,store.db:
        current=view(store,bid)
        if body.get('revision')!=current['revision']:
            raise Conflict('章節或建議已更新，請重開分卷預覽')
        if 'starts' not in body:raise ValueError('缺少分卷內容')
        starts=body['starts']
        if starts is not None:
            if not isinstance(starts,list) or len(starts)>len(current['anchors']) or any(
                not isinstance(s,dict) or set(s)!={'at','title'} or not isinstance(s['at'],str)
                or not isinstance(s['title'],str) or not 1<=len(s['title'].strip())<=160 for s in starts
            ) or not valid(current['anchors'],starts):
                raise ValueError('請從第一章開始，依序設定各卷起點與卷名')
        store.db.execute("""INSERT INTO volume_plans VALUES(?,1,?)
            ON CONFLICT(book) DO UPDATE SET revision=revision+1,starts=excluded.starts""",(bid,dumps(starts or [])))
        return view(store,bid)
