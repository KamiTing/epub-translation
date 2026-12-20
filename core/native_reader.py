"""Read-only WPF projections. No reader state, markup, or writes to the library."""
import json

import context_positions
import desktop_snapshot
import editions
import epub
import hierarchy
import manuscript
import paragraph_drafts
import progress_cache
import publication_gate
import reader
import segmentation
import term_forms
import volume_publication
from desktop_contract import fields
from reuse_evidence import fingerprint
from store import Conflict


def _visible(nodes):
    # Match desktop_correction's UTF-16 selection surface. Reading aids, line
    # breaks and image labels occupy no character positions in the saved text.
    return ''.join(n if isinstance(n, str) else _visible(n['children'])
                   for n in nodes if isinstance(n, str) or n['tag'] not in ('rt', 'rp', 'br', 'img'))


def _terms(rows):
    return [dict(kind=t['kind'], source=s, target=d)
            for t in rows if t['kind'] in ('人物', '術語')
            for s, d in term_forms.mappings(t) if s and d]


def _book(store, bid, *, image=False):
    row = store.db.execute('SELECT chapters FROM books WHERE id=?', (bid,)).fetchone()
    if not row:
        raise ValueError('找不到來源工作稿')
    info = manuscript.current(store, bid)
    path = manuscript.original_path(store, bid, info[0]) if info else store.path/(bid+'.epub')
    # Image requests verify the exact bytes being sent below, in one read.
    if not path.is_file() or (info and not image and manuscript.checksum(path) != info[0]['original_sha256']):
        raise Conflict('工作稿原檔遺失或內容已變更')
    return json.loads(row[0]), info, path


def _edition(store, eid, *, locate=False):
    row = editions.row(store, eid)
    if row['state'] != 'ready':
        raise ValueError('閱讀成品尚未建立完成')
    if locate:
        editions.file_bytes(store, eid)  # Recheck the bytes even on a metadata cache hit.
    else:
        editions.verify_file(store, eid, row['sha256'])
    manifest = json.loads(row['manifest'])
    gate = manifest.get('publication')
    if gate and (gate.get('file') != row['sha256']
                 or gate.get('selection') != fingerprint(manifest.get('revisions'))
                 or (gate.get('basis') or {}).get('source') != manifest.get('source_sha256')):
        raise Conflict('成品與凍結選稿或原檔不符')
    return row, manifest, json.loads(row['options'])


def _toc(store, bid):
    tree = hierarchy.tree(store, bid)
    work = tree['works'][0]
    chapters = [dict(id=c['number'], title=c['title'], chapter_id=c['id'], volume=v['title'],
                     total=c['paragraphs']) for v in tree['volumes'] for c in v['chapters']]
    return dict(title=work['title'], chapters=chapters, terms=_terms(store.terms(bid)),
                revision=work['revision'], draft=False, bilingual=False)


def _edition_toc(store, row, manifest, options):
    eid = row['id']
    counts = dict(store.db.execute('SELECT chapter,count(*) FROM edition_units WHERE edition=? GROUP BY chapter',
                                   (eid,)))
    basis = (manifest.get('publication') or {}).get('basis') or {}
    volume = (basis.get('volume') or {}).get('title', '全卷')
    chapters = [dict(id=c['id'], title=c['title'], chapter_id=hierarchy.chapter_id(eid, c['id']),
                     volume=volume, total=counts.get(c['id'], 0)) for c in manifest['chapters']]
    return dict(title=row['title'], chapters=chapters, terms=_terms(manifest.get('terms') or []),
                revision=row['sha256'], draft=options.get('draft', False), bilingual=options.get('bilingual', False))


def _start(total, offset, limit, index):
    if index is not None:
        return index // limit * limit
    return offset if offset < total else max(0, total-1) // limit * limit


