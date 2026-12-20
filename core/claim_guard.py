"""Offline publication checks for addressable claims. Never rewrite a receipt."""
import json
import re
import unicodedata


# Match the longest title first. A deputy and a principal are different roles.
_TITLES = {
    '専務取締役': '專務', '專務董事': '專務', '専務': '專務', '專務': '專務',
    '常務取締役': '常務', '常務董事': '常務', '常務': '常務',
    '副社長': '副社長', '社長': '社長', '副會長': '副會長', '副会長': '副會長',
    '會長': '會長', '会長': '會長', '副董事長': '副董事長', '董事長': '董事長',
    '副部長': '副部長', '部長': '部長', '課長': '課長', '副校長': '副校長', '校長': '校長',
}
_TITLE = re.compile('|'.join(sorted(_TITLES, key=len, reverse=True)))
_PAST = re.compile(r'(?:原任|原為|前任|曾任|前|元|以前是|曾是|過去是|先代の?|当時の?)$')
_NOW = re.compile(r'(?:現任|現為|接任|新任|現|就任|如今是|現在の?)$')
_NEG = re.compile(r'(?:並非|不是|不曾擔任|未曾擔任|非)$')
_MODAL = re.compile(r'可能|或許|疑似|かもしれ|らしい|だろう|と噂|という噂')
_NUM = re.compile(r'(?<![\d.])\d+(?:\.\d+)?(?![\d.])')


def roles(text):
    for m in _TITLE.finditer(text):
        before, after = text[:m.start()], text[m.end():]
        past = _PAST.search(before) or re.match('だった|であった|を務めていた', after)
        current = _NOW.search(before) or re.match('にな|に就任|を引き継|です|を務めている', after)
        negative = _NEG.search(before) or re.match('ではな|じゃな|でな', after)
        yield (_TITLES[m.group()], 'past' if past else 'current' if current else '',
               bool(negative))


def _check(text, quotes, *, explicit=False):
    """A lexical match is necessary for these fields, never a positive vote."""
    if not quotes:
        return '缺少直接引句'
    if explicit and all(_MODAL.search(q) for q in quotes) and not _MODAL.search(text):
        return '推測被寫為明示'
    proof = [r for q in quotes for r in roles(q)]
    for title, when, negative in roles(text):
        candidates = [r for r in proof if r[0] == title]
        if not candidates:
            return '職稱不符' if proof else '缺少職稱依據'
        if not any(n == negative for _, _, n in candidates):
            return '職務否定方向不符'
        if not any(n == negative and (period == when or
                   (not when and period != 'past')) for _, period, n in candidates):
            return '職務時期不符或缺證'
    def numbers(value):
        return set(_NUM.findall(unicodedata.normalize('NFKC', value)))
    stated = numbers(text)
    cited = numbers('\n'.join(quotes))
    if stated and not stated <= cited:
        return '數字與引句不同，需核對單位及換算'
    return ''


def _subject_quotes(quotes, names, people):
    """Do not borrow a title from another named subject in a parallel clause."""
    result = []
    for q in quotes:
        if not any(n in q for n in names):
            continue
        bound = False
        for part in re.split('[、，。；]', q):
            if any(n in part for n in people):
                bound = any(n in part for n in names)
            if bound:result.append(part)
    return result


