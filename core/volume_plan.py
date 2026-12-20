"""Editorial volumes over stable source sections. No model dispatch or translation writes."""
import hashlib
import time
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
    db.execute("""CREATE TABLE IF NOT EXISTS layout_bindings(
        book TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
        version INTEGER NOT NULL, content_version INTEGER NOT NULL, PRIMARY KEY(book,version))""")
    db.execute("""CREATE TABLE IF NOT EXISTS volume_edits(
        book TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE, revision INTEGER NOT NULL,
        previous TEXT NOT NULL, moved TEXT NOT NULL, created REAL NOT NULL,
        PRIMARY KEY(book,revision))""")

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
    if len(snap['draft_chapters'])!=1 or snap.get('_reused_units') or snap.get('_limited_scope'):
        return
    row=store.db.execute('SELECT chapters FROM books WHERE id=?',(bid,)).fetchone()
    chapters=json.loads(row[0]) if row else []
    chapter=snap['draft_chapters'][0]['chapter']
    if source_plan(chapters)[1] and any(c['id']==chapter and c.get('role','body')=='body' for c in chapters):
        snap['output_contract']+=INSTRUCTION
        snap['_volume_signal']=True

def capture(snapshot,raw,facts):
    if not snapshot.get('_volume_signal') or snapshot.get('_reused_units') or snapshot.get('_limited_scope') or not isinstance(raw,dict):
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
      WHERE c.stage='done' AND (c.state='completed' OR (
          json_extract(c.result,'$.products.version')='chapter_products.v1'
          AND json_extract(c.result,'$.products.review')=c.review
          AND json_extract(c.result,'$.products.graph_pending')=0 AND c.error IS NULL))
        AND json_type(f.data,'$.volume_signal')='object'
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
        import fact_memory
        verified=fact_memory.active(store,review)
        refs={s['id']:s['text'] for s in verified['summary_sentences'] if s['chapter']==chapter}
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

def valid(order,starts):
    positions={key:i for i,key in enumerate(order)}
    idx=[positions.get(s['at'],-1) for s in starts]
    return bool(idx and idx[0]==0 and idx==sorted(set(idx)) and len(positions)==len(order))


def _digest(value):
    return hashlib.sha256(dumps(value).encode()).hexdigest()


def _stored(store,book):
    saved=store.db.execute('SELECT revision,starts FROM volume_plans WHERE book=?',(book,)).fetchone()
    return (saved[0],json.loads(saved[1])) if saved else (0,[])


def binding_version(store,book):
    """Keep the last pre-v9 version. Subsequent changes are checked per anchor."""
    row=store.db.execute('SELECT min(revision) FROM volume_edits WHERE book=?',(book,)).fetchone()
    return row[0]-1 if row[0] is not None else _stored(store,book)[0]


def changed_sections(store,book,since):
    rows=store.db.execute('SELECT moved FROM volume_edits WHERE book=? AND revision>?',(book,since))
    return {x for row in rows for x in json.loads(row[0])}


def _expanded(chapters,source,bid,saved):
    if not saved:
        return expand(chapters,source,bid)
    if isinstance(saved,list):   # 0.27 and earlier
        if not valid([anchor(c) for c in chapters],saved):
            raise Conflict('原本卷首已經變更')
        return expand(chapters,saved,bid)
    index={anchor(c):c['id'] for c in chapters}
    combined=[k for v in saved['groups'] for k in v['sections']]
    if len(combined)!=len(chapters) or set(combined)!=set(index):
        raise Conflict('來源章節已經變更，無法還原原本分卷')
    return [dict(id=v['id'],at=v['sections'][0],title=v['title'],
                 chapters=[index[k] for k in v['sections']]) for v in saved['groups']]


