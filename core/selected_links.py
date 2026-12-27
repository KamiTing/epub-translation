"""Which held links still apply to the *selected* wording?

A position-specific explanation cannot approve a name, a fact, a candidate,
or a paragraph. Application and reuse continue to use product_links.blocked.
"""
from collections import defaultdict
import json
import re

import chapter_review
import check_evidence
import check_fragments
import check_targets
import claim_guard
import review_alignment
import understanding
from fact_refs import alias_claim
from store import dumps


class _Unproved(Exception):
    pass


def _require(condition):
    if not condition:
        raise _Unproved


def _one(rows):
    value, = rows
    return value


def _span(row):
    return row['unit_id'], row['start_cp'], row['end_cp']


# Supported roles of an ally. A new paraphrase stays pending until it
# can be located on both sides, inside the matching grammatical qualifier.
_ROLES = {'仲間': '同伴|夥伴', '友人': '朋友', '戦友': '戰友', '同僚': '同事',
          '相棒': '搭檔', '親友': '摯友|好友', '同志': '同志'}
_ASSERTION = re.compile(r'不是|不再|並非|確實|其實|真正|正式|成為|結為|結盟|結拜|親屬|兄弟|姊妹|就是|無疑|堪稱')


def _qualified_pair(source, target):
    """Check qualifiers at their grammatical role, not elsewhere in a sentence."""
    if (_ASSERTION.search(target) or sum(source.count(k) for k in _ROLES) != 1
            or len(re.findall('|'.join(_ROLES.values()), target)) != 1):
        return False
    role = next(k for k in _ROLES if k in source)
    noun = '(?:' + _ROLES[role] + ')'
    if re.search(role + r'(?:のよう|みたい|のごと)[にだでく]', source):
        return bool(re.search(r'(?:跟|和|像|如同)' + noun + r'(?:一樣|一般|似的)[。！]$', target))
    # For a capacity, keep any domain modifier as well. With no unambiguous
    # written overlap (e.g. a changed occupation), there is no local proof.
    left = re.match(r'^(?:([一-鿿々]+)の)?' + role + r'として[はも]?[、，]', source)
    right = re.match(r'^(?:以|就|作為)([一-鿿々]*?)' + noun + r'(?:來說|而言|的立場)', target)
    return bool(left and right and (left[1] or '') == right[1][:len(left[1] or '')]
                and bool(left[1]) == bool(right[1]))


def _continuation(name, translated, previous, source, before, after):
    """The same ongoing action must identify the pronoun in both nearby passages."""
    prior, rendered = previous
    action = re.search(re.escape(name) + r'[がは]([一-鿿][ぁ-ん]{0,4}[てで])いる(?:こと|の)', prior)
    verb = re.search(re.escape(translated) + r'[^。！？；，、]{0,10}?(?:在|正)([一-鿿])', rendered)
    return (prior.count(name) == rendered.count(translated) == 1
            and action and source.count(action[1]) == 1 and verb
            and all(t.count(verb[1] + '著') == 1 for t in (before, after))
            and not re.search(r'ない|なかった|らしい|だろう|かもしれ', prior)
            and not re.search(r'不|沒|或許|可能|如果', rendered + before + after))


