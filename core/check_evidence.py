"""Select primary evidence by position, not by the spelling of a character's name."""
import copy
import json

import fact_projection
import scene_analysis
from input_integrity import InputBlocked
from store import Conflict


def zones(index):
    # Keep the opening heading with its chapter. Apart from this, a change
    # of scene, a selection gap or a disclosure starts a new reading zone.
    out = {}
    previous = None
    zone = 0
    for uid, entry in index.items():
        title = (previous and previous['reason'] == '章首' and
                 entry['reason'] == '獨立區塊之後' and not previous.get('inside'))
        if (not previous or entry['chapter'] != previous['chapter'] or entry['disclosure']
                or entry.get('inside') or previous.get('inside')
                or (entry['scene'] != previous['scene'] and not title)):
            zone += 1
        out[uid] = zone
        previous = entry
    return out


def _cite(sources, evidence):
    key, quote = evidence['unit_id'], evidence['quote']
    text = sources.get(key, {}).get('text', '')
    start = evidence.get('start_cp')
    if start is None:
        # The v2 contract did not distinguish equal occurrences. Do not
        # manufacture a coordinate or a person identity in that case.
        start = text.find(quote)
        if start >= 0 and text.rfind(quote) != start:
            return dict(unit_id=key, quote=quote, ambiguous=True)
    end = evidence.get('end_cp', start + len(quote))
    if not 0 <= start < end <= len(text) or text[start:end] != quote:
        raise Conflict('必要證據已無法對回原文位置，沒有送交模型')
    return dict(unit_id=key, start_cp=start, end_cp=end, quote=quote)


def _earlier(store, snap):
    """A retry may reread the original counterquote, never another run's conclusions.

    No broadened selection, cross-book or cross-chapter search. Only the latest
    review of the same source with identical evidence positions is considered.
    """
    if not snap.get('_reused_units') or not snap.get('_book'):
        return
    if not store.db.execute("SELECT 1 FROM sqlite_master WHERE name='pipeline_chapters'").fetchone():
        return
    for chapter in snap['draft_chapters']:
        prior = store.db.execute("""SELECT r.snapshot,r.data FROM chapter_reviews r
            JOIN pipeline_chapters c ON c.review=r.id
            WHERE r.book=? AND c.chapter=? AND c.stage='done' AND r.id!=?
            ORDER BY r.created DESC LIMIT 1""",
            (snap['_book'], chapter['chapter'], snap['_check_review'])).fetchone()
        if not prior:
            continue
        origin = json.loads(prior[0])
        if origin.get('_reference_pins') or origin.get('_volume_grant'):
            continue
        for row in json.loads(prior[1]).get('scene_evidence', []):
            refs = row.get('support', []) + row.get('counter', [])
            if not row.get('counter') or not row.get('support'):
                continue
            if all(r['unit_id'] in snap['_sources'] and
                   snap['_sources'][r['unit_id']]['source_sha256'] ==
                   origin.get('_sources', {}).get(r['unit_id'], {}).get('source_sha256')
                   for r in refs):
                yield row


def _identity(ev):
    return (ev['unit_id'], ev.get('start_cp'), ev.get('end_cp'), ev['quote'])