def _work_page(store, bid, info, path, meta, body):
    chapter = meta['id']
    # Image-only chapters have no translation language or editable scope.
    view = (desktop_snapshot.snapshot(store, bid, dict(chapter=chapter, include_text=True))
            if hierarchy.chapter_units(store, bid, chapter) else dict(paragraphs=[], units=[]))
    rows = view['paragraphs']
    anchor = body.get('anchor')
    index = next((i for i, p in enumerate(rows) if anchor in (p['id'], p['unit'])), None)
    if anchor and index is None:
        raise Conflict('閱讀位置不屬於這一章，請重新選擇')
    if body['action'] == 'missing':
        start = index+1 if index is not None else 0
        missing = next((p['id'] for p in rows[start:] + rows[:start]
                        if not p['target'] and not p['partial_text']), None)
        return dict(chapter=chapter, id=missing)

    limit = body.get('limit', 40)
    offset = _start(len(rows), body.get('offset', 0), limit, index)
    window = rows[offset:offset+limit]
    cards = {c['id']: c for c in view['units']}
    # Resolve illustrations against individual paragraph anchors, even in a
    # group whose first and last paragraphs are on different pages.
    ids = {p['block']: p['id'] for p in rows}
    parts, targets = {}, {}
    wanted = {p['unit'] for p in window}
    for raw in store.db.execute("""SELECT u.id,u.data,r.text FROM units u
            LEFT JOIN revisions r ON r.id=u.selected AND r.unit=u.id
            WHERE u.book=? AND u.chapter=? AND u.id NOT IN (SELECT member FROM unit_groups)
            ORDER BY u.ordinal""", (bid, chapter)):
        unit = json.loads(raw['data'])
        group = unit.get('parts') or [unit]
        if raw['id'] in wanted and raw['text'] and cards[raw['id']]['selected_hash']:
            for part, value in zip(group, segmentation.split_parts(unit, raw['text']), strict=True):
                targets[paragraph_drafts.block_id(part)] = value
        for part in group:
            key = paragraph_drafts.block_id(part)
            if key in ids:
                parts[key] = part
    anchors = [dict(part, id=ids[k]) for k, part in parts.items()]
    images = (manuscript.illustrations(info, meta, anchors) if info else
              reader.standalone_images(path.read_bytes(), meta['path'], anchors))
    items = []
    for p in window:
        key = p['block']
        part = manuscript.reading_unit(info, parts[key])
        card = cards[p['unit']]
        source_nodes = reader.fragment(part, part['source_text'])
        raw = targets.get(key) if p['target'] else p['partial_text']
        target_nodes = reader.fragment(part, raw, True) if raw else []
        target = _visible(target_nodes) or None
        reason = ''
        if target:
            status = 'selected' if p['target'] else 'partial'
        else:
            status = 'fallback'
            reason = ('無法核對選稿與本段的對應位置' if card['selected'] else
                      '已有候選，尚未選稿' if p['alignment'] == 'candidate' else
                      '工作草稿尚未選用' if card['draft'] else '這一段尚未選稿')
        editable = bool(status == 'selected' and target == p['target'] and card['actions']['edit']['enabled'])
        items.append(dict(id=p['id'], unit=p['unit'], chapter=chapter, order=p['order'], tag=part['tag'],
                          selected=card['selected'], locked=card['locked'], version=card['version'],
                          draft_version=card['draft_version'], editable=editable, status=status, reason=reason,
                          source=p['source'], source_nodes=source_nodes, target=target, target_nodes=target_nodes,
                          blank_lines_before=part.get('blank_lines_before', int(bool(part.get('gap_before'))))))
    return dict(chapter=chapter, offset=offset, total=len(rows), items=items,
                illustrations=reader.image_window(images, items, offset))


