"""Partition a single audit obligation at verified source and translation boundaries."""
import copy

import chapter_review
import person_context
from input_integrity import InputBlocked


def candidate_edits(before, after, candidate):
    """Recover only positions that reproduce the exact candidate revision."""
    if before == after:
        return []
    edits = []
    positions = candidate.get('patch_positions', [])
    patches = candidate.get('finding', {}).get('patches', [])
    if positions and len(positions) != len(patches):
        return None
    for index, patch in enumerate(patches):
        old = patch['before']
        if not old or (not positions and before.count(old) != 1):
            return None
        start = positions[index] if positions else before.index(old)
        if type(start) is not int or start < 0 or not before.startswith(old, start):
            return None
        edits.append((start, start + len(old), patch['after']))
    edits.sort()
    if any(a[1] > b[0] for a, b in zip(edits, edits[1:])):
        return None
    rebuilt = before
    for start, end, new in reversed(edits):
        rebuilt = rebuilt[:start] + new + rebuilt[end:]
    return edits if rebuilt == after else None


def packets(snapshot, item, config, fits):
    uid = item['unit_id']
    row = chapter_review.units(snapshot)[uid]
    source = snapshot['_sources'][uid]
    fields = ('source_text', 'translation', 'editable_translation', 'proposed_translation')
    edits = snapshot.get('_candidate_edits', {}).get(uid)
    if row['proposed_translation'] == row['editable_translation']:
        edits = []
    if edits is None:
        raise InputBlocked('候選稿缺少可驗證的修改位置，無法分片核對')
    spans = source.get('part_alignment', {}).get('spans', [])
    cuts = [(0, 0, 0, 0)]
    ends = [0, 0, 0]
    for span in spans:
        for i, key in enumerate(('source_cp', 'draft_cp', 'editable_cp')):
            a, b = span[key]
            if a != ends[i] or not a <= b <= len(row[fields[i]]):
                raise InputBlocked('原譯文對齊位置不連續')
            ends[i] = b
        pos = ends[2]
        if any(start < pos < end for start, end, _ in edits):
            continue
        delta = sum(len(new) - (end - start) for start, end, new in edits if end <= pos)
        cuts.append((*ends, pos + delta))
    if len(cuts) < 2 or cuts[-1] != tuple(len(row[k]) for k in fields):
        raise InputBlocked('單一核對區塊超過預算，缺少完整的原譯文對齊')
    import check_targets
    breaks = ({r[0] for r in snapshot['_scene_index'][uid].get('inside', [])}
              if check_targets.modern(snapshot) else set())
    if not breaks <= {c[0] for c in cuts}:
        raise InputBlocked('候選跨越場景或揭露界線，無安全對齊位置，沒有拆散改稿')
    borders = sorted({0, len(cuts)-1, *(n for n, cut in enumerate(cuts) if cut[0] in breaks)})

    def build(left, right, bounds):
        packet = copy.deepcopy(snapshot)
        part = chapter_review.units(packet)[uid]
        for i, field in enumerate(fields):
            part[field] = row[field][left[i]:right[i]]
        part.pop('draft_signals', None)
        part.pop('name_consistency_context', None)
        packet['_sources'][uid] = dict(source, text=part['source_text'])
        packet['_sources'][uid].pop('part_alignment', None)
        packet.pop('_candidate_edits', None)
        # Keep required cross-unit fact context and its evidence available.
        packet['_fragment_choices_basis'] = packet.get('_occurrence_choices', [])
        packet['_occurrence_choices'] = [r for r in packet['_fragment_choices_basis']
            if r['unit_id'] != uid or left[0] <= r['start_cp'] and r['end_cp'] <= right[0]]
        check_id = f"part:{uid}:{left[0]}-{right[0]}:{left[2]}-{right[2]}"
        packet['check_items'][0]['id'] = check_id
        if packet.get('fact_context'):
            import fact_projection
            packet['fact_context'],packet['readonly_graph']=fact_projection.project(
                snapshot['fact_context'],[item],snapshot['readonly_graph'],{uid:(left[0],right[0])})
        packet['window_scope'].update(check_ids=[check_id], source_cp=[left[0],right[0]])
        if check_targets.modern(packet):
            import check_windows
            check_windows.fragment(packet,snapshot,left,right,edits,bounds)
        else:
            packet['output_contract'] += '\n只核對此片段的原文、初稿與候選稿。請使用片段的 check_items id，引用本片段原文。'
        person_context.attach(None, None, packet, packet['check_stage'])
        return packet
    result = []
    first = 0
    while first < len(cuts) - 1:
        stop = next(i for i in borders if i > first)
        bounds = (cuts[max(i for i in borders if i <= first)], cuts[stop])
        lo, hi = first + 1, stop
        best = None
        while lo <= hi:
            mid = (lo + hi) // 2
            packet = build(cuts[first], cuts[mid], bounds)
            if fits(packet, config):
                best = (mid, packet)
                lo = mid + 1
            else:
                hi = mid - 1
        if best is None:
            raise InputBlocked('單一對齊片段及必要證據超過核對預算')
        first, packet = best
        result.append(packet)
    return result


def combine(parent, ids, decisions, target_hash):
    priority = {'approved': 0, 'uncertain': 1, 'rejected': 2}
    parts = [decisions.pop(key) for key in ids]
    worst = max(parts, key=lambda part: priority[part['verdict']])
    decisions[parent] = dict(worst, id=parent, target_hash=target_hash, fragment_decisions=parts)
    import name_policy
    policies = [p['name_policy'] for p in parts if p.get('name_policy')]
    if policies and all(p['version']==name_policy.VERSION for p in policies):
        decisions[parent]['name_policy']=dict(version=name_policy.VERSION, target_hash=target_hash,
                                               rules=[k for p in policies for k in p['rules']])
