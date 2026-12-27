"""Paragraph-local lexical checks. A draft correspondence grants no naming rights."""
from collections import Counter, defaultdict
import json
import re

from review_alignment import ranges
from review_context import digest
from segmentation import MARKER
from term_forms import complete_name


def paragraphs(unit, text, normalized=False):
    anchors = unit.get('boundaries', [])
    if not anchors:
        return [(0, len(text))]
    if [m.group() for m in MARKER.finditer(text) if m.group() in anchors] != anchors:
        return None
    return [(x, y) if normalized else (a, b)
            for a, b, x, y in ranges(unit, text, set(anchors))]


def context(store, unit, text, rules, normalized):
    """Read the selected version and local observations, never the book-wide ledger."""
    source = unit['source_text']
    spans = paragraphs(unit, source, normalized)
    target = paragraphs(unit, text)
    selected = None
    observed = defaultdict(set)
    eligible = defaultdict(set)
    for rule in rules:
        if any(e['unit_id'] == unit['id'] for e in rule['eligible_mentions']):
            eligible[rule['target']].add((rule['review_id'], rule.get('local_entity')))
    if rules and unit.get('selected'):
        row = store.db.execute('SELECT text FROM revisions WHERE id=? AND unit=?',
                               (unit['selected'], unit['id'])).fetchone()
        if row:
            selected = row[0]
        for review in sorted({review for ids in eligible.values() for review, _ in ids}):
            row = store.db.execute("SELECT json_extract(data,'$.entity_graph') FROM chapter_reviews WHERE book=? AND id=?",
                                   (unit['book'], review)).fetchone()
            if not row or not row[0]:
                continue
            graph = json.loads(row[0])
            people = {e['id']: e for e in graph['entities'] if e['kind'] == 'person'}
            for person in people.values():
                word = person['canonical_source']
                if word in source:
                    observed[word].add((review, person['id'], person['target']))
            for alias in graph['aliases']:
                ev = alias.get('evidence', {})
                word = alias['source']
                quote = ev.get('quote', '')
                if (alias['entity_id'] in people and ev.get('unit_id') == unit['id']
                        and word in quote and source.count(quote) == 1):
                    observed[word].add((review, alias['entity_id'], alias['target']))
    local = {}
    for word, rows in observed.items():
        if len(rows) == 1:
            review, entity, name = next(iter(rows))
            if name not in eligible or eligible[name] == {(review, entity)}:
                local[word] = name
    prior = paragraphs(unit, selected) if selected is not None else None
    return dict(source=spans, target=target, prior=prior, selected=selected,
                observed=local, eligible=sorted(eligible))


def frozen(store, snapshot, unit, text):
    """Bind paragraph geometry to the full check. Never read live data on re-slicing."""
    if not snapshot.get('_pipeline_check') or 'editable_translation' not in unit:
        return None
    key = unit['unit_id']
    raw = snapshot['_sources'][key]
    base = unit['editable_translation']
    basis = digest([key, unit['source_text'], base, text])
    if store is not None:
        import understanding
        original = store.unit(key)
        if (not original.get('boundaries') or original['selected'] != unit.get('revision')
                or understanding.plain(original) != unit['source_text']):
            return None
        scope = context(store, original, text, snapshot['_machine_name_rules'], True)
        if scope.pop('selected') != base:
            scope.update(prior=None, observed={})
        # The draft is already bound by the window. Store offsets and clues
        # only, without mutating the source snapshot shared with older jobs.
        snapshot['_sources'][key] = dict(raw, name_scope=dict(basis=basis, scope=scope))
    else:
        saved = raw.get('name_scope', {})
        if saved.get('basis') != basis:
            return None
        scope = saved['scope']
    return dict(scope, selected=base)


def occurrences(text, words):
    if words:
        pattern = '|'.join(re.escape(s) for s in sorted(words, key=lambda s: (-len(s), s)))
        for m in re.finditer(pattern, text):
            if complete_name(text, m.group(), m.start()):
                yield m