def _edition_page(store, eid, body):
    chapter, limit = body['chapter'], body.get('limit', 40)
    anchor = body.get('anchor')
    # Reuse the existing frozen 40-row windows, including their migration
    # path for old editions without a persisted illustration index.
    first = editions.read(store, eid, chapter, body.get('offset', 0)//40*40, anchor)
    if first['chapter'] != chapter:
        raise Conflict('閱讀位置不屬於這一章')
    index = next((i for i, u in enumerate(first['items'], first['offset']) if u['id'] == anchor), None)
    total = first['total']
    offset = _start(total, body.get('offset', 0), limit, index)
    stop = min(total, offset+limit)
    items, images = [], []
    for base in range(offset//40*40, max(stop, offset+1), 40):
        page = first if base == first['offset'] else editions.read(store, eid, chapter, base)
        start = max(offset, base)
        subset = page['items'][start-base:stop-base]
        images.extend(reader.image_window(page['illustrations'], subset, start))
        for i, u in enumerate(subset, start+1):
            items.append(dict(id=u['id'], chapter=chapter, order=i, unit=u['id'], tag=u['tag'],
                              selected=None, version=0, draft_version=0, locked=True, editable=False,
                              status='edition', reason='', source='', source_nodes=[],
                              target=_visible(u['source']), target_nodes=u['source'],
                              blank_lines_before=u.get('blank_lines_before', 0)))
    return dict(chapter=chapter, total=total, items=items, offset=offset, illustrations=images)


def _locate(store, row, manifest, options, chapter, anchor):
    """Reconcile a complete frozen document, never search for a similar sentence."""
    gate = manifest.get('publication')
    if not gate or 'manuscript_sha256' not in manifest:
        raise Conflict('此成品沒有可驗證的工作稿定位紀錄')
    bid = row['project']
    chapters, info, _ = _book(store, bid)
    basis = gate['basis']
    scope = volume_publication.resolve(store, bid, options.get('volume'))
    volume = basis.get('volume')
    if (scope.selection if scope else None) != volume:
        raise Conflict('分卷範圍已變更，無法核對原段')
    # publication_gate.plan freezes the projected volume layout. It contains
    # explicit placements for in-volume art even when the book uses defaults.
    if scope:
        info = scope.info
    if (not info or basis['source'] != info[0]['original_sha256']
            or manifest['manuscript_sha256'] != info[0]['manuscript']['sha256']
            or manifest.get('layout_version') != info[2]
            or basis.get('manuscript') != info[0]['manuscript']['sha256']
            or basis.get('layout') != info[2] or basis.get('arrangement') != fingerprint(info[1])):
        raise Conflict('工作稿原檔或排版已變更，無法核對原段')
    frozen = manifest['revisions']
    current = publication_gate.selected(store, bid, scope)
    if [u['id'] for u in frozen] != [u['id'] for u in current]:
        raise Conflict('來源區塊或順序已變更')
    # standard_epub keeps the original document ordinal in the spine path.
    # A single document can span several source sections, including in a
    # clipped volume. Appendix and notes have no such source correspondence.
    docs = [d for d in info[0]['documents'] if chapter['path'] == f"EPUB/chapter-{d['ordinal']+1:04}.xhtml"]
    if len(docs) != 1:
        raise Conflict('此頁沒有可核對的來源文件')
    numbers = {c['id'] for c in chapters if c['path'] == docs[0]['path']
               and (not scope or c['id'] in scope.chapters)}
    lookup = {u['id']: u for u in frozen}
    published = iter(store.db.execute('SELECT id,data FROM edition_units WHERE edition=? AND chapter=? ORDER BY ordinal',
                                      (row['id'], chapter['id'])))
    match = None
    for u in store.db.execute("""SELECT id,chapter,data FROM units WHERE book=?
            AND chapter IN (SELECT value FROM json_each(?)) AND id NOT IN (SELECT member FROM unit_groups)
            ORDER BY ordinal,id""", (bid, json.dumps(sorted(numbers)))):
        old = lookup[u['id']]
        unit = json.loads(u['data'])
        parts = unit.get('parts') or [unit]
        targets = [None]*len(parts)
        if old['selected']:
            rev = store.db.execute('SELECT text FROM revisions WHERE id=? AND unit=?',
                                   (old['selected'], u['id'])).fetchone()
            if not rev:
                raise Conflict('找不到成品建立時的選稿')
            epub.validate_text(unit, rev[0])
            targets = segmentation.split_parts(unit, rev[0])
        for part, target in zip(parts, targets, strict=True):
            values = [part['source_text']] if not target or options.get('bilingual') else []
            if target:
                values.append(target)
            for text in values:
                item = next(published, None)
                expected = context_positions.inline_text(text, part['mapping'])[0]
                if not item or _visible(json.loads(item['data'])['source']) != expected:
                    raise Conflict('成品與凍結稿的段落內容或順序不符')
                if item['id'] == anchor:
                    match = (u['chapter'], old, paragraph_drafts.block_id(part))
    if not match or next(published, None):
        raise Conflict('無法核對成品段落位置')
    number, old, block = match
    _, units, paragraphs = hierarchy.blocks(store, bid, number)
    unit = units[old['id']]
    found = [(pid, b) for pid, b in paragraphs if b.block == block and b.unit == unit['id']]
    if len(found) != 1:
        raise Conflict('無法唯一核對來源段落')
    pid, part = found[0]
    changed = old['version'] != unit['version'] or old['selected'] != unit['selected']
    return dict(available=True, changed=changed, book=bid, chapter=number, id=pid, unit=unit['id'],
                version=unit['version'], selected=unit['selected'], edition_version=old['version'],
                target=part.target, reason='工作稿已變更，請先核對目前選稿' if changed else '')


def handle(store, kind, rid, body):
    if kind not in ('books', 'editions') or not isinstance(rid, str) or not isinstance(body, dict):
        raise ValueError('閱讀請求無效')
    action = body.get('action')
    if action == 'toc':
        fields(body, ('action',))
    elif action == 'image':
        fields(body, ('action', 'resource'))
        if not isinstance(body['resource'], str):
            raise ValueError('圖片資源無效')
    elif action == 'page' or (action, kind) in (('locate', 'editions'), ('missing', 'books')):
        fields(body, ('action', 'chapter'), ('offset', 'limit', 'anchor') if action == 'page' else ('anchor',))
        anchor, offset, limit = body.get('anchor'), body.get('offset', 0), body.get('limit', 40)
        if (type(body['chapter']) is not int or type(offset) is not int or offset < 0
                or type(limit) is not int or not 1 <= limit <= 100
                or (anchor is not None or action == 'locate') and (
                    not isinstance(anchor, str) or not 1 <= len(anchor) <= 128)):
            raise ValueError('閱讀位置無效')
    else:
        raise ValueError('不支援此閱讀操作')

    with progress_cache.snapshot(store):
        if kind == 'books':
            chapters, info, path = _book(store, rid, image=action == 'image')
            if action == 'toc':
                return _toc(store, rid)
            if action == 'image':
                resource = body['resource']
                if info and not any(i['resource'] == resource and not i['missing']
                                    and i['document'] not in info[1]['hidden_documents']
                                    and info[1]['images'].get(i['id'], {}).get('placement') != 'hidden'
                                    for i in info[0]['images']):
                    raise ValueError('插圖不在目前工作稿內')
                data = path.read_bytes()
                if info and epub.digest(data) != info[0]['original_sha256']:
                    raise Conflict('插圖來源已變更')
                return reader.image_data(data, resource)
        else:
            if action == 'image':
                return reader.image_data(editions.file_bytes(store, rid), body['resource'])
            row, manifest, options = _edition(store, rid, locate=action == 'locate')
            if action == 'toc':
                return _edition_toc(store, row, manifest, options)
            chapters = manifest['chapters']
        chapter = next((c for c in chapters if c['id'] == body['chapter']), None)
        if not chapter:
            raise ValueError('章節不屬於目前書籍')
        if kind == 'books':
            return _work_page(store, rid, info, path, chapter, body)
        if action == 'locate':
            try:
                return _locate(store, row, manifest, options, chapter, body['anchor'])
            except ValueError as exc:
                return dict(available=False, changed=False, reason=str(exc))
            except (OSError, KeyError):
                return dict(available=False, changed=False, reason='找不到可核對的來源資料')
        return _edition_page(store, rid, body)