def prepare(store, snap, original, data):
    """Freeze one compact catalog. Every child window selects by obligation ID."""
    idx = copy.deepcopy(original.get('_scene_index')) or scene_analysis.index(original, store)
    # A late reveal can also occur *inside* a grouped EPUB unit. Only
    # source/draft alignment spans can supply an enforceable cut here.
    for key, entry in idx.items():
        source = snap['_sources'][key]
        for part in source.get('part_alignment', {}).get('spans', [])[1:]:
            a, b = part['source_cp']
            if a and scene_analysis.HINT.search(source['text'][a:b]) and not any(
                    e[0] == a for e in entry.get('inside', [])):
                entry.setdefault('inside', []).append((a, entry['scene'], '身分揭露'))
    if set(idx) != set(snap['_sources']):
        raise Conflict('核對範圍與原文目錄不一致')
    snap['_scene_index'] = idx
    zone = snap['_check_zones'] = zones(idx)
    catalog = snap['proofs'] = {}
    index, linked = {}, {}
    facts = data.get('fact_graph') or {}
    entities = {e['id']: e for e in data['entity_graph']['entities']}
    snap['_fact_entities'] = list(entities.values())
    # Only dependency maps are needed when recording a rejection. No
    # generated summary, confidence or rationale is passed on to the auditor.
    if facts:
        snap['_check_dependencies'] = {k: v for k, v in facts.items() if k in
                                       ('entity_dependencies', 'alias_claims', 'relation_claims', 'alias_bindings')}

    def add(support, counter=(), claim=None):
        proof = {'support': [_cite(snap['_sources'], e) for e in support],
                 'counter': [_cite(snap['_sources'], e) for e in counter]}
        if claim:
            proof['claim'] = {k: claim[k] for k in ('id', 'kind', 'subject', 'object', 'statement')}
        identity = (tuple(map(_identity, proof['support'])), tuple(map(_identity, proof['counter'])),
                    claim['id'] if claim else '')
        if identity in index:
            return index[identity]
        ref = 'p' + str(len(catalog) + 1)
        index[identity] = ref
        catalog[ref] = proof
        for e in proof['support'] + proof['counter']:
            linked.setdefault(e['unit_id'], set()).add(ref)
        return ref

    evidence = {e['id']: e for e in facts.get('evidence', [])}
    counters = {r['claim_id']: r['evidence_refs'] for r in data.get('counter_evidence', [])}
    claims = {c['id']: add([evidence[ref] for ref in c['evidence_refs']],
                           [evidence[ref] for ref in counters.get(c['id'], [])], c)
              for c in facts.get('claims', [])}
    for link in data.get('text_dependencies', []):
        linked.setdefault(link['unit_id'], set()).update(claims[k] for k in link['claim_refs'] if k in claims)
    trace = [key for key, proof in catalog.items() if proof['counter']]
    for row in (*data.get('scene_evidence', []), *_earlier(store, snap)):
        if row.get('counter') and row.get('support'):
            # Includes objections from intermediate windows even if the
            # reducer dropped the disputed claim from the chapter summary.
            quotes = (tuple(map(_identity, row['support'])), tuple(map(_identity, row['counter'])))
            if any((tuple(map(_identity, catalog[k]['support'])), tuple(map(_identity, catalog[k]['counter']))) == quotes
                   for k in trace):
                continue
            proof_id = add(row['support'], row['counter'])
            if proof_id not in trace:
                trace.append(proof_id)
    for item in snap['check_items']:
        refs = set()
        unit = item.get('unit_id')
        if unit:
            refs.update(linked.get(unit, set()))
        else:
            value = item['value']
            if value.get('evidence'):
                refs.add(add([value['evidence']]))
            if not facts:
                names = [value[k] for k in ('entity_id', 'subject_id', 'object_id') if k in value]
                for person in names:
                    refs.add(add([entities[person]['evidence']]))
                if names:
                    item['entity_refs'] = names
        if facts:
            view, required = fact_projection.project(facts, [item], list(entities.values()))
            refs.update(claims[c['id']] for c in view['claims'])
            if required and not unit:
                item['entity_refs'] = [e['id'] for e in required]
        quoted = {_identity(e) for ref in refs for e in catalog[ref]['support']}
        for ref in trace:
            if ('claim' not in catalog[ref] and
                    any(_identity(e) in quoted for e in catalog[ref]['support'])):
                refs.add(ref)
        if unit:
            # A late reveal may disprove an identity in the graph. It is
            # not permission to disclose that identity to an earlier scene.
            refs = {ref for ref in refs if all(zone[e['unit_id']] == zone[unit]
                    for e in catalog[ref]['support'] + catalog[ref]['counter'])}
        if refs:
            item['proof_ids'] = [ref for ref in catalog if ref in refs]


def rows(snap, item):
    for key in item.get('proof_ids', []):
        proof = snap['proofs'][key]
        yield from proof['support']
        yield from proof['counter']


def group(snap, item):
    if item['kind'] == 'unit':
        return (snap['_check_zones'][item['unit_id']],)
    # A cross-scene graph question gets just its exact proof, isolated
    # from prose checks. It does not unlock source lookup in those scenes.
    keys = {r['unit_id'] for r in rows(snap, item)}
    if any(snap['_scene_index'][k].get('inside') for k in keys):
        return ()  # Evidence only. No internal-scene prose or unrestricted lookup.
    return tuple(sorted({snap['_check_zones'][key] for key in keys}))


def select(packet, items):
    selected = {key for item in items for key in item.get('proof_ids', [])}
    packet['proofs'] = {key: v for key, v in packet['proofs'].items() if key in selected}
    wanted = {ref for item in items for ref in item.get('entity_refs', [])}
    packet['readonly_graph'] = [
        {k: e[k] for k in ('id', 'canonical_source', 'target', 'kind')}
        for e in packet['_fact_entities'] if e['id'] in wanted]
    if len(packet['readonly_graph']) != len(wanted):
        raise InputBlocked('核對所需的人物定義不完整，未省略證據')
    return {e['unit_id'] for item in items for e in rows(packet, item)}