def _info(store,bid,include_signals,chapters,strict=False):
    if chapters is None:
        row=store.db.execute('SELECT chapters FROM books WHERE id=?',(bid,)).fetchone()
        if not row:
            raise ValueError('找不到作品')
        chapters=json.loads(row[0])
    source,web=source_plan(chapters)
    revision,saved=_stored(store,bid)
    ordered=[anchor(c) for c in chapters]
    stale=False
    try:
        volumes=_expanded(chapters,source,bid,saved)
    except Conflict:
        if strict:raise
        volumes=expand(chapters,source,bid)
        stale=True
    if not include_signals:
        return volumes
    evidence=signals(store,bid) if web else {}
    cuts=candidates(chapters,evidence,volumes)
    previous=store.db.execute('SELECT previous FROM volume_edits WHERE book=? AND revision=?',(bid,revision)).fetchone()
    token=_digest([bid,revision,ordered,source,cuts])
    return dict(book=bid,revision=token,web=web,stale=stale,custom=bool(saved and not stale),
                volumes=volumes,anchors=ordered,signals=len(evidence),suggestions=cuts,
                can_undo=bool(previous),layout_revision=revision)


def view(store,bid,*,include_signals=True,chapters=None,strict=False):
    return _info(store,bid,include_signals,chapters,strict)


def _groups(current,chapters,rows):
    order=current['anchors']
    if not isinstance(rows,list) or not 0<len(rows)<=len(order):
        raise ValueError('每卷至少要有一章')
    by_ch={c['id']:anchor(c) for c in chapters}
    existing={v['id'] for v in current['volumes']}
    seen=set()
    ids=set()
    groups=[]
    for row in rows:
        if not isinstance(row,dict) or set(row) not in ({'title','chapters'},{'id','title','chapters'}):
            raise ValueError('分卷資料不完整')
        text,items=row['title'],row['chapters']
        if not isinstance(text,str) or not 1<=len(text.strip())<=160 or any(ord(c)<32 for c in text):
            raise ValueError('請填寫 1～160 字的單行卷名')
        if not isinstance(items,list) or not items or any(type(x) is not int or x not in by_ch for x in items):
            raise ValueError('卷內有無效章節')
        if seen.intersection(items) or len(set(items))!=len(items):
            raise ValueError('同一章節不能放入多卷')
        seen.update(items)
        # A title is never an identity. A move changes membership only, not
        # the canonical reading order or model disclosure boundaries.
        keys=[by_ch[n] for n in sorted(items)]
        vid=row.get('id')
        if vid is None:
            vid='vol_'+_digest([current['book'],current['layout_revision'],keys])[:24]
        elif not isinstance(vid,str) or vid not in existing:
            raise ValueError('卷次不屬於目前作品')
        if vid in ids:
            raise ValueError('卷次重複')
        ids.add(vid)
        groups.append(dict(id=vid,title=text.strip(),sections=keys))
    if seen!=set(by_ch):
        raise ValueError('還有章節沒有指定卷次')
    return {'groups':groups}


def _proposal(store,bid,current,chapters,body):
    opts=set(body)-{'revision','preview_revision'}
    if opts=={'restore'} and body['restore'] is True:
        row=store.db.execute('SELECT previous FROM volume_edits WHERE book=? AND revision=?',
                             (bid,current['layout_revision'])).fetchone()
        if not row:
            raise Conflict('沒有可還原的分卷')
        return json.loads(row[0])
    if opts=={'volumes'}:
        return _groups(current,chapters,body['volumes'])
    if opts!={'starts'}:
        raise ValueError('缺少分卷內容')
    starts=body['starts']
    if starts is None:
        return []
    if not isinstance(starts,list) or len(starts)>len(current['anchors']) or any(
        not isinstance(s,dict) or set(s)!={'at','title'} or not isinstance(s['at'],str)
        or not isinstance(s['title'],str) or not 1<=len(s['title'].strip())<=160 for s in starts
    ) or not valid(current['anchors'],starts):
        raise ValueError('請從第一章開始，依序設定各卷起點與卷名')
    old={v['at']:v['id'] for v in current['volumes']}
    return _groups(current,chapters,[dict(id=old.get(v['at']),title=v['title'],chapters=v['chapters'])
                                    for v in expand(chapters,starts,bid)])