class _Receipt:
    """Load the original checks even when the UI is showing a carried run."""

    def __init__(self, store, result, current):
        self.store, self.current = store, current
        self.review = result['products']['review']
        row = _one(store.rows("""SELECT p.run,p.chapter,p.audit,p.recheck,p.result,r.book,r.data,r.snapshot
            FROM pipeline_chapters p JOIN book_pipelines b ON b.id=p.run
            JOIN chapter_reviews r ON r.id=p.review AND r.book=b.book
            WHERE p.review=? AND p.stage='done' AND b.state!='cancelled'
              AND p.audit IS NOT NULL AND p.recheck IS NOT NULL""", (self.review,)))
        self.book, self.chapter = row['book'], row['chapter']
        self.original = json.loads(row['result'])
        self.snap, self.data = json.loads(row['snapshot']), json.loads(row['data'])
        policy = self.original['workflow']
        _require(policy['audit'] and policy['recheck'] and policy['adoption'] == 'automatic'
                 and self.snap['_book'] == self.book and self.snap['source_language'] == 'ja'
                 and self.snap['target_language'] == 'zh-TW' and not self.original['cross_chapter_conflict']
                 and self.original['products']['review'] == self.original['obligations']['review'] == self.review
                 and not self.original['products']['graph_pending'])
        self.facts, self.graph = self.data['fact_graph'], self.data['entity_graph']
        saved = store.db.execute('SELECT data FROM fact_memories WHERE review=? AND book=?',
                                 (self.review, self.book)).fetchone()
        _require(saved and json.loads(saved[0]) == self.facts)
        self.pending = {i['id']:i['value'] for i in self.original['pending_relationships']}
        self.basis = result['obligations']['basis']
        self.drafts = chapter_review.units(self.snap)
        self.sources = self.snap['_sources']
        self.zones = check_evidence.zones(self.snap['_scene_index'])
        self.claims = {c['id']:c for c in self.facts['claims']}
        self.evidence = {e['id']:e for e in self.facts['evidence']}
        self.checks = {k:json.loads(row[k])['decisions'] for k in ('audit', 'recheck')}
        self.issues = claim_guard.inspect(self.facts, self.graph)
        self.objections = self._objections(row['run'])
        self.units = {}
        self.delivered = self._delivered(row['run'])

    def _objections(self, run):
        # A skipped adjudication is not an adverse vote about the referent.
        # A later negative decision or a reopened item always takes priority.
        keys = set()
        for raw, in self.store.db.execute("""SELECT result FROM machine_resolution_attempts
                WHERE review=? AND run=? AND chapter=? AND unit='@graph' AND result IS NOT NULL""",
                (self.review, run, self.chapter)):
            resolution = json.loads(raw)
            keys.update(v['id'] for v in resolution['graph'] if v['verdict'] == 'rejected'
                        or v['verdict'] == 'uncertain' and v.get('evidence'))
        runs = {v[0] for v in self.store.db.execute(
            'SELECT run FROM pipeline_chapters WHERE review=? AND chapter=?', (self.review, self.chapter))}
        for raw, in self.store.db.execute("""SELECT item FROM human_decisions WHERE book=? AND action!='confirm'
                AND json_extract(item,'$.kind') IN ('claims','entities','aliases','relations')""", (self.book,)):
            item = json.loads(raw)
            for origin in item.get('origins') or [item.get('origin')]:
                if origin and len(origin) == 4:
                    if origin[0] == 'pipeline' and origin[1] in runs and origin[2] == self.chapter:
                        keys.add(origin[3])
                    if origin[:2] == ['graph', self.review]:
                        keys.add(f'{origin[2]}:{origin[3]}')
        return keys

    def _delivered(self, run):
        """Only use actual, versioned check packets and their saved decisions."""
        import review_transport
        delivered = defaultdict(list)
        for rid, stage, data, packet, raw in self.store.db.execute("""SELECT c.request,c.stage,c.data,q.snapshot,q.receipt
                FROM pipeline_checks c JOIN requests q ON q.id=c.request
                WHERE c.run=? AND c.chapter=? AND q.receipt IS NOT NULL""", (run, self.chapter)):
            receipt, snap = json.loads(raw), json.loads(packet)
            if (not receipt.get('saved') or receipt.get('check_id') != rid or snap.get('_book') != self.book
                    or snap.get('_check_review') != self.review or snap.get('_fact_review') != self.review
                    or snap.get('check_stage') != stage or snap.get('_resolution')
                    or review_transport.enabled(snap) and not review_transport.complete(self.store, rid, snap)):
                continue
            items = {v['id']:v for v in snap['check_items']}
            drafts = chapter_review.units(snap)
            for decision in json.loads(data)['decisions']:
                key = decision['id']
                item = items[key]
                if item.get('target_version') != decision.get('target_version'):
                    continue
                if item['kind'] == 'unit':
                    uid = item['unit_id']
                    if snap['_sources'][uid] != self.sources[uid]:
                        continue
                    target = drafts[uid]['proposed_translation']
                else:
                    target = item.get('value')
                proofs = [snap['proofs'][i] for i in item.get('proof_ids', ())]
                delivered[stage, key].append((decision, target, proofs))
        return delivered

    def _vetted_proof(self, proofs, ref):
        claim = self.claims[ref]
        item = _one(p for p in proofs if p.get('claim', {}).get('id') == ref)
        _require(not any(p['counter'] for p in proofs)
                 and all(item['claim'][k] == claim[k] for k in ('kind', 'subject', 'object', 'statement')))
        actual = [(e['unit_id'], e['start_cp'], e['end_cp'], e['quote']) for e in item['support']]
        expected = [self.evidence[k] for k in claim['evidence_refs']]
        _require(actual == [(*_span(e), e['quote']) for e in expected])

    def _votes(self, key, target, source=None, *, ref=None, expected=('approved', 'approved')):
        _require(key not in self.objections)
        votes = []
        for (stage, decisions), verdict in zip(self.checks.items(), expected, strict=True):
            vote = _one(v for v in decisions if v['id'] == key)
            _require(vote['verdict'] == verdict and vote.get('target_version')
                     and not vote.get('needed_source_ids') and not vote.get('omissions')
                     and check_targets.matches(vote, stage, key, target, source))
            saved, checked, proofs = _one(self.delivered[stage, key])
            _require(saved == vote and checked == target)
            if ref:
                self._vetted_proof(proofs, ref)
            evidence = vote['evidence']
            text = self.sources[evidence['unit_id']]['text']
            quote = evidence['quote']
            _require(quote and text.count(quote) == 1)
            start = text.index(quote)
            _require(evidence.get('start_cp', start) == start
                     and evidence.get('end_cp', start + len(quote)) == start + len(quote))
            votes.append(evidence)
        return votes

    def _person(self, eid):
        i, person = _one((i, e) for i, e in enumerate(self.graph['entities']) if e['id'] == eid)
        # A role may be clear locally before all background claims are settled.
        # Withdrawing previously accepted evidence invalidates that reading.
        anchors = set(self.facts['entity_dependencies'][eid])
        accepted = set(self.original['products']['memory']['approved_ids'])
        _require((anchors & accepted) <= self.current)
        _require(person['kind'] == 'person' and person['target'] and person['canonical_source'])
        _require(not any(e != person and (e['canonical_source'] == person['canonical_source']
                                          or e['target'] == person['target']) for e in self.graph['entities']))
        _require(not any(h['kind'] == 'entities' and h['id'] == eid for h in self.issues))
        self._votes(f'entities:{i}', person)
        return person

    def _source(self, key):
        u = self.store.unit(key)
        _require(u['book'] == self.book and u['chapter'] == self.chapter
                 and u['source_sha256'] == self.sources[key]['source_sha256']
                 and understanding.plain(u) == self.sources[key]['text'])
        return u

    def _unit(self, key):
        if key in self.units:
            return self.units[key]
        u, draft = self._source(key), self.drafts[key]
        basis = self.original['obligations']['basis'][key]
        _require(all(u[k] == basis[k] == self.basis[key][k] for k in ('selected', 'version', 'source_sha256'))
                 and u['selected'] == draft['revision'] and u['version'] == draft['version']
                 and key not in self.original['obligations'].get('pieces', {}))
        selected = self.store.db.execute('SELECT * FROM revisions WHERE id=? AND unit=?',
                                         (u['selected'], key)).fetchone()
        _require(selected and selected['text'] == draft['editable_translation'])
        alignment = review_alignment.saved_manifest(self.store, u, selected) or review_alignment.manifest(u, selected['text'])
        _require(alignment and alignment == self.sources[key]['part_alignment'])
        self.units[key] = selected['text'], alignment['spans']
        return self.units[key]

    def _claim(self, ref, key):
        c = self.claims[ref]
        item = self.pending['claims:' + ref]
        _require(ref not in self.original['products']['memory']['approved_ids']
                 and item in self.graph['claims'] and all(item[k] == value for k, value in c.items())
                 and c['certainty'] in ('explicit', 'contextual'))
        proof = [self.evidence[e] for e in c['evidence_refs']]
        _require(proof and not any(v['claim_id'] == ref for v in self.data.get('counter_evidence', ())))
        for ev in proof:
            uid, a, b = _span(ev)
            self._source(uid)
            _require(self.zones[uid] == self.zones[key] and not self.snap['_scene_index'][uid].get('inside')
                     and 0 <= a < b <= len(self.sources[uid]['text']) and self.sources[uid]['text'][a:b] == ev['quote'])
        positions = {_span(e) for e in proof}
        for row in self.data.get('scene_evidence', ()):
            if row.get('counter'):
                _require(row['claim'] != ref and ref not in row.get('next_claims', ())
                         and not any(_span(v) in positions for v in row['support']))
        votes = self._votes('claims:' + ref, item, ref=ref)
        _require(all(any(v['unit_id'] == e['unit_id'] and v['quote'] == e['quote'] for e in proof) for v in votes))
        return c, proof, votes

    def _neighbors(self, key, start, end):
        """Aligned nearby paragraphs, with empty layout separators excluded."""
        text, spans = self._unit(key)
        pairs = [(self.sources[key]['text'][slice(*p['source_cp'])], text[slice(*p['editable_cp'])])
                 for p in spans]
        i = _one(i for i, p in enumerate(spans) if p['source_cp'] == [start, end])
        return ([p for p in pairs[:i] if p[0].strip()][-1:],
                [p for p in pairs[i+1:] if p[0].strip()][:2])

    def _address(self, c, proof, votes, person, link, source, target):
        """Prove a local addressee without deriving a naming rule or trusting an alias label."""
        name = c['object']
        i, alias = _one((i, a) for i, a in enumerate(self.graph['aliases']) if a['source'] == name)
        canonical, translated = person['canonical_source'], person['target']
        _require(alias['entity_id'] == c['subject'] and alias_claim(self.facts, alias) == c['id']
                 and alias['scope'] == 'chapter' and alias['target'] == translated
                 and not any(e['canonical_source'] == name for e in self.graph['entities'])
                 and not any(a['entity_id'] != c['subject'] and a['target'] == translated for a in self.graph['aliases']))
        # Both sides of a reported exchange must be cited by the two
        # independent identity checks. Co-occurrence is insufficient.
        first, second = sorted(proof, key=_span)
        anchor, start, end = _span(first)
        literal = self.sources[anchor]['text']
        _require(second['unit_id'] == anchor and end <= second['start_cp']
                 and not literal[end:second['start_cp']].strip()
                 and first['quote'].startswith('「') and first['quote'].endswith('」')
                 and first['quote'].count(name) == 1 and second['quote'].count(canonical) == 1
                 and {v['quote'] for v in votes} == {first['quote'], second['quote']}
                 and alias['evidence']['unit_id'] == anchor and alias['evidence']['quote'] == first['quote'])
        speaker = _one(e for e in self.graph['entities'] if e['kind'] == 'person' and e != person
                       and e['canonical_source'] in second['quote'])
        self._person(speaker['id'])
        speaker_src, speaker_dst = speaker['canonical_source'], speaker['target']
        _require(re.search(re.escape(speaker_src) + r'[がは]' + re.escape(canonical)
                           + r'に(?:声をかけた|話しかけた|呼びかけた|尋ねた|言った)。$', second['quote']))
        _, following = self._neighbors(anchor, start, end)
        attribution, rendered = following[0]
        _require(attribution == second['quote'] and rendered.count(speaker_dst) == rendered.count(translated) == 1
                 and re.search(re.escape(speaker_dst) + r'(?:對|向|問|朝)' + re.escape(translated), rendered))
        # A rejected classification has no authority. The canonical target,
        # local recipient, and each use are separately bound to the checked
        # person and its original evidence, without borrowing another chapter.
        tag = f'aliases:{i}'
        verdict = _one(v for v in self.checks['recheck'] if v['id'] == tag)['verdict']
        _require(verdict in ('approved', 'rejected') and alias['form_type'] in ('short_name', 'full_name'))
        checks = self._votes(tag, alias, expected=('approved', verdict), ref=c['id'])
        _require(all(v['unit_id'] == anchor and v['quote'] == first['quote'] for v in checks))
        _require(source.count(name) == target.count(translated) == 1
                 and source.startswith('「') and source.endswith('」')
                 and target.startswith('「') and target.endswith('」')
                 and re.search(r'[「、！？]\s*' + re.escape(name) + r'[、がは！？」]', source)
                 and re.search(re.escape(translated) + r'(?:[，啊！？。說」]|這麼)', target))
        for e in self.graph['entities']:
            _require(e['canonical_source'] not in source and
                     (e == person or e['kind'] != 'person' or e['target'] not in target))
        if _span(link) != _span(first):
            uid, pos, stop = _span(link)
            _require((self.snap['_scene_index'][uid]['position'], pos) >
                     (self.snap['_scene_index'][anchor]['position'], start))
            previous, following = self._neighbors(uid, pos, stop)
            # A later address needs the same pair, in the same scene. The
            # narration must name one side and the answer the opposite side.
            prev, prev_tw = previous[0]
            reply, reply_tw = following[0]
            _require(reply.startswith('「') and reply_tw.startswith('「') and not prev.startswith('「'))
            reverse = (canonical in prev and translated in prev_tw and speaker_src in reply
                       and speaker_dst in reply_tw and name not in reply and translated not in reply_tw)
            if not reverse:
                attributed, translated_reply = following[1]
                _require(speaker_src in prev and speaker_dst in prev_tw
                         and re.search(r'(?:言って|答えて|応じて)[、 ]*' + re.escape(canonical) + '[はが]', attributed)
                         and translated_reply.count(translated) == 1)
        return 'same_person_local'

    def _event(self, person, link, source, target, patch):
        """The existing pronoun needs a direct antecedent, independent of the held event."""
        name, translated = person['canonical_source'], person['target']
        before, after = patch['before'], patch['after']
        _require(patch['evidence'] == source and patch['unit_id'] == link['unit_id']
                 and translated not in target and name not in source and after.count(translated) == 1
                 and len(re.findall('[他她]', before)) == 1 and not re.search('[他她]', after)
                 and not any(e['target'] in before or e['target'] in after
                             for e in self.graph['entities'] if e['kind'] == 'person' and e != person))
        previous, _ = self._neighbors(*_span(link))
        _require(_continuation(name, translated, previous[0], source, before, after))
        return 'candidate_only_event'

    def _relation(self, c, proof, link, source, target):
        a, b = c['subject'], c['object']
        _require(c['certainty'] == 'contextual' and a != b and _span(link) in {_span(e) for e in proof}
                 and self.facts['relation_claims'][dumps([a, 'ally_of', b])] == c['id'])
        i, relation = _one((i, r) for i, r in enumerate(self.graph['relations'])
                           if (r['subject_id'], r['predicate'], r['object_id']) == (a, 'ally_of', b))
        _require(relation['certainty'] == 'contextual' and self.pending[f'relations:{i}'] == relation)
        self._votes(f'relations:{i}', relation, ref=c['id'])
        for eid in (a, b):
            self._person(eid)
            _require(set(self.facts['entity_dependencies'][eid]) <= self.current)
        _require(not any(p['target'] in target or p['canonical_source'] in source
                         for p in self.graph['entities'] if p['kind'] == 'person')
                 and _qualified_pair(source, target))
        return 'qualified_relation'

    def explain(self, link, ref):
        key, start, end = _span(link)
        _require(not link.get('unresolved') and not link.get('derived') and
                 any(_span(v) == _span(link) and ref in v['claim_refs'] and not v.get('derived')
                     for v in self.data['text_dependencies']))
        outcome = self.original['unit_outcomes'][key]
        _require(outcome['reason'] == 'await_claim' and not outcome.get('name_pending')
                 and any(_span(v) == _span(link) and ref in v['claim_refs'] for v in outcome['dependencies']))
        c, proof, votes = self._claim(ref, key)
        selected, spans = self._unit(key)
        a, b = _one(s['editable_cp'] for s in spans if s['source_cp'] == [start, end])
        source, target = self.sources[key]['text'][start:end], selected[a:b]
        _require(source and target and '[[' not in target)
        candidate = next((v for v in self.data['candidates'] if v['unit_id'] == key), {})
        proposed = candidate.get('text', selected)
        edits = check_fragments.candidate_edits(selected, proposed, candidate)
        _require(edits is not None and (not edits or not check_targets.withdrawn(self.store, self.review, key, proposed)))
        changes = [(s, e, after) for s, e, after in edits
                   if (s < b and a < e) or (s == e and a <= s <= b)]
        problems = [h for h in self.issues if h['kind'] == 'claims' and h['id'] == ref]
        unit = 'unit:' + key
        digest = self.sources[key]['source_sha256']
        if c['kind'] == 'relation':
            _require(not problems and not edits and outcome.get('checks_reason') == 'machine_verified')
            self._votes(unit, selected, digest, ref=ref)
            return self._relation(c, proof, link, source, target)
        _require(c['kind'] in ('same_person', 'event') and outcome.get('checks_reason') in
                 ('machine_verified', 'name_conflict', 'unresolved_findings'))
        person = self._person(c['subject'])
        _require(not any(h['source'] in (person['canonical_source'], c['object'])
                         or person['target'] in h['targets'] for h in outcome.get('name_conflicts', [])))
        if c['kind'] == 'same_person':
            _require(not problems and not changes)
            verdict = _one(v for v in self.checks['recheck'] if v['id'] == unit)['verdict']
            _require(verdict in ('approved', 'rejected'))
            _, last = self._votes(unit, proposed, digest, ref=ref, expected=('approved', verdict))
            if verdict != 'approved':
                text = self.sources[key]['text']
                pos = text.index(last['quote'])
                _require(last['unit_id'] == key and (end <= pos or pos + len(last['quote']) <= start))
            return self._address(c, proof, votes, person, link, source, target)
        self._votes(unit, proposed, digest, ref=ref)
        _require(all(h['reason'] == '推測被寫為明示' for h in problems))
        s, e, after = _one(changes)
        _require(a == s and e <= b)
        patch = _one(v for v in candidate['finding']['patches'] if v['before'] == selected[s:e] and v['after'] == after)
        _require(c['certainty'] == 'explicit')
        return self._event(person, link, source, target, patch)


def project(store, result, held, current):
    """Partition individual references. Missing or ambiguous proof leaves the original hold."""
    try:
        receipt = _Receipt(store, result, current)
    except (_Unproved, KeyError, ValueError, TypeError, IndexError):
        return held, {}
    blocked, local = defaultdict(list), defaultdict(list)
    for key, positions in held.items():
        for link in positions:
            remaining = []
            for ref in link['claim_refs']:
                try:
                    reason = receipt.explain(link, ref)
                except (_Unproved, KeyError, ValueError, TypeError, IndexError):
                    remaining.append(ref)
                    continue
                entry = dict(link, claim_refs=[ref], reason=reason)
                if entry not in local[key]:
                    local[key].append(entry)
            if remaining or link.get('unresolved') or not link['claim_refs']:
                blocked[key].append(dict(link, claim_refs=remaining))
    return dict(blocked), dict(local)
