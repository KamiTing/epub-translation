"""One visible selection, one revision. Preview and commit share these checks."""
import unicodedata

import context_positions
import desktop_snapshot
import drafts
import epub
import hierarchy
import segmentation
from desktop_contract import Rejected, digest, fields, query_args, _receipt


def _edges(text, a, b):
    boundaries = set(context_positions.cluster_edges(text))
    if a not in boundaries or b not in boundaries:
        raise ValueError('選取或替換會拆開組合字，請擴大選取範圍')


def _target(store, bid, query, pid):
    page = desktop_snapshot.snapshot(store, bid, query)
    if pid not in page['scope']['paragraph_ids']:
        raise Rejected('outside_scope', '這段不在本次選取範圍', 'reselect')
    _, units, blocks = hierarchy.blocks(store, bid, query['chapter'])
    block = next(b for p, b in blocks if p == pid)
    card = next(c for c in page['units'] if c['id'] == block.unit)
    if pid not in page['scope']['editable_paragraph_ids']:
        raise Rejected('edit_protected', '現在無法手改這一處，請核對選稿、草稿及保護狀態')
    return units[block.unit], card, block, page['chapter_id']


def locate(unit, block, word, span):
    """Resolve the exact visible phrase without allowing a cross-markup substitution."""
    if not isinstance(span, list) or len(span) != 2:
        raise ValueError('請指定段內 UTF-16 起訖位置')
    if (not isinstance(word, str) or not word.strip() or len(word) > 4000
            or any(unicodedata.category(c) in ('Cc','Cs','Zp','Zl') for c in word)):
        raise ValueError('請選取單一段落中的可見文字')
    if block.target is None:
        raise Rejected('no_selection', '沒有可訂正的選稿')
    a, b = context_positions.codepoints(block.target, *span)
    _edges(block.target, a, b)
    if block.target[a:b] != word:
        raise Rejected('selection_changed', '原選文已變更，請重新框選', 'reselect')
    editable = block.target_ref(a,b)['editable']
    if len(editable) != 1:
        raise ValueError('選文橫跨格式或注音標記，請縮小選取範圍')
    start, end = editable[0]
    raw = unit['selected_text']
    if raw[start:end] != word:
        raise Rejected('selection_changed', '選取無法對回選稿，請重新框選', 'reselect')
    return a, b, start, end


def _replacement(unit, block, spec):
    word, replacement = spec['before'], spec['after']
    a, b, start, end = locate(unit, block, word, spec['range_utf16'])
    if (not isinstance(replacement, str) or not replacement.strip() or len(replacement) > 4000
            or word == replacement or segmentation.MARKER.search(replacement)
            or any(unicodedata.category(c) in ('Cc','Cs','Zp','Zl') for c in replacement)):
        raise ValueError('請替換單一段落中的可見文字，不可加入換行或格式標記')
    raw = unit['selected_text']
    text = raw[:start] + replacement + raw[end:]
    epub.validate_text(unit, text)
    # Preserve generated syntax, including the markers outside this paragraph.
    if segmentation.MARKER.findall(raw) != segmentation.MARKER.findall(text):
        raise ValueError('替換文字會改變格式標記')
    visible = block.target[:a] + replacement + block.target[b:]
    _edges(visible, a, a + len(replacement))
    return text, context_positions.utf16_range(visible, a, a + len(replacement))


def plan(store, bid, spec):
    """Never accept a client-supplied full revision, unit ID or undo payload."""
    undo = 'undo_of' in spec
    fields(spec, ('query', 'undo_of') if undo else
           ('query','paragraph_id','selected','version','draft_version','range_utf16','before','after'),
           ('direction','viewport'))
    query = query_args(spec['query'])
    direction, viewport = spec.get('direction', 'horizontal'), spec.get('viewport', 0)
    if direction not in ('horizontal','vertical') or type(viewport) is not int or not 0 <= viewport <= 10000:
        raise ValueError('閱讀方向或相對位置無效')
    if undo:
        prior = _receipt(store, bid, spec['undo_of'])
        if not prior or prior.get('action') != 'edit' or prior['state'] != 'saved':
            raise ValueError('找不到這次訂正的已存回執')
        if prior['scope_id'] != digest([bid, query]):
            raise Rejected('outside_scope', '請回原訂正範圍復原', 'reselect')
        pid = prior['paragraph_id']
        direction = spec.get('direction', prior['anchor']['direction'])
        viewport = spec.get('viewport', prior['anchor']['viewport'])
    else:
        pid = spec['paragraph_id']
    unit, card, block, chapter_id = _target(store, bid, query, pid)
    basis = dict(selected=unit['selected'], version=unit['version'], draft_version=card['draft_version'])
    expected = prior if undo else spec
    if any(type(expected[k]) is not type(v) or expected[k] != v for k,v in basis.items()):
        raise Rejected('selection_changed', '稿件版本不符，請保留輸入並重新比較', 'reselect')
    if undo:
        row = store.db.execute('SELECT text FROM revisions WHERE unit=? AND id=?',
                               (unit['id'], prior['previous'])).fetchone()
        if not row:
            raise Rejected('no_previous', '無法讀取這次訂正前的版本')
        content, position = row[0], prior['original_range']
        old_range = prior['anchor']['range_utf16']
        a,b = context_positions.codepoints(block.target, *old_range)
        before = block.target[a:b]
        i = next(i for i,p in enumerate(unit.get('parts') or [unit])
                 if p.get('block_id',p['id']) == block.block)
        raw = context_positions.split_unit(unit,content)[i][1]
        visible = context_positions.inline_text(raw,unit['mapping'])[0]
        start,end = context_positions.codepoints(visible,*position)
        after = visible[start:end]
    else:
        content, position = _replacement(unit, block, spec)
        before, after, old_range = spec['before'], spec['after'], spec['range_utf16']
    basis['locked'] = bool(unit['locked'])
    action = 'undo' if undo else 'edit'
    anchor = dict(paragraph_id=pid, unit_id=unit['id'], chapter=query['chapter'],
                  chapter_id=chapter_id, source_sha256=unit['source_sha256'],
                  direction=direction, viewport=viewport, range_utf16=position)
    result = dict(action=action, scope_id=digest([bid,query]), run_id=query.get('run_id'),
                  paragraph_id=pid, anchor=anchor, original_range=old_range, basis=basis,
                  diff=dict(before=before,after=after), whole_unit_finalized=False, shared=False)
    result['preview_revision'] = digest([bid,spec,result,card['verification_basis']])
    return result, content


def apply(store, bid, spec, preview_revision):
    view, content = plan(store, bid, spec)
    if view['preview_revision'] != preview_revision:
        raise Rejected('stale_preview', '訂正依據已變更，請重新比較', 'preview')
    basis = view['basis']
    unit_id = view['anchor']['unit_id']
    if view['action'] == 'edit':
        store.edit(unit_id, content, basis['version'], draft_version=basis['draft_version'])
    else:
        # A selection advances the unit version and also rechecks any withdrawn
        # grants behind the original model revision. Keep the edit in history.
        old = _receipt(store, bid, spec['undo_of'])
        store.select(unit_id, old['previous'], basis['version'], old['previous_locked'])
    now = store.unit(unit_id)
    receipt = {k:view[k] for k in ('action','scope_id','run_id','paragraph_id','anchor',
                                  'original_range','whole_unit_finalized','shared')}
    return dict(receipt, state='saved', selected=now['selected'], version=now['version'],
                previous=basis['selected'], previous_locked=bool(view['basis']['locked']),
                draft_version=drafts.get(store, unit_id)['version'])