def compare(view, source, text, scope):
    """Keep positions absolute. Never offset a missing name with another paragraph."""
    mentions = view['mentions']
    if not mentions:
        return view
    if not scope['source'] or not scope['target']:
        view.update(state='needs_alignment', position_review=sorted({m['source'] for m in mentions}),
                    invalid_boundaries=True, order_candidates=[])
        return view
    known = defaultdict(set)
    for m in mentions:
        known[m['source']].update(m['targets'])
    observed = scope['observed']
    words = set(known) | set(observed)
    coverage = {(m['start_cp'], m['end_cp']) for m in mentions}
    hits = view['target_mentions']
    failures = {}
    excluded = []
    matched = []
    preceding = {}
    missing, extra = {}, {}
    for i, ((a, b), (x, y)) in enumerate(zip(scope['source'], scope['target'], strict=True)):
        local = [m for m in mentions if a <= m['start_cp'] < b]
        actual = [h for h in hits if x <= h['start_cp'] < y]
        prior = None
        if scope['prior']:
            p, q = scope['prior'][i]
            prior = scope['selected'][p:q]
        clues = defaultdict(list)
        for m in occurrences(source[a:b], words):
            word = m.group()
            # Only an unchanged, isolated local correspondence can be set
            # aside. Never use an unapproved alias to satisfy a required name.
            name = observed.get(word)
            if (not name or prior is None or prior.count(name) != 1 or text[x:y].count(name) != 1
                    or word in known and known[word] != {name}):
                continue
            clues[name].append(dict(source=word, start_cp=a+m.start(), end_cp=a+m.end()))
        grounded = {name: rows[0] for name, rows in clues.items() if len(rows) == 1}
        expected = Counter(t for m in local for t in m['targets'])
        kept = []
        for h in actual:
            name = h['text']
            clue = grounded.get(name)
            if clue and name in scope['eligible'] and not expected[name] and (clue['start_cp'], clue['end_cp']) not in coverage:
                excluded.append(dict(h, paragraph=i, observation=clue, status='outside_rule'))
            else:
                kept.append(h)
        counts = Counter(h['text'] for h in kept)
        # Also check a previously grounded name when its companion has
        # been edited away. A preceding actor is a clue, never a verdict.
        for m in occurrences(text[x:y], set(preceding) - set(counts)):
            # An actor outside the applicable rules may be known only by
            # another spelling here. A previous paragraph alone is not
            # grounds to flag a name already in this unchanged paragraph.
            if m.group() not in scope['eligible'] and prior == text[x:y]:
                continue
            if (any(observed.get(hit.group()) == m.group() for hit in occurrences(source[a:b], words))
                    or any(h['start_cp'] < x+m.end() and h['end_cp'] > x+m.start() for h in actual)):
                continue
            kept.append(dict(text=m.group(), start_cp=x+m.start(), end_cp=x+m.end()))
            counts[m.group()] += 1
        ordered = all(len(m['targets']) == 1 for m in local) and [
            m['targets'][0] for m in local] == [h['text'] for h in kept]
        if ordered:
            matched.extend(dict(mention_id=m['id'], target_start_cp=h['start_cp'],
                                target_end_cp=h['end_cp']) for m, h in zip(local, kept))
            preceding = grounded
            continue
        for name in counts.keys() | expected.keys():
            if counts[name] != expected[name]:
                dest = missing if counts[name] < expected[name] else extra
                row = dest.setdefault(name, dict(expected=0, observed=0))
                row['expected'] += expected[name]
                row['observed'] += counts[name]
        different = {t for t in counts.keys() | expected.keys() if counts[t] != expected[t]}
        # Keep all ambiguous repeated spans. Drop only unambiguous matches
        # whose relative order also agrees after removing count discrepancies.
        common = [t for m in local for t in m['targets'] if t not in different]
        in_order = common == [h['text'] for h in kept if h['text'] not in different]
        for name in sorted(counts.keys() | expected.keys()):
            if name not in different and in_order and all(len(m['targets']) == 1 for m in local):
                continue
            refs = [m for m in local if name in m['targets']]
            spellings = {m['source'] for m in refs} or {s for s, ts in known.items() if name in ts}
            if not spellings:
                spellings = {preceding[name]['source']}
            for word in sorted(spellings):
                item = failures.setdefault(word, dict(source=word, targets=set(), mentions={}, hits={}))
                item['targets'].add(name)
                for m in refs:
                    if m['source'] == word:
                        item['mentions'][m['id']] = dict(m, paragraph=i, target_range=[x, y])
                for h in kept:
                    if h['text'] != name:
                        continue
                    hit = dict(h, paragraph=i, source_range=[a, b])
                    if name in preceding:
                        hit['preceding_occurrence'] = preceding[name]
                    if prior is not None:
                        before = prior.count(name)
                        hit['draft_status'] = ('added' if not before else
                            'present' if before == counts[name] == 1 else 'ambiguous')
                    hit['rule_hashes'] = sorted({d for m in mentions if name in m['targets']
                                                 for d in m['rule_hashes']})
                    item['hits'][h['start_cp']] = hit
        preceding = grounded
    issues = []
    for item in failures.values():
        targets = sorted(item['targets'])
        reasons = []
        if any(t in missing for t in targets):
            reasons.append('對應段落缺少適用稱呼')
        if any(t in extra for t in targets):
            reasons.append('對應段落有額外稱呼，須依前後文核對指代與施受角色')
        issues.append(dict(source=item['source'], targets=targets, kind='name_alignment',
            alignment_state='needs_alignment', target_hash=view['target_hash'],
            reason='；'.join(reasons) or '段內稱呼順序或對象不明，須逐次核對',
            mentions=list(item['mentions'].values()), target_mentions=list(item['hits'].values())))
    view.update(state='needs_alignment' if issues else 'partial_surface_coverage' if excluded
                else 'surface_sequence_matches', scoped_findings=issues, missing=missing, extra=extra,
                outside_rule=excluded, order_candidates=matched)
    return view
