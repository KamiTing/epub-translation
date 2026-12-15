"""Partial work on an original paragraph inside a grouped editing unit.

Keep exact partial outputs as receipts, never use source text as filler. Only
publish a revision once every part has text and the host format validates.
"""
import json
import time

import epub
import segmentation
from store import Conflict, dumps


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS paragraph_drafts(
        unit TEXT NOT NULL REFERENCES units(id) ON DELETE CASCADE, block TEXT NOT NULL,
        source TEXT NOT NULL, version INTEGER NOT NULL, text TEXT NOT NULL,
        request TEXT NOT NULL REFERENCES requests(id), created REAL NOT NULL,
        PRIMARY KEY(unit,block,request))""")
    db.execute('CREATE INDEX IF NOT EXISTS paragraph_draft_unit ON paragraph_drafts(unit,version,created)')


def block_id(part):
    return part.get('block_id',part['id'])


def current(store,u):
    if u['selected'] or not u.get('parts'):
        return {}
    rows=store.db.execute("""SELECT block,text,request FROM paragraph_drafts
        WHERE unit=? AND version=? AND source=? ORDER BY created,rowid""",
        (u['id'],u['version'],u['source_sha256']))
    return {r[0]:(r[1],r[2]) for r in rows}


def usable(store,u,mode,run=None):
    rows=current(store,u)
    if mode=='retranslate' and rows:
        jobs={r[0] for r in store.db.execute("""SELECT r.id FROM requests r JOIN jobs j ON j.id=r.job
          WHERE r.unit=? AND r.receipt IS NOT NULL AND json_extract(j.config,'$._pipeline_id')=?""",(u['id'],run))}
        rows={k:v for k,v in rows.items() if v[1] in jobs}
    return rows


def plan(store,ids,scope,mode,run=None):
    pieces=scope.get('pieces',{})
    result={}
    for key in ids:
        if key not in pieces and not store.db.execute(
                'SELECT 1 FROM paragraph_drafts WHERE unit=? LIMIT 1',(key,)).fetchone():
            continue
        u=store.unit(key)
        if not u.get('parts'):
            if key in pieces:
                raise Conflict('工作區塊已改變，請重新選取')
            continue
        blocks=[block_id(p) for p in u['parts']]
        wanted=pieces.get(key,blocks)
        if not wanted or not set(wanted)<=set(blocks):
            raise Conflict('原文段落已改變，請重新選取')
        saved=usable(store,u,mode,run)
        if key in pieces or saved:
            remaining=[k for k in blocks if k in wanted and k not in saved]
            if not remaining and not u['selected'] and len(saved)==len(blocks):
                raise Conflict('本區塊已有合併候選，請先確認選稿')
            result[key]=remaining
    return result


def project(u,block_ids):
    if not isinstance(block_ids,list) or not block_ids or not u.get('parts'):
        raise Conflict('請重新選取段落')
    parts=[p for p in u['parts'] if block_id(p) in block_ids]
    if [block_id(p) for p in parts]!=block_ids:
        raise Conflict('段落順序或原書位置已變更')
    # Keep original inline tokens. Only add separators BETWEEN the chosen parts.
    boundaries=u['boundaries'][:len(parts)-1]
    view=dict(u,_selected_blocks=block_ids,parts=parts,part_count=len(parts),boundaries=boundaries,
              mapping={k:v for p in parts for k,v in p['mapping'].items()})
    view['mapping'].update({k:'<br/>' for k in boundaries})
    view['source_text']=segmentation.join_parts(view,[p['source_text'] for p in parts])
    view['source_sha256']=epub.digest(view['source_text'].encode())
    if len(parts)==1:
        view.pop('parts')
        view.pop('boundaries')
        view['tag']=parts[0].get('tag','p')
    return view


def snapshot(store,u,block_ids,config,terms):
    """Strict closed input. No adjacent paragraph, other draft or quote grant."""
    from understanding import plain
    import draft_signals,format_guard,finalization,term_forms
    finalization.guard_model_edit(store,u)
    if u['locked'] or store.db.execute('SELECT 1 FROM workspace_drafts WHERE unit=?',(u['id'],)).fetchone():
        raise Conflict('這個區塊已鎖定或有未儲存編輯')
    view=project(u,block_ids)
    text=plain(view)
    filtered=[t for t in terms if t['kind']!='記憶' and any(s and s in text for s in term_forms.sources(t))]
    basis=dict(source=u['source_sha256'],version=u['version'],selected=u['selected'],blocks=block_ids)
    snap=dict(source_language=config['language'],target_language='zh-TW',task='translate',unit_id=u['id'],
              source_revision=u['book'],source_sha256=view['source_sha256'],source_text=view['source_text'],
              terms=filtered,book_guidance=[t for t in terms if t['kind']=='記憶'],current_translation=None,previous_source='',
              _paragraph_scope=basis,format_contract=format_guard.contract(view))
    if view.get('parts'):
        snap['segmentation']=dict(kind='translation_context',source_blocks=len(block_ids),
             boundary_tokens=view['boundaries'],instruction='只翻譯指定段落，依序保留段落之間的換行標記。')
    if config.get('backend')!='convert':
        import hierarchy_context,person_context,reference_delivery
        person_context.attach(store,u['book'],snap,'translate')
        reference_delivery.attach(store,view,config,terms,snap)
        hierarchy_context.attach(store,u['book'],snap,'translate',config,[u['chapter']])
        snap.update(draft_signals_requested=True,output_contract=draft_signals.CONTRACT)
    return snap


def verified(u,snapshot):
    spec=snapshot['_paragraph_scope']
    if u['locked'] or (u['version'],u['source_sha256'],u['selected'])!=(spec['version'],spec['source'],spec['selected']):
        raise Conflict('局部翻譯基準已變更')
    view=project(u,spec['blocks'])
    if view['source_sha256']!=snapshot['source_sha256'] or view['source_text']!=snapshot['source_text']:
        raise Conflict('局部原文或順序已改變')
    return view


def assemble(store,u,snapshot,text,request):
    """In the same transaction as the receipt. Validate *before* any write."""
    view=verified(u,snapshot)
    if store.db.execute('SELECT 1 FROM workspace_drafts WHERE unit=?',(u['id'],)).fetchone():
        raise Conflict('區塊含有尚未儲存的編輯')
    epub.validate_text(view,text)
    parts=segmentation.split_parts(view,text)
    saved={k:v[0] for k,v in current(store,u).items()}
    if u['selected']:
        old=store.db.execute('SELECT text FROM revisions WHERE id=? AND unit=?',(u['selected'],u['id'])).fetchone()
        if not old:
            raise Conflict('無法確認原選稿')
        epub.validate_text(u,old[0])
        saved={block_id(p):v for p,v in zip(u['parts'],segmentation.split_parts(u,old[0]),strict=True)}
    for k,value in zip(snapshot['_paragraph_scope']['blocks'],parts,strict=True):
        store.db.execute('INSERT INTO paragraph_drafts VALUES(?,?,?,?,?,?,?)',
                         (u['id'],k,u['source_sha256'],u['version'],value,request,time.time()))
        saved[k]=value
    if not all(block_id(p) in saved for p in u['parts']):
        return None
    combined=segmentation.join_parts(u,[saved[block_id(p)] for p in u['parts']])
    epub.validate_text(u,combined)
    return combined
