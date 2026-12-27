"""Evidence-led audit/recheck inputs, projected again after every split or continuation."""
import copy
import re

import chapter_review
import check_evidence
import check_projection
import check_targets
import context_plan
import person_context
import scene_analysis
from selection import TOKEN
from context_boundaries import STOP
from input_integrity import InputBlocked
from store import Conflict


def _ranges(text, directions):
    """Bound neighbours at sentence edges only. Never crop a sentence to make it fit."""
    start, end = 0, len(text)
    if len(text) > 480 and len(directions) == 1:
        if 'next' in directions:
            end = next((m.end() for m in STOP.finditer(text) if m.end() >= 160), end)
        else:
            start = max((m.end() for m in STOP.finditer(text) if m.end() <= end-160), default=0)
    return [start, end]


def _neighbor(row, directions, stage):
    uid = row['unit_id']
    # Scoped parents may already have an addressed sentence at the edge.
    if 'source_cp' in row:
        return row
    source = row['source_text']
    target = (row.get('proposed_translation') if stage == 'recheck' else None)
    if target is None:
        target = row.get('editable_translation', row['translation'])
    a, b = _ranges(source, directions)
    x, y = _ranges(target, directions)
    return dict(unit_id=uid, source_text=source[a:b], source_cp=[a, b],
                translation=target[x:y], translation_cp=[x, y])


def _edges(packet, rows):
    """Keep both sides of a sentence transition, even across a window edge."""
    units = chapter_review.units(packet)
    order = list(packet['_scene_index'])
    zones = packet['_check_zones']
    required = {}
    for key, row in units.items():
        pos = packet['_scene_index'][key]['position']
        neighbors = {}
        for side, n in (('previous', pos-1), ('next', pos+1)):
            if 0 <= n < len(order):
                neighbor = order[n]
                if zones[neighbor] != zones[key] or neighbor not in rows:
                    continue
                neighbors[side] = neighbor
                if neighbor not in units:
                    required.setdefault(neighbor, set()).add(side)
        if neighbors:
            row['boundary'] = neighbors
    grouped = {}
    for key in order:
        if key in required:
            ch = packet['_scene_index'][key]['chapter']
            grouped.setdefault(ch, []).append(_neighbor(rows[key], required[key], packet['check_stage']))
    packet['readonly_context'] = [dict(chapter=k, units=v) for k, v in grouped.items()]
    return set(required)


def _flags(row):
    # Recompute on the text under examination, not on the original draft.
    numbers = r'[0-9０-９]+'
    target = TOKEN.sub(' ', row['proposed_translation'])
    if re.findall(numbers, row['source_text']) != re.findall(numbers, target):
        return [{'unit_id': row['unit_id'], 'kind': '數字', 'reason': '原文與受驗稿的數字表記不同，請確認。'}]
    return []


def _versions(packet):
    for row in chapter_review.units(packet).values():
        uid = row['unit_id']
        row['changes'] = check_targets.changes(row['editable_translation'], row['proposed_translation'],
                                                 packet['_candidate_edits'].get(uid), packet['check_stage'])
    packet['automatic_flags'] = [flag for u in chapter_review.units(packet).values() for flag in _flags(u)]


def build(store, review, original, data, stage, audit, graph):
    snap = check_targets.build(store, review, original, data, stage, audit, graph)
    snap['readonly_context'] = original.get('readonly_context', [])
    check_evidence.prepare(store, snap, original, data)
    snap['_check_anchors'] = {u['unit_id']: {'revision': u['revision'], 'version': u['version']}
                              for c in [*snap['draft_chapters'], *snap['readonly_context']]
                              for u in c['units'] if 'revision' in u}
    for chapter in (c['chapter'] for c in snap['draft_chapters']):
        for n, row in enumerate(store.db.execute('SELECT id FROM units WHERE book=? AND chapter=? ORDER BY ordinal',
                                                 (snap['_book'], chapter))):
            if row[0] in snap['_check_anchors']:
                snap['_check_anchors'][row[0]]['position'] = n
    # Record editorial occurrence choices before slicing. The scope builder
    # selects the choices and recomputes alignments for each actual target.
    person_context.attach(store, snap['_book'], snap, stage)
    return scope(snap, snap['check_items'])


