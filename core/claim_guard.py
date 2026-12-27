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
    '駅長': '站長', '站長': '站長', '副駅長': '副站長', '副站長': '副站長',
    '船長': '船長', '副船長': '副船長', '隊長': '隊長', '副隊長': '副隊長',
}
_TITLE = re.compile('|'.join(sorted(_TITLES, key=len, reverse=True)))
_PAST = re.compile(r'(?:原任|原為|前任|曾任|(?<!目)前|元|以前是|曾是|曾擔任|過去是|先代の?|当時の?)$')
_NOW = re.compile(r'(?:現任|現為|接任|新任|現|就任|如今是|升任|仍是|仍任|目前|今の|現在の?)$')
_NEG = re.compile(r'(?:並非|不是|不再是|不再擔任|不曾擔任|未曾擔任|非|未升任|沒有升任|未擔任)(?:現任|前任|新任)?$')
_MODAL = re.compile(r'可能|或許|疑似|據說|聽說|傳聞|かもしれ|らしい|だろう|と噂|という噂')
_NUM = re.compile(r'(?<![\d.])\d+(?:\.\d+)?(?![\d.])')


def roles(text):
    for m in _TITLE.finditer(text):
        before, after = text[:m.start()], text[m.end():]
        past = _PAST.search(before) or re.match('だった|であった|を務めていた|を務めた(?!い)', after)
        current = _NOW.search(before) or re.match('にな|に就任|を引き継|です|を務めている|だ(?:[。！「」]|$)', after)
        negative = _NEG.search(before) or re.match('(?:では|じゃ)(?:な|ありません)|でな|になっていな|に就任していな', after)
        yield (_TITLES[m.group()], 'past' if past else 'current' if current else '',
               bool(negative))


def _check(text, quotes, *, explicit=False):
    """A lexical match is necessary for these fields, never a positive vote."""
    if not quotes:
        return '缺少直接引句'
    clauses = [part.strip() for q in quotes for part in re.split('[。！？!?]', q)
               if part.strip(' 　「」『』\n\r\t')]
    if explicit and all(_MODAL.search(q) for q in (clauses if _TITLE.search(text) else quotes)) and not _MODAL.search(text):
        return '推測被寫為明示'
    # A rumour that somebody became chief cannot be upgraded to fact by
    # appending an unrelated line or a direct statement about their deputy.
    proof = [r for clause in clauses
             if not (explicit and not _MODAL.search(text) and _MODAL.search(clause))
             for r in roles(clause)]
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


_ROLE_QUESTION = re.compile(r'^[「『]([^「」『』。！？、]{1,50})(?:なら|は)[^「」『』。！？、]*か[？?]?[」』]$')
_DENIAL = re.compile(r'^[「『](?:今は)?もう(' + _TITLE.pattern +
                     r')(?:ではない|じゃない|ではありません|じゃありません)(?:わよ|わ|よ|ぞ|です)?(?=[。！!」』])')


# These words also occur as kinship qualifiers and proposed offices. Only
# use them for direct, named predicates at the claim-to-summary boundary.
# A title in a quote is not itself evidence that the speaker held it.
_OFFICES = {
    '宰相':'宰相', '副宰相':'副宰相', '國王':'國王', '国王':'國王',
    '王太子':'王太子', '王儲':'王儲', '首相':'首相', '副首相':'副首相',
    '總督':'總督', '副總督':'副總督', '大臣':'大臣', '副大臣':'副大臣',
}
for _unit in ('騎士團', '近衛騎士團', '王國騎士團'):
    for _rank in ('團長', '副團長'):
        _full = _unit + _rank
        _OFFICES[_full] = _full
        if _rank == '團長':
            _OFFICES[_unit+'長'] = _full
_OFFICE_RE = '|'.join(sorted(_OFFICES, key=len, reverse=True))

# Only resolve direct predicates with two known endpoints. Possessives in
# titles ("校長的女兒"), questions and mentions inside a name are not roles.
_APPOINTMENT = re.compile(
    r'(?P<person>.{1,100}?)(?:是|為|已|曾|曾經|目前|當時|原來)?'
    r'(?:原任|原為|前任|曾任|曾擔任|過去是|以前是|現任|現為|新任|仍任|接任|就任|'
    r'升任|仍是|擔任|是|為|未升任|並非|不是|不再是|未擔任)(?:現任|前任)?'
    r'(?P<role>'+_TITLE.pattern+'|'+_OFFICE_RE+r')(?:一職|了)?$')
