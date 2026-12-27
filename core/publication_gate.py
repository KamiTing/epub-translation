"""Independent edition gate. Never grants model work or changes a manuscript."""
import json

import epub
import manuscript
import selection_evidence
from reuse_evidence import fingerprint
from store import Conflict


def selected(store, book, scope=None):
    sql = 'SELECT id,selected,version FROM units WHERE book=? AND id NOT IN (SELECT member FROM unit_groups)'
    params = (book,)
    if scope:
        sql += ' AND chapter IN (SELECT value FROM json_each(?))'
        params += (json.dumps(scope.selection['chapters']),)
    return store.rows(sql+' ORDER BY ordinal,id', params)


def dependency_positions(view):
    """One projection for the edition gate and the native paragraph links.

    A chapter can still be waiting for a claim without a visible issue card,
    for instance during graph resolution. Do not lose it in that case.
    """
    held = {u: [] for c in view['chapters'] for u in c.get('dependent_units', ())}
    local = {}
    for item in view['issues']:
        key = item.get('unit_id')
        if not key or item['kind'] != 'translation' or item['state'] not in ('open','stale','warning'):
            continue
        payload = item.get('payload') or {}
        active = selection_evidence.active_links(payload)
        if active:
            held.setdefault(key, []).extend(active)
        if payload.get('local_dependencies'):
            local.setdefault(key, []).extend(payload['local_dependencies'])
    return held, local


def plan(store, book, view, coverage, links, drafts, copies, running, scope=None):
    """Only selections, source/layout and decisions affecting the text can stale this preview."""
    import paragraph_joins, series_art
    info = scope.info if scope else manuscript.current(store, book)
    if info:
        scan, layout, version = info
        _, placed = series_art.working(store, book)
        if scope:
            placed = scope.artwork(placed)
        source = dict(source=scan['original_sha256'], manuscript=scan['manuscript']['sha256'],
                      layout=version, arrangement=fingerprint(layout),
                      artwork=series_art.fingerprint(placed) if placed else None)
    else:
        source = dict(source=manuscript.source_hash(store, book))
        import source_coverage
        source['arrangement'] = fingerprint(source_coverage.legacy_layout(store, book))
    if scope:
        source['volume'] = scope.selection
    joins = paragraph_joins.pairs(store, book, scope.chapters if scope else None)
    if joins:
        source['paragraph_joins'] = joins
    rows = selected(store, book, scope)
    held, local = dependency_positions(view)
    blocked_units = set(held)
    unresolved = [i for i in view['issues'] if i['state'] in ('open','stale','warning')]
    blocked = len(blocked_units)
    prose = [i for i in unresolved if i['kind'] in ('translation','basis','workflow','finalization')]
    text_basis = [(i['id'],i['basis'],i['decision_version'],i['state']) for i in prose]
    text_pending = len(prose) + len(blocked_units - {i['unit_id'] for i in prose})
    summaries=[c.get('coverage',{}) for c in view['chapters']]
    tc={k:sum(r.get(k,0) for r in summaries) for k in
        ('total','gaps','pending_names','blocked','warnings','unchecked','verified')}
    missing = view['missing']
    reports = [c.get('products', {}) for c in view['chapters']]
    memory = sum(p.get('pending', 0) for p in reports)
    state = ('blocked' if tc['blocked'] or missing or coverage['unresolved'] or links['unresolved_links'] or blocked
             else 'confirm' if tc['unchecked'] or prose or drafts or copies or running else 'ready_for_check')
    decision = dict(version='publication.v1', state=state, completeness=tc, selection=fingerprint(rows),
                    selected=len(rows)-missing, total=len(rows), text_pending=text_pending,
                    dependent=blocked, memory_pending=max(memory,len(unresolved)-len(prose)),
                    source_issues=coverage['unresolved'], link_issues=len(links['unresolved_links']),
                    basis=source)
    title = store.db.execute('SELECT title,language FROM books WHERE id=?',(book,)).fetchone()
    basis = [book, list(title), decision['selection'], source, coverage, links,
             drafts, copies, running, sorted(blocked_units), text_basis, summaries]
    if held or local:
        # Equal totals can hide a move to another occurrence or withdrawal
        # of a locally supported reading. Recheck those on confirmation.
        basis.append([held,local])
    revision = fingerprint(basis)
    return decision, revision


def freeze(manifest, preview, data, draft):
    gate = preview['publication']
    if gate['selection'] != fingerprint(manifest['revisions']) or gate['basis']['source'] != manifest['source_sha256']:
        raise Conflict('選稿或來源已改變，請重新檢查本次匯出')
    if gate['basis'].get('artwork') != manifest.get('artwork_revision'):
        raise Conflict('插圖配置已變更，請重新檢查本次匯出')
    if not draft and (manifest['missing'] or gate['state']=='blocked'):
        raise epub.EpubError('正文、來源或連結仍有缺口，請先處理或建立試閱草稿')
    # Freeze counts and audit bindings with the exact bytes. A retry consults no live project.
    manifest['publication'] = dict(gate, state='frozen', draft=draft, file=epub.digest(data),
                                   preview=preview['revision'], coverage=preview['coverage'])


def finish(manifest, data, expected):
    current = manifest.get('publication')
    if not current:  # Pre-D04 editions retain their original manifest and semantics.
        return
    if (current['file'] != expected or current['selection'] != fingerprint(manifest['revisions'])
            or current['basis']['source'] != manifest['source_sha256']):
        raise Conflict('本次成品與凍結的選稿或來源不符，未發布')
    report = manifest.get('publication_audit') or legacy_report(data)
    current.update(state='draft' if current['draft'] else 'verified', **report)


def legacy_report(data):
    """Older direct exports preserve the original container, including EPUB 2 NCX."""
    from series_source import package, content, nav_entries, reference
    from standard_epub import EXTERNAL, XLINK_HREF
    resources = epub.container(data, lazy=True)
    try:
        _, _, manifest, spine = package(resources)
        entries = nav_entries(resources, manifest)
        links, anchors, assets = [], {}, {}
        for item in manifest.values():
            path = item['path']
            if item['media'].startswith('image/'):
                if path not in resources:
                    raise epub.EpubError('成品缺少插圖資源')
                assets[path] = epub.digest(resources[path])
            if item['media'] not in ('application/xhtml+xml', 'text/html'):
                continue
            tree, _ = content(resources, path)
            ids = [e.get('id') for e in tree.iter() if e.get('id')]
            if len(set(ids)) != len(ids):
                raise epub.EpubError('成品錨點重複，無法定位')
            anchors[path] = set(ids) | {e.get('name') for e in tree.iter() if e.get('name') and epub.local(e)=='a'}
            for e in tree.iter():
                typ = epub.local(e)
                if typ not in ('a','area','img','image'):
                    continue
                href = e.get('href') or e.get('src') or e.get(XLINK_HREF)
                if href and not EXTERNAL.match(href):
                    links.append(reference(path,href))
        for path, fragment in links + [(e['path'],e['fragment']) for e in entries]:
            if path not in resources or (fragment and fragment not in anchors.get(path,())):
                raise epub.EpubError('成品目錄、插圖或內文連結無法定位')
        return dict(documents=len(spine), toc=len(entries), navigation='toc' if entries else 'spine',
                    anchors=sum(map(len,anchors.values())), links=len(links), assets=len(assets),
                    asset_inventory=assets)
    finally:
        resources.close()