def scope(snapshot, items):
    """Project only from frozen material. Never rebuild a paused task from the live book."""
    packet = {k: v for k, v in snapshot.items() if k not in (
        '_render', '_context_plan', 'transport_version', 'input_presentation', '_person_manifest',
        'data_contract_version', 'person_context', '_source_name_occurrences', 'source_name_candidates')}
    packet['check_items'] = copy.deepcopy(items)
    rows = {u['unit_id']: u for c in [*snapshot['draft_chapters'], *snapshot.get('readonly_context', [])]
            for u in c['units']}
    targets = {i['unit_id'] for i in items if i['kind'] == 'unit'}
    packet['draft_chapters'] = [
        dict(c, units=[{k: v for k, v in u.items() if k not in ('boundary', 'changes')}
                       for u in c['units'] if u['unit_id'] in targets])
        for c in snapshot['draft_chapters']]
    if set(chapter_review.units(packet)) != targets:
        raise Conflict('本次核對缺少受驗譯稿')
    required = check_evidence.select(packet, items)
    neighbors = _edges(packet, rows)
    _versions(packet)
    visible = targets | neighbors
    for item in items:
        if len(check_evidence.group(packet, item)) == 1:
            visible.update(r['unit_id'] for r in check_evidence.rows(packet, item))
    packet['_scene_read'] = [k for k in packet['_sources'] if k in visible]
    required |= targets | neighbors
    packet['_window_basis'] = {k: packet['_check_anchors'][k] for k in required if k in packet['_check_anchors']}
    packet['window_scope'] = dict(version='check_window.v2', check_ids=[i['id'] for i in items],
                                  target_unit_ids=list(chapter_review.units(packet)),
                                  required_source_ids=[k for k in packet['_sources'] if k in required],
                                  lookup_ids=packet['_scene_read'],
                                  coverage='只判定列出的項目。鄰文與其他引句只能作為證據，不能重審或改寫。')
    text = '\n'.join([*(u['source_text'] for u in chapter_review.units(packet).values()),
                      *(e['quote'] for item in items for e in check_evidence.rows(packet, item))])
    scene_analysis.relevant(packet, text)
    person_context.attach(None, None, packet, packet['check_stage'])
    return packet


def present(snapshot):
    """One public projection for JSON, Markdown, API, MCP and saved input previews."""
    result = {k: v for k, v in snapshot.items() if not k.startswith('_')}
    # Private draft and alignment strings stay available for exact splitting
    # and history. Never let the rejected version escape via an alternate key.
    if snapshot.get('_text_projection')==check_projection.VERSION:
        # The assignment or API instruction already delivers these rules.
        result.pop('output_contract',None)
        result.pop('context_contract',None)
    result['draft_chapters'] = []
    for chapter in snapshot['draft_chapters']:
        rows = []
        for u in chapter['units']:
            row = {'unit_id': u['unit_id'], 'source_text': u['source_text']}
            row.update(proposed_translation=u['proposed_translation'], changes=u['changes'])
            if snapshot['check_stage']=='audit':
                if snapshot.get('_text_projection')==check_projection.VERSION:
                    row.update(check_projection.comparison(u['editable_translation'],u['proposed_translation'],u['changes']))
                else:
                    row['editable_translation']=u['editable_translation']
            if u.get('boundary'):
                row['boundary'] = u['boundary']
            if u.get('fragment_context'):
                row['fragment_context'] = u['fragment_context']
            rows.append(row)
        result['draft_chapters'].append(dict(chapter, units=rows))
    result['check_items'] = []
    for item in snapshot['check_items']:
        if item['kind'] != 'unit':
            value = {k: v for k, v in item['value'].items()
                     if k not in ('analysis_reason', 'counter_evidence', 'certainty', 'confidence', 'reason')}
            item = dict(item, value=value)
        result['check_items'].append(item)
    # Only graph obligations include the proposed statement under test.
    # Prose obligations see citations, not the original model's explanation.
    required = {k for item in result['check_items'] if item['kind'] != 'unit'
                for k in item.get('proof_ids', [])}
    result['proofs'] = {k: v if k in required else {'support': v['support'], 'counter': v['counter']}
                        for k, v in result['proofs'].items()}
    return check_projection.share(result) if snapshot.get('_text_projection')==check_projection.VERSION else result