def inspect(facts, graph):
    """Keep adverse evidence and reasons separate from immutable model output."""
    claims = {c['id']: c for c in facts['claims']}
    people = {e['id']: e for e in graph.get('entities', [])}
    names = {key:{e['canonical_source']} for key,e in people.items()}
    evidence = {e['id']: e['quote'] for e in facts['evidence']}
    for alias in facts.get('alias_bindings', []):
        entity, name, ref = alias['entity_id'], alias['source'], alias['claim_ref']
        if entity not in names or ref not in facts['entity_dependencies'][entity]:
            continue
        proof = claims.get(ref)
        if (proof and proof['kind']=='same_person' and proof['subject']==entity and
                proof['object']==name and proof['certainty']!='hypothesis' and
                all(any(s in evidence.get(k,'') for k in proof['evidence_refs'])
                    for s in (name,people[entity]['canonical_source']))):
            names[entity].add(name)
    all_names = set().union(*names.values())
    issues = []

    def hold(kind, key, reason, refs):
        if reason:
            issues.append(dict(kind=kind, id=key, reason=reason, claim_refs=list(refs)))

    for key, c in claims.items():
        quotes = [evidence[r] for r in c['evidence_refs'] if r in evidence]
        text = c['statement']
        person = people.get(c['subject'])
        if c['kind'] in ('attribute','identity','event') and person and _TITLE.search(text + c['object']):
            quotes = _subject_quotes(quotes, names[c['subject']], all_names)
        reason = _check(text, quotes, explicit=c['certainty'] == 'explicit')
        if not reason and c['kind'] == 'attribute' and c['object'] not in text and _TITLE.search(c['object']):
            reason = _check(c['object'], quotes)
        if c['kind'] == 'relation' and person and c['object'] in people:
            other = people[c['object']]
            a, b = person['canonical_source'], other['canonical_source']
            if a == b or not all(any(n in q for q in quotes for n in names[key])
                                 for key in (c['subject'],c['object'])):
                reason = '關係兩端缺證或同名未消歧'
            # Only explicit directional kinship patterns are decidable locally.
            for role in ('父', '母', '兄', '姊', '弟', '妹'):
                if role in text and any(a+'の'+role+'は'+b in q or b+'は'+a+'の'+role in q for q in quotes):
                    if a+'是'+b+'的'+role in text or person['target']+'是'+other['target']+'的'+role in text:
                        reason = '關係主客方向相反'
        hold('claims', key, reason, [key])

    def derivative(kind, key, text, refs):
        # A summary must not add a new role even if that role appears elsewhere
        # in one of the quoted paragraphs.
        statements = [claims[k]['statement'] for k in refs if k in claims]
        hold(kind, key, _check(text, statements), refs)

    for key, person in people.items():
        derivative('entities', key, person.get('description', ''), facts['entity_dependencies'].get(key, []))
    for s in facts['summary_sentences']:
        derivative('summary', s['id'], s['text'], s['claim_refs'])
    # Temporary spellings and one-off choices cannot authorize a machine name
    # rule for other positions. Older receipts lack an occurrence ledger.
    import name_policy
    pending = facts.get('pending_forms')
    def not_shared(source):
        if pending is None:
            return name_policy.ADDRESS.fullmatch(source)
        return any(i['source']==source or i['source'].startswith(source)
                   and i['source'][len(source):] in name_policy.SUFFIXES for i in pending)
    for key, person in people.items():
        if person.get('kind')=='person' and not_shared(person['canonical_source']):
            hold('entities', key, '暫留或逐處指定不授權發布共用譯名', facts['entity_dependencies'].get(key, []))
    for alias in facts.get('alias_bindings', []):
        if not_shared(alias['source']):
            hold('claims', alias['claim_ref'], '未決別名只供當次確認', [alias['claim_ref']])
    return issues


def blocked(facts, issues):
    ids = set()
    for item in issues:
        if item['kind'] == 'claims':
            ids.add(item['id'])
        elif item['kind'] == 'entities':
            ids.update(facts['entity_dependencies'].get(item['id'], []))
    return ids


def summaries(facts, approved, issues):
    held = {i['id'] for i in issues if i['kind'] == 'summary'}
    return [s for s in facts['summary_sentences']
            if s['id'] not in held and set(s['claim_refs']) <= approved]


def graph_holds(data):
    """Identify unactionable graph items before asking the same question again."""
    from copy import deepcopy
    import fact_memory
    facts = data.get('fact_graph')
    graph = data.get('entity_graph')
    if not facts or not graph:
        return {}
    issues = inspect(facts, graph)
    if not blocked(facts, issues):
        return {}
    safe = deepcopy(graph)
    fact_memory.restrict(safe, facts)
    reasons = {(i['kind'],i['id']):i['reason'] for i in issues}
    result = {}
    for kind in ('entities','claims','aliases','relations'):
        for n, value in enumerate(graph.get(kind, [])):
            if value not in safe[kind]:
                key = value['id'] if kind=='claims' else n
                result[f'{kind}:{key}'] = reasons.get((kind,value.get('id')), '相依主張尚未通過證據核對')
    return result


def held_decision(store, book, item, cache):
    """A historical human acknowledgement cannot grant a new shared rule."""
    for origin in item.get('origins') or [item.get('origin')]:
        if not origin or len(origin)!=4 or origin[0] not in ('pipeline','graph'):
            continue
        kind, source, third, key = origin
        lookup = (kind,source,third)
        if lookup not in cache:
            if kind=='graph':
                row = store.db.execute('SELECT data FROM chapter_reviews WHERE book=? AND id=?',
                                       (book,source)).fetchone()
            else:
                row = store.db.execute('''SELECT r.data FROM pipeline_chapters p JOIN chapter_reviews r
                      ON r.id=p.review WHERE r.book=? AND p.run=? AND p.chapter=?''',
                      (book,source,third)).fetchone()
            cache[lookup] = graph_holds(json.loads(row[0])) if row else {}
        if (key if kind=='pipeline' else f'{third}:{key}') in cache[lookup]:
            return True
    return False