_KIN = {'父':'父','父親':'父','爸爸':'父','母':'母','母親':'母','媽媽':'母',
        '兄':'兄','哥哥':'兄','姉':'姊','姊':'姊','姐姐':'姊','姊姊':'姊',
        '弟':'弟','弟弟':'弟','妹':'妹','妹妹':'妹'}
_KIN_WORD = r'(?P<role>'+'|'.join(sorted(_KIN,key=len,reverse=True))+r')'
_PARTIES = (re.compile(r'(?P<owner>.{1,100}?)(?:是|為|は)(?P<other>.{1,100}?)(?:的|の)'+_KIN_WORD+r'(?:だ|です)?$'),
            re.compile(r'(?P<other>.{1,100}?)(?:的|の)'+_KIN_WORD+r'(?:是|為|は)(?P<owner>.{1,100}?)$'))


def _direct(text,lookup):
    """Yield a named office or a directional relationship, never add a fact."""
    for part in re.split('[、，,。；;！!\\n]',text):
        part=part.strip(' 　「」『』“”')
        if m:=_APPOINTMENT.fullmatch(part):
            if who:=lookup.get(m['person']):
                if m['role'] in _OFFICES:
                    predicate = part[m.end('person'):m.start('role')]
                    period = 'past' if _PAST.search(predicate) else 'current' if _NOW.search(predicate) else ''
                    yield ('office', who, _OFFICES[m['role']], period, bool(_NEG.search(predicate)))
                else:
                    yield ('role',who,part)
        for pattern in _PARTIES:
            if not (m:=pattern.fullmatch(part)):
                continue
            owner,other=m['owner'],m['other']
            if owner not in lookup and owner.endswith(('です','だ')):
                owner=owner.removesuffix('です').removesuffix('だ')
            if owner in lookup and other in lookup:
                yield ('kin',lookup[owner],lookup[other],_KIN[m['role']])
                break


def _kin_problem(link,support):
    _,owner,other,role=link
    if len(owner)!=1 or len(other)!=1 or owner==other:
        return '親屬稱呼未能唯一指向兩人'
    pairs=[p for p in support if p[0]=='kin' and (owner|other)==(p[1]|p[2]) and
           len(p[1])==len(p[2])==1]
    if not pairs or link in pairs:
        return ''
    # A sibling can be described from the opposite side. The younger party
    # cannot become the elder by changing the order in a later summary.
    if any(p[1]==other and ((p[3] in '兄姊' and role in '弟妹') or
                            (p[3] in '弟妹' and role in '兄姊')) for p in pairs):
        return ''
    return '關係主客方向相反' if any(p[1]==other for p in pairs) else '親屬稱呼與依據不同'


def _office_problem(link, refs, parsed):
    _, who, office, period, negative = link
    if len(who) != 1:
        return '職稱所指的人物不明'
    supported = [p for claim, group in zip(refs, parsed)
                 if claim['subject'] in who and claim.get('certainty') != 'hypothesis'
                 for p in group if p[:3] == link[:3]]
    if not supported:
        return '缺少該人物直接任職的主張'
    if not any(p[4] == negative for p in supported):
        return '職務否定方向不符'
    if not any(p[4] == negative and (p[3] == period or not period and p[3] != 'past')
               for p in supported):
        return '職務時期不符或缺證'
    return ''


def _derivation_issue(text,refs,lookup):
    """A bag of independently true titles does not prove who holds each."""
    links=list(_direct(text,lookup))
    if not links:
        return ''
    parsed=[list(_direct(c['statement'],lookup)) for c in refs]
    support=[p for group in parsed for p in group]
    for link in links:
        if link[0]=='office':
            reason = _office_problem(link, refs, parsed)
        elif link[0]=='kin':
            reason=_kin_problem(link,support)
            if (not reason and parsed and all(any(p[0]=='kin' for p in group) for group in parsed)
                    and not any(p[0]=='kin' and (p[1]|p[2])==(link[1]|link[2]) for p in support)):
                reason='引用的親屬主張與這兩位人物不符'
        else:
            _,who,part=link
            if len(who)!=1:
                return '職稱所指的人物不明'
            matched=[p[2] for p in support if p[0]=='role' and p[1]==who]
            if not matched:
                # Some direct claims omit the subject in their wording.
                matched=[c['statement'] for c,group in zip(refs,parsed) if c['subject'] in who and
                         not any(p[0]=='role' for p in group)]
            reason=_check(part,matched,explicit=True)
        if reason:
            return reason
    return ''


