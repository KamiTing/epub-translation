"""Position-specific dependencies of a translation on an understanding claim."""
from collections import defaultdict
from review_context import digest

INSTRUCTION = ('另列 text_dependencies:[{unit_id,evidence,claim_refs}]，只列譯法確實依賴身分或關係的原文位置'
               '（含未改稿的代詞、稱呼）。evidence 是該段唯一逐字引句，重複時加 start_cp、end_cp。'
               'claim_refs 引用本次 claims。單純提及同人不算，無依賴填 []。')


def validate(rows, sources, facts):
    """Only connect a claim to a real, unambiguous span in the same input."""
    if not isinstance(rows, list) or len(rows) > 100:
        raise ValueError('譯法相依位置格式不符或超過上限')
    ids = {c['id'] for c in facts['claims']}
    positions = defaultdict(set)
    for item in rows:
        required = {'unit_id', 'evidence', 'claim_refs'}
        if not isinstance(item, dict) or set(item) not in (required, required | {'start_cp', 'end_cp'}):
            raise ValueError('譯法相依欄位不符')
        unit, quote, refs = item['unit_id'], item['evidence'], item['claim_refs']
        if not isinstance(unit, str) or unit not in sources or not isinstance(quote, str) or not 0 < len(quote) <= 6000 or not quote.strip():
            raise ValueError('譯法相依位置缺少指定區塊的原文')
        if not isinstance(refs, list) or not refs or not all(isinstance(k, str) and k in ids for k in refs) or len(refs) != len(set(refs)):
            raise ValueError('譯法相依主張無效或重複')
        text = sources[unit]['text']
        if 'start_cp' in item:
            start, end = item['start_cp'], item['end_cp']
        else:
            start = text.find(quote)
            if start != text.rfind(quote):
                raise ValueError('譯法相依引句重複，須指定原文位置')
            end = start + len(quote)
        if (type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text)
                or text[start:end] != quote):
            raise ValueError('譯法相依位置與原文不符')
        positions[unit, start, end].update(refs)
    return [dict(unit_id=unit, start_cp=a, end_cp=b, claim_refs=sorted(refs))
            for (unit, a, b), refs in positions.items()]


def merge(plan, records, result):
    """Walk the synthesis DAG by qualified IDs. Bare IDs recur in each window."""
    mapping = {}
    for node, _, answer in records:
        for item in answer.get('analysis_coverage', []):
            key = item['source_claim_id']
            if item['disposition'] == 'carried':
                mapping[key] = (node, item['claim_refs'], None)
            else:
                code = ('analysis-deferred:' if item['disposition'] == 'deferred' else 'unsupported:')
                mapping[key] = (node, [], code + digest([plan, node, key]))
    final_ids = {c['id'] for c in result['fact_graph']['claims']}
    links = []
    for node, _, answer in records:
        for link in answer.get('text_dependencies', []):
            missing, refs, seen = set(), set(), set()
            stack = [(node, ref) for ref in link['claim_refs']]
            while stack:
                current, ref = stack.pop()
                if (current, ref) in seen:
                    continue
                seen.add((current, ref))
                if current == 'final' and ref in final_ids:
                    refs.add(ref)
                    continue
                key = 'task' + current + ':claim:' + ref
                if key not in mapping:
                    missing.add('unmapped:' + key)
                    continue
                parent, targets, held = mapping[key]
                if held:
                    missing.add(held)
                stack.extend((parent, target) for target in targets)
            resolved = dict(link, claim_refs=sorted(refs))
            if missing or not refs:
                resolved['unresolved'] = sorted(missing) or ['unmapped:cycle']
            links.append(resolved)
    if links:
        result['text_dependencies'] = links


def project(data, selected, origin):
    for link in data.get('text_dependencies', []):
        if link['unit_id'] not in selected:
            continue
        if origin:
            # A carried text may be combined with a different graph, also named c1.
            detached = ['carry:' + origin + ':claims:' + ref for ref in link['claim_refs']]
            link = dict(link, claim_refs=[], unresolved=link.get('unresolved', []) + detached)
        yield link


def blocked(links, approved):
    held = defaultdict(list)
    for link in links:
        refs = sorted(set(link['claim_refs']) - approved)
        if refs or link.get('unresolved'):
            held[link['unit_id']].append(dict(link, claim_refs=refs))
    return dict(held)


def from_patches(links, grouped, graph, facts, sources):
    """A new, uniquely mapped full name needs its identity even if the model omitted the link."""
    from fact_refs import alias_claim
    identities = {c['id'] for c in facts['claims'] if c['kind'] in ('identity','same_person')}
    terms = defaultdict(list)
    for item in graph['entities']:
        if item['kind']=='person':
            refs = identities.intersection(facts['entity_dependencies'][item['id']])
            if refs:
                terms[item['target']].append((item['canonical_source'],refs))
    for item in graph['aliases']:
        ref = alias_claim(facts,item)
        if ref:
            terms[item['target']].append((item['source'],{ref}))
    for key, edits in grouped.items():
        text = sources[key]['text']
        for _, _, patch in edits:
            quote = patch['evidence']
            a = text.find(quote)
            if a < 0 or a != text.rfind(quote):
                continue
            b = a + len(quote)
            if any(v['unit_id']==key and v['start_cp']<b and a<v['end_cp'] for v in links):
                continue
            refs = set()
            for name, entries in terms.items():
                if (len(entries)!=1 or len(name)<2 or name in patch['before'] or name not in patch['after']
                        or entries[0][0] in quote):
                    continue
                refs.update(entries[0][1])
            if refs:
                links.append(dict(unit_id=key, start_cp=a, end_cp=b, claim_refs=sorted(refs), derived='inserted_name'))


def visibility(snapshot, result, visible):
    import evidence_visibility
    from input_integrity import InputBlocked
    for link in result.get('text_dependencies', []):
        source = snapshot['_sources'][link['unit_id']]['text']
        evidence = dict(link,quote=source[link['start_cp']:link['end_cp']])
        if not evidence_visibility.covers(snapshot,visible,evidence):
            raise InputBlocked('譯法相依位置尚未交付，請先補讀原文')
