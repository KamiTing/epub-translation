"""Read-only WPF projection. Publication authority remains in editions.create."""
import json
import re
from collections import defaultdict

import chapter_routes
import editions
import hierarchy
import paragraph_drafts
import progress_cache
import publication_gate
import review_state
import selection_evidence
import volume_plan
import volume_publication
import work_obligations


def _position(store, check, dependent):
    """Resolve the first actionable source paragraph, including within a group."""
    blocks = [b['block'] for b in check['blocks']]
    if not check['selected']:
        unit = store.unit(check['unit_id'])
        partial = paragraph_drafts.current(store, unit)
        candidate = work_obligations.pending_candidate(store, unit)
        if candidate and candidate['basis'] == 'receipt':
            return 0, len(blocks), '候選待選稿'
        missing = [i for i, block in enumerate(blocks) if block not in partial]
        if not missing:
            return 0, len(blocks), '局部稿已齊，待合成選稿'
        return missing[0], len(blocks)-len(missing), f'缺稿 {len(missing)} 段'

    advisory = {'copy','short','number','condition','dialogue','repeat'}
    findings = [f for f in check['findings'] if f['action'] not in ('allow','approve','clear')
                and (check['needs_check'] or f['kind'] not in advisory)]
    findings.sort(key=lambda f: f['kind'] in advisory)
    reasons = list(dict.fromkeys(f['reason'] for f in findings))
    if dependent:
        reasons.append('身分或關係等候判定')
    if check.get('requires_human'):
        reasons.append('需人工判定')
    if check.get('omissions'):
        reasons.append('有缺譯待查')
    if check['semantic_verified'] is False and check['translation_complete']:
        # A missing recheck can also block publication. Only the review
        # panel, which has the actual same-target votes, can report rejection.
        reasons.append('語意待判，請回待辦核對')
    if not reasons:
        reasons.append('待處理' if check['blocked'] else
                       '已核對' if check['semantic_verified'] else
                       '轉繁，未另核對語意' if check['language'] in chapter_routes.LOCAL else '語意未核對')
    at = next((blocks.index(f['block']) for f in findings if f['block'] in blocks), 0)
    return at, len(blocks), '、'.join(reasons)


def _indices(check, positions):
    """Source coordinates are block-relative. Never use target offsets or fuzzy matches."""
    return sorted({i for p in positions if type(p.get('start_cp')) is int and type(p.get('end_cp')) is int
                   for i,part in enumerate(check['blocks'])
                   if part['source_cp'][0] <= p['start_cp'] < p['end_cp'] <= part['source_cp'][1]})


def _guidance(check, start, held, local, hint, at, reason):
    if not check['selected']:
        return at, reason
    waiting = _indices(check,held)
    other = _indices(check,[hint]) if hint else []
    supported = _indices(check,local)
    if not check['blocked']:
        if waiting:
            at = waiting[0]
        elif other:
            at = other[0]
        elif supported:
            at = supported[0]
    notes = [reason]
    if waiting:
        notes.append('相依位置在第' + '、'.join(str(start+i) for i in waiting) + '段')
    if hint and check['semantic_verified'] is not True:
        if other:
            notes.append(f'另一份候選被退回，請對照現稿第 {start+other[0]} 段')
        elif hint.get('kind') == 'candidate_name':
            notes.append('候選有稱呼衝突，保留現稿')
    if local:
        notes.append(selection_evidence.describe(local).rstrip('。'))
    return at, '。'.join(notes)


def _rows(store, book, chapters, view, sections):
    dependent, local = publication_gate.dependency_positions(view)
    pointers = {i['unit_id']:i['payload']['other_draft'] for i in view['issues']
                if i['kind']=='translation' and i['state'] in ('open','warning')
                and not i.get('source_stale') and (i.get('payload') or {}).get('other_draft')}
    titles = {c['id']:c['title'] for c in chapters}
    offsets = defaultdict(int)
    numbers = defaultdict(int)
    for chapter, key in store.db.execute("""SELECT chapter,id FROM units WHERE book=?
            AND id NOT IN (SELECT member FROM unit_groups) ORDER BY ordinal,id""", (book,)):
        if chapter not in titles:
            continue
        check = view['_coverage'][key]
        at, saved, reason = _position(store, check, key in dependent)
        start = offsets[chapter] + 1
        at, reason = _guidance(check, start, dependent.get(key,()), local.get(key,()), pointers.get(key), at, reason)
        total = len(check['blocks'])
        offsets[chapter] += total
        numbers[chapter] += 1
        block = check['blocks'][at]['block']
        yield dict(chapter=chapter, title=titles[chapter], unit=key, number=numbers[chapter], order=start+at,
                   paragraph=hierarchy.paragraph_id(book, sections[chapter], block),
                   total=total, saved=saved, version=check['version'], selected=check['selected'],
                   blocked=check['blocked'] or key in dependent, reason=reason,
                   other_draft=bool(key in pointers and check['semantic_verified'] is not True),
                   scoped=key in local)


def handle(store, bid, body):
    with progress_cache.snapshot(store):
        if set(body)=={'request_key'}:
            key = body['request_key']
            if not isinstance(key,str) or not re.fullmatch('[0-9a-f]{32}',key):
                raise ValueError('匯出請求識別碼無效')
            row = store.db.execute('SELECT id,state FROM editions WHERE project=? AND request_key=?',
                                   (bid,key)).fetchone()
            return editions.get(store,row['id']) if row and row['state']=='ready' else dict(
                state=row['state'] if row else 'unknown')
        if set(body)=={'chapter'} and type(body['chapter']) is int:
            if not store.db.execute('''SELECT 1 FROM books
                    WHERE id=? AND ? BETWEEN 0 AND json_array_length(chapters)-1''',
                    (bid,body['chapter'])).fetchone():
                raise ValueError('章節已不存在，請重新選取匯出範圍')
            choices = volume_publication.choices(store,bid)
            volume = next((v['id'] for v in choices if body['chapter'] in v['chapters']),None)
        elif set(body)=={'volume'}:
            volume = body['volume']
        else:
            raise ValueError('請指定要預檢的範圍')
        preview = editions.preview(store,bid,volume)
        view = review_state.projection(store,bid)
        chapters = json.loads(store.db.execute('SELECT chapters FROM books WHERE id=?',(bid,)).fetchone()[0])
        sections = {c['id']:volume_plan.anchor(c) for c in chapters}
        rows = list(_rows(store,bid,preview['chapters'],view,sections))
        gate = preview['publication']
        return dict(volumes=preview['volumes'], volume=preview['volume'], revision=preview['revision'],
                    chapters=len(preview['chapters']), all_chapters=len(chapters), rows=rows,
                    publication={k:v for k,v in gate.items() if k!='basis'},
                    drafts=len(preview['drafts']), copies=preview['copies'], running=len(preview['running']),
                    source_reasons=[i['reason'] for i in preview['coverage']['issues'][:3]],
                    link_reasons=[i['reason'] for i in preview['unresolved_links'][:3]])