def plan(snap, config, fits):
    groups = {}
    for item in snap['check_items']:
        if item['kind'] == 'unit' and snap['_scene_index'][item['unit_id']].get('inside'):
            groups[('fragment', item['unit_id'])] = [item]
        else:
            groups.setdefault(check_evidence.group(snap, item), []).append(item)
    # Reserve room for the reply's fixed per-decision overhead. Actual long
    # explanations may still require a durable remaining_ids continuation.
    limit = max(1, context_plan.budgets(config)['output_reserve_tokens'] // 120)
    if (len(groups) == 1 and next(iter(groups))[:1] != ('fragment',)
            and len(snap['check_items']) <= limit and fits(snap, config)):
        return [snap]
    packets = []
    for group, items in groups.items():
        if group[:1] == ('fragment',):
            import check_fragments
            packets.extend(check_fragments.packets(scope(snap, items), items[0], config, fits))
            continue
        start = 0
        while start < len(items):
            low, high = 1, min(len(items) - start, limit)
            best = None
            while low <= high:
                count = (low + high) // 2
                packet = scope(snap, items[start:start+count])
                if fits(packet, config):
                    best = (count, packet)
                    low = count + 1
                else:
                    high = count - 1
            if best:
                count, packet = best
                packets.append(packet)
                start += count
                continue
            item = items[start]
            if item['kind'] != 'unit':
                raise InputBlocked('單一人物或關係的必要原文證據超過核對預算，未省略反證')
            import check_fragments
            packets.extend(check_fragments.packets(scope(snap, [item]), item, config, fits))
            start += 1
    return packets


def fragment(packet, original, left, right, edits, bounds):
    """Rebind the obligation and its diff to the *actual* aligned slice."""
    item = packet['check_items'][0]
    uid = item['unit_id']
    part = chapter_review.units(packet)[uid]
    full = chapter_review.units(original)[uid]
    import translation_coverage
    item.pop('coverage_cues',None)
    cues=translation_coverage.cues(part['source_text'],part['proposed_translation'])
    if cues:item['coverage_cues']=cues
    item['target_version'] = check_targets.version(packet['check_stage'], item['id'],
                                                   part['proposed_translation'], packet['_sources'][uid]['source_sha256'])
    packet['_candidate_edits'] = {uid: [(a-left[2], b-left[2], new) for a, b, new in edits
                                       if left[2] <= a < b <= right[2]]}
    _versions(packet)
    packet['window_scope'].update(current_cp=[left[2], right[2]], target_cp=[left[3], right[3]])
    # Give boundary sentences without changing the ranges eligible for approval.
    inside = [r[0] for r in packet['_scene_index'][uid].get('inside', [])]
    fields = [('source_text', 0), ('proposed_translation', 3)]
    context = {}
    for side, edge in [('previous', left), ('next', right)]:
        if edge[0] in inside or edge[0] in (0, len(full['source_text'])):
            continue
        context[side] = {}
        for field, n in fields:
            remaining = (full[field][bounds[0][n]:edge[n]] if side == 'previous'
                         else full[field][edge[n]:bounds[1][n]])
            a, b = _ranges(remaining, {side})
            context[side][field] = remaining[a:b]
        part.get('boundary', {}).pop(side, None)
    if context:
        part['fragment_context'] = context
    neighbors = set(part.get('boundary', {}).values())
    packet['readonly_context'] = [dict(c, units=kept) for c in packet['readonly_context']
                                  if (kept := [r for r in c['units'] if r['unit_id'] in neighbors])]
    # Exact proof quotations are immutable, in original coordinates. Avoid
    # transferring claims attached only to some other part of a long unit.
    def relevant(p):
        return any(e['unit_id'] == uid and (e.get('ambiguous') or
                   e['start_cp'] < right[0] and left[0] < e['end_cp'])
                   for e in p['support'] + p['counter'])
    if 'proof_ids' in item:
        def in_scene(p):
            return all(e['unit_id'] != uid or (not e.get('ambiguous') and
                       bounds[0][0] <= e['start_cp'] < e['end_cp'] <= bounds[1][0])
                       for e in p['support'] + p['counter'])
        item['proof_ids'] = [k for k in item['proof_ids'] if relevant(packet['proofs'][k])
                             and (not inside or in_scene(packet['proofs'][k]))]
    prior = item.get('prior_objection')
    if prior and prior['evidence']['quote'] not in part['source_text']:
        item.pop('prior_objection')
    evidence = check_evidence.select(packet, [item])
    needed = {uid} | evidence | neighbors
    packet['_scene_read'] = [key for key in packet['_scene_read'] if key in needed]
    packet['window_scope'].update(lookup_ids=packet['_scene_read'],
                                  required_source_ids=[k for k in packet['_sources'] if k in needed])
    packet['_window_basis'] = {k: v for k, v in packet['_window_basis'].items() if k in needed}
    scene_analysis.relevant(packet, part['source_text'])
    packet['output_contract'] += '\n只判斷 source_cp 所列片段，fragment_context 唯讀。changes 與回覆的 start_cp 以本片起點為零。proofs 的位置為原區塊座標。'


def repair_input(whole, uid):
    """Use the same evidence boundary for a newly repaired version.

    The repair has a different write basis from a candidate. Do not carry
    the latter's version, approval token or proposed replacement into verify.
    """
    item = next(i for i in whole['check_items'] if i.get('unit_id') == uid)
    packet = scope(whole, [item])
    for key in ('_check_review', '_checked_candidates', '_check_anchors', '_check_zones',
                '_candidate_edits', '_check_dependencies', '_fact_review', '_fact_entities',
                'output_contract_version', '_pipeline_check', 'check_stage', 'check_items'):
        packet.pop(key, None)
    row = chapter_review.units(packet)[uid]
    for field in ('translation', 'editable_translation', 'proposed_translation', 'changes'):
        row.pop(field, None)
    packet['proofs'] = {k: dict(support=p['support'], counter=p['counter'])
                        for k, p in packet['proofs'].items()}
    packet['window_scope']['coverage'] = '只驗證 resolution_context 指定的譯文，前後文與引句唯讀。'
    return packet


def repair_view(packet, context, stage):
    uid = context['unit_id']
    proposed = context['proposed_translation']
    source = packet['_sources'][uid]
    before = context['current_translation']
    # Local replacements have unique ranges; use a single verified
    # enclosing change for a legacy result lacking the individual edits.
    edits = context.get('verified_edits')
    scoped = 'authorized_spans' in context
    if scoped:
        import repair_scope
        scope_rows = repair_scope.project(context, source['text'])
    view = dict(unit_id=uid, proposed_translation=proposed,
                target_version=check_targets.version(stage, 'unit:'+uid, proposed, source['source_sha256']),
                changes=check_targets.changes(before, proposed, edits, stage))
    if scoped:
        view['repair_scope'] = scope_rows
        objections = [dict(unit_id=uid, quote=d['evidence']['quote'])
                      for votes in context.get('prior_checks', {}).values() for d in votes
                      if d['verdict'] != 'approved' and d['evidence']['unit_id'] == uid]
        if objections:
            view['prior_objections'] = objections
    elif stage == 'audit':
        view['current_translation'] = before
    else:
        issues = [dict(reason=d['reason'], evidence=d['evidence'])
                  for decisions in context['prior_checks'].values() for d in decisions
                  if d['verdict'] != 'approved']
        if issues:
            view['issues'] = issues
    if context.get('name_alignment'):
        view['name_alignment'] = context['name_alignment']
    row = chapter_review.units(packet)[uid]
    row['proposed_translation'] = proposed
    packet['automatic_flags'] = _flags(row)
    packet['resolution_context'] = view
    if scoped:
        packet['output_contract'] += (
            '\nrepair_scope 是本次指定修正的完整清單。prior_objections 僅是先前疑點的原文引句，不能用來限定可改位置。'
            '逐項核對 instruction、原文依據與改前後文字，指派本身不保證修正正確。'
            'part 為區塊內段號，從 1 起算。source_cp 為對齊原文範圍，alignment 的 unit、epub_part 各表示整區塊、段落，帶 _quote 表示另有段內引句。'
            'current_cp、target_cp 分別對應現稿 before、修正稿 after，皆從零起算，右端不含。'
            '獨立核對完整 proposed_translation、支持與反證，不要替其他版本背書。')
        return
    packet['output_contract'] += '\n' + ('比對現稿與修正稿。same_text 為同稿；changes 的 before 是 target_cp 改動前的舊字，無法對齊時附 current_translation 全文。' if stage == 'audit'
        else '只複查本次 proposed_translation 是否保留完整原意與解決疑點。')
    packet['output_contract'] += '核對每處變動及支持、反證，不要替其他版本背書。'