def link_replies(snapshot,facts,graph):
    """Pin only adjacent, attributed job-title corrections in verified source.

    The question supplies identity, never proof of current employment. The
    answer may supply a denial only. Older receipts remain conservative.
    """
    facts.pop('_role_replies',None)
    people={p['id']:p['canonical_source'] for p in graph.get('entities',[]) if p.get('kind')=='person'}
    evidence={e['id']:e for e in facts['evidence']}
    for c in facts['claims']:
        if c['kind']!='attribute' or c['certainty']!='contextual' or c['subject'] not in people:
            continue
        name=people[c['subject']]
        if list(people.values()).count(name)!=1:
            continue
        refs=[evidence[r] for r in c['evidence_refs'] if r in evidence]
        for q in refs:
            asked=_ROLE_QUESTION.fullmatch(q['quote'])
            if not asked or not q.get('unit_id'):
                continue
            raw=snapshot.get('_sources',{}).get(q['unit_id'],{}).get('text','')
            for a in refs:
                denial=_DENIAL.match(a['quote'])
                if not denial or asked[1]!=name+denial[1] or a.get('unit_id')!=q['unit_id']:
                    continue
                lo,mid,start,end=q.get('start_cp'),q.get('end_cp'),a.get('start_cp'),a.get('end_cp')
                if (not all(type(x) is int for x in (lo,mid,start,end)) or
                        not 0<=lo<mid<=start<end<=len(raw) or raw[lo:mid]!=q['quote'] or
                        raw[start:end]!=a['quote'] or raw[mid:start].strip()):
                    continue
                # Store an evidence ID only. Re-use no unbound clauses after
                # the immediate denial and do not publish an identity here.
                facts.setdefault('_role_replies',{})[c['id']]=a['id']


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
    lookup={}
    for ident,forms in names.items():
        if people[ident].get('kind')=='person':
            for form in forms|{people[ident].get('target')}:
                if form:
                    lookup.setdefault(form,set()).add(ident)
    issues = []

    def hold(kind, key, reason, refs):
        if reason:
            issues.append(dict(kind=kind, id=key, reason=reason, claim_refs=list(refs)))

    for key, c in claims.items():
        quotes = [evidence[r] for r in c['evidence_refs'] if r in evidence]
        text = c['statement']
        person = people.get(c['subject'])
        if c['kind'] in ('attribute','identity','event') and person and _TITLE.search(text + c['object']):
            if c['kind']=='attribute':
                quotes=[q for q in quotes if not _ROLE_QUESTION.fullmatch(q)]
            quotes = _subject_quotes(quotes, names[c['subject']], all_names)
            reply=facts.get('_role_replies',{}).get(key)
            if reply in c['evidence_refs'] and (part:=_DENIAL.match(evidence.get(reply,''))):
                quotes.append(part[0])
        reason = _check(text, quotes, explicit=c['certainty'] == 'explicit')
        if (not reason and c['kind']=='attribute' and c['object'] not in text and _TITLE.search(c['object'])
                and _TITLES.get(c['object']) not in {r[0] for r in roles(text)}):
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
            if not reason:
                cited=[p for q in quotes for p in _direct(q,lookup)]
                for link in _direct(text,lookup):
                    if link[0]=='kin' and (reason:=_kin_problem(link,cited)):
                        break
        hold('claims', key, reason, [key])

    def derivative(kind, key, text, refs):
        # A summary must not add a new role even if that role appears elsewhere
        # in one of the quoted paragraphs.
        sources = [claims[k] for k in refs if k in claims]
        statements = [c['statement'] for c in sources]
        hold(kind, key, _check(text, statements) or _derivation_issue(text,sources,lookup), refs)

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
