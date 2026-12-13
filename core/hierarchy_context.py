"""Host-only boundaries and opt-in volume guidance. Text never grants access."""
import json
import time

import context_access
import reference_delivery
import volume_plan
from store import Conflict, dumps


STAGES={
    'translate':('本段原文、已核准的稱呼與適用譯例、可見前情','所選段落的初稿或候選'),
    'understand':('本次初稿與原文、相鄰唯讀內容、核准譯例及可回查的較早記憶','範圍內的修稿候選、章節摘要與人物證據'),
    'audit':('本次候選、原文、差異與判定所需證據','待審項目的判定與理由'),
    'recheck':('實際準備採用的版本、原文與待複查證據','這一版的複查判定，不直接改稿'),
}


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS volume_guidance(
        book TEXT REFERENCES books(id), volume TEXT, revision INTEGER NOT NULL,
        starts TEXT NOT NULL, sections TEXT NOT NULL, layout INTEGER NOT NULL,
        note TEXT NOT NULL, remote INTEGER NOT NULL, created REAL NOT NULL,
        PRIMARY KEY(book,volume,revision))""")


def latest(store,book):
    return {r['volume']:dict(r) for r in store.db.execute("""SELECT g.* FROM volume_guidance g
        WHERE book=? AND revision=(SELECT max(revision) FROM volume_guidance h
        WHERE h.book=g.book AND h.volume=g.volume)""",(book,))}


def active_sections(store,row):
    return set(json.loads(row['sections']))-volume_plan.changed_sections(store,row['book'],row['layout'])


def listing(store,book):
    with store.lock:
        plan=volume_plan.view(store,book)
        notes=latest(store,book)
        items=[]
        for v in plan['volumes']:
            row=notes.get(v['id'])
            items.append(dict(volume=v['id'],text=row['note'] if row else '',revision=row['revision'] if row else 0,
                              start=row['starts'] if row else v['at'],remote=bool(row and row['remote']),
                              applies=sorted(active_sections(store,row)) if row else []))
        return dict(revision=plan['revision'],items=items)


def save(store,book,body):
    if set(body)!={'volume','layout','revision','start','text','remote'}:
        raise ValueError('卷內設定欄位不符')
    text=body['text']
    if (not isinstance(text,str) or len(text)>800 or type(body['remote']) is not bool
            or type(body['revision']) is not int):
        raise ValueError('請填寫 800 字以內的卷內設定')
    with store.atomic_write():
        plan=volume_plan.view(store,book)
        v=next((v for v in plan['volumes'] if v['id']==body['volume']),None)
        if not v or body['layout']!=plan['revision'] or plan['stale']:
            raise Conflict('分卷已更新，請先核對目錄')
        old=latest(store,book).get(v['id'])
        if (old['revision'] if old else 0)!=body['revision']:
            raise Conflict('卷內設定已更新')
        keys=[plan['anchors'][n] for n in v['chapters']]
        start=body['start']
        if start not in keys:
            raise ValueError('請在本卷選擇生效章節')
        allowed=keys[keys.index(start):] if text.strip() else []
        store.db.execute('INSERT INTO volume_guidance VALUES(?,?,?,?,?,?,?,?,?)',
            (book,v['id'],body['revision']+1,start,dumps(allowed),plan['layout_revision'],
             text.strip(),int(body['remote']),time.time()))
        store.event('volume.guidance',dict(book=book,volume=v['id'],revision=body['revision']+1))
        return listing(store,book)


def resolve(store,book,targets,remote):
    if not targets:
        return None
    notes=latest(store,book)
    if not notes:
        return None
    meta=json.loads(store.db.execute('SELECT chapters FROM books WHERE id=?',(book,)).fetchone()[0])
    volumes=volume_plan.view(store,book,include_signals=False,chapters=meta)
    group=next((v for v in volumes if set(targets)<=set(v['chapters'])),None)
    row=notes.get(group['id']) if group else None
    if not row or not row['note'] or (remote and not row['remote']):
        return None
    keys={volume_plan.anchor(meta[n]) for n in targets}
    if not keys<=active_sections(store,row):
        return None
    return dict(volume=group['id'],revision=row['revision'],remote=remote,
                chapters=sorted(set(targets)),note=row['note'])


def describe(store,book,chapter,stage,config):
    access=context_access.scope(store,book,[chapter])
    note=resolve(store,book,[chapter],reference_delivery.is_remote(config)) if config.get('backend')!='convert' else None
    rule=STAGES.get(stage,('指定疑點及原文證據','待核對的局部修正'))
    return dict(read=rule[0],write=rule[1],volume_note=note['note'] if note else None,
                prior_chapters=access['before']-len(access['excluded']))


def attach(store,book,snapshot,stage,config,targets=None):
    """Pin the actual grant, not an entire tree or a display revision."""
    snapshot.pop('_volume_grant',None)
    if 'book_guidance' in snapshot:
        snapshot['book_guidance']=[r for r in snapshot['book_guidance']
                                   if not isinstance(r,dict) or r.get('scope')!='volume']
    if config.get('backend')=='convert':
        return
    targets=targets if targets is not None else context_access.chapters(snapshot)
    if not targets:
        return
    remote=(reference_delivery.review_destination(store,book,config) if stage=='understand'
            else reference_delivery.is_remote(config))
    note=resolve(store,book,targets,remote)
    if note:
        snapshot['_volume_grant']=dict(note,book=book,stage=stage)
        snapshot.setdefault('book_guidance',[]).append(dict(scope='volume',kind='記憶',note=note['note']))


def verify(store,snapshot,config=None):
    grant=snapshot.get('_volume_grant')
    if not grant:
        return
    if context_access.chapters(snapshot) and not set(context_access.chapters(snapshot))<=set(grant['chapters']):
        raise Conflict('卷內設定不能用於其他章節')
    if config and reference_delivery.is_remote(config) and not grant['remote']:
        raise Conflict('本機限定的卷內設定不可交給遠端模型')
    item=resolve(store,grant['book'],grant['chapters'],grant['remote'])
    if not item or any(grant.get(k)!=v for k,v in item.items()):
        raise Conflict('卷內設定或適用章節已更新，未使用舊內容')


def visible_background(meta,targets,volumes):
    """Editorial moves may narrow the reading boundary, never advance it."""
    order={n:i for i,v in enumerate(volumes) for n in v['chapters']}
    end=min(order[n] for n in targets)
    return {c['id'] for c in meta[:min(targets)] if order[c['id']]>end}