def affected(data,chapters,sections,at=None):
    """A moved disclosure bound invalidates its grant. A move strictly
    inside a range requires reapproval only at the moved destination."""
    target=data['target']
    if 'first' in target:
        if not sections:
            return set()
        try:
            scope=chapters[chapters.index(target['first']):chapters.index(target['last'])+1]
        except ValueError:
            return set(sections)
        return sections.intersection(scope)
    end=data.get('until')
    bounds={target['section']}
    if end:
        bounds.add(end['section'])
    if bounds & sections:
        return sections & bounds
    if at:
        return {at} & sections
    lo=target['order'][0]
    hi=end['order'][0]+1 if end else len(chapters)
    return sections.intersection(chapters[lo:hi])


def _impact(store,bid,current,chapters,proposed):
    volumes=_expanded(chapters,source_plan(chapters)[0],bid,proposed)
    old={n:v for v in current['volumes'] for n in v['chapters']}
    new={n:v for v in volumes for n in v['chapters']}
    changes=[dict(chapter=n,title=c['title'],section=anchor(c),before=old[n]['title'],after=new[n]['title'])
             for c in chapters for n in [c['id']] if old[n]['id']!=new[n]['id']]
    moved={c['section'] for c in changes}
    rules=bindings=0
    if moved:
        for r in store.db.execute("""SELECT r.id,r.data,(SELECT count(*) FROM current_series_bindings b
              WHERE b.book=r.book AND b.rule=r.id AND b.rule_revision=r.revision AND b.active=1)
              FROM series_source_rules r WHERE r.book=? AND r.active=1 AND NOT EXISTS
              (SELECT 1 FROM series_source_rules n WHERE n.series=r.series AND n.id=r.id AND n.revision>r.revision)""",(bid,)):
            if affected(json.loads(r[1]),current['anchors'],moved):
                rules+=1
                bindings+=r[2]
    import hierarchy_context
    notes=hierarchy_context.latest(store,bid)
    note_count=sum(len(hierarchy_context.active_sections(store,n)&moved) for n in notes.values())
    return dict(volumes=volumes,changes=changes,rules=rules,bindings=bindings,notes=note_count,
                preview_revision=_digest([current['revision'],volumes,rules,bindings,note_count]))


def change(store,bid,body,*,commit=False):
    with store.atomic_write():
        current=view(store,bid)
        if body.get('revision')!=current['revision']:
            raise Conflict('章節或建議已更新，請重開分卷預覽')
        chapters=json.loads(store.db.execute('SELECT chapters FROM books WHERE id=?',(bid,)).fetchone()[0])
        proposed=_proposal(store,bid,current,chapters,body)
        impact=_impact(store,bid,current,chapters,proposed)
        if not commit:
            return impact
        if ('starts' not in body or 'preview_revision' in body) and body.get('preview_revision')!=impact['preview_revision']:
            raise Conflict('分卷內容或授權已變更，請重新預覽')
        # Never change a live model's grants mid-flight. A name has no
        # model-visible effect. Paused runs retain their original unit IDs.
        if impact['changes'] and (store.db.execute(
            "SELECT 1 FROM jobs WHERE book=? AND state IN ('running','queued','paused')",(bid,)).fetchone()
            or store.db.execute("SELECT 1 FROM book_pipelines WHERE book=? AND state IN ('running','pausing')",(bid,)).fetchone()):
            raise Conflict('請先暫停翻譯並等待目前工作結束，再變更章節歸屬')
        revision,previous=_stored(store,bid)
        if proposed==previous:
            return current
        moved=[c['section'] for c in impact['changes']]
        store.db.execute("INSERT INTO volume_edits VALUES(?,?,?,?,?)",
                         (bid,revision+1,dumps(previous),dumps(moved),time.time()))
        store.db.execute("""INSERT INTO volume_plans VALUES(?,1,?)
            ON CONFLICT(book) DO UPDATE SET revision=revision+1,starts=excluded.starts""",(bid,dumps(proposed)))
        store.event('volume.edited',dict(book=bid,revision=revision+1,moved=moved))
        return view(store,bid)


def save(store,bid,body):
    return change(store,bid,body,commit=True)
