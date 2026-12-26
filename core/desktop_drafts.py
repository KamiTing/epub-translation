"""Compare and resolve one stored item. The client never supplies replacement text."""
import audit_history
import desktop_snapshot
import drafts
import epub
from desktop_contract import Rejected, digest, fields


def plan(store, bid, spec):
    fields(spec, ('chapter','unit_id','selected','version','source_sha256',
                  'draft_version','item_id','item_version'))
    chapter, key = spec['chapter'], spec['unit_id']
    if type(chapter) is not int or chapter < 0 or not isinstance(key,str):
        raise ValueError('請指定要比較的章節與區塊')
    # An editor scope might be one paragraph. A recovered item always
    # represents the entire unit. Read its full, current protection state.
    page = desktop_snapshot.snapshot(store,bid,dict(chapter=chapter))
    card = next((u for u in page['units'] if u['id']==key),None)
    if not card or any(type(spec[k]) is not type(card[k]) or spec[k]!=card[k]
                       for k in ('selected','version','source_sha256','draft_version')):
        raise Rejected('stale_preview','現稿、來源或暫存已更新，請重新比較。')
    item = next((i for i in card.get('draft_items',[]) if i['id']==spec['item_id']),None)
    if not item or type(spec['item_version']) is not int or spec['item_version']!=item['version']:
        raise Rejected('stale_preview','指定的暫存或副本已更新，請重新比較。')
    comparison = drafts.comparison(store,key,item['id'])
    data = comparison.get('copy',comparison['data'])
    u = store.unit(key)
    selected = store.db.execute('SELECT text FROM revisions WHERE unit=? AND id=?',
                                (key,card['selected'])).fetchone()
    if card['selected'] is not None and not selected:
        raise Rejected('selection_changed','找不到原選稿，請先核對書稿。')
    current = selected[0] if selected else None
    text = data['text']
    blocked = card['draft_blocked']
    # Old drafts did not include all three origin fields. Their durable unit
    # binding still applies. An explicit conflict must never be ignored.
    origin = dict(unitId=key,bookId=bid,sourceHash=card['source_sha256'],grouped=bool(u.get('parts')))
    if any(k in data and (type(data[k]) is not type(v) or data[k]!=v) for k,v in origin.items()):
        blocked = 'source_changed'
    if type(data['version']) is not int or not 0 <= data['version'] <= card['version']:
        blocked = 'source_changed'
    adoption = blocked
    if not blocked:
        try:
            epub.validate_text(u,text)
        except ValueError:
            adoption = 'invalid_text'
        if current == text:
            adoption = 'same_text'
    view = dict(unit_id=key,item_id=item['id'],item_version=item['version'],
                base_version=data['version'],current=audit_history.visible(current) if selected else None,
                text=audit_history.visible(text),
                adopt_blocked=adoption,discard_blocked=blocked)
    # A hold followed by a release may leave selection and version untouched.
    decisions = store.rows("""SELECT id FROM human_decisions WHERE book=? AND issue IN (?,?,?)
        ORDER BY created DESC,rowid DESC LIMIT 1""",(bid,'attention:'+key,'unit:'+key,'reopen:'+key))
    view['preview_revision'] = digest([bid,spec,view,current,data,card['locked'],card['draft_items'],
                                       card['verification_basis'],decisions])
    return view, (text,comparison['recovery'])


def apply(store, bid, action, spec, revision):
    """Called under the desktop command writer, including its durable receipt."""
    view, (text,recovery) = plan(store,bid,spec)
    if view['preview_revision'] != revision:
        raise Rejected('stale_preview','選稿、草稿或保護狀態已改變，請重新比較。')
    adopt = action == 'adopt_draft'
    if view['adopt_blocked' if adopt else 'discard_blocked']:
        raise Rejected('action_blocked','此項目目前受保護或無法套用，請先核對草稿。','inspect')
    key = spec['unit_id']
    if adopt:
        store.edit(key,text,spec['version'],draft_version=spec['draft_version'],recovery=recovery)
    else:
        drafts.discard(store,key,dict(version=spec['draft_version'],recovery=recovery))
    now = store.unit(key)
    return dict(state='saved',action=action,preview_revision=revision,unit_id=key,
                item_id=spec['item_id'],item_version=spec['item_version'],
                previous=spec['selected'],selected=now['selected'],version=now['version'],
                draft_version=drafts.get(store,key)['version'],whole_unit_finalized=False,shared=False)
