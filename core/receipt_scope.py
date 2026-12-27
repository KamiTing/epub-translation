"""Scope of saved work. Unit-local rules and delivered context are different.

A citation proves support, not independence. Retain the actual window's whole
reading boundary (including allowed lookup IDs) and its targets. If we cannot
prove the boundary, conservatively use the entire original snapshot.
"""
import json
import chapter_review
import reference_examples
from reuse_evidence import fingerprint
from store import Conflict, dumps

LEGACY = 'receipt_scope.v1'
VERSION = 'receipt_scope.v2'


def packet_group(stage, packet):
    """Only model-visible work units own checks. Read-only neighbours never do."""
    targets = list(chapter_review.units(packet))
    if not targets:
        return None
    if '_scene_read' not in packet:
        reads = set(packet.get('_sources', {}))
    else:
        reads = set(packet['_scene_read'])
        reads.update(packet.get('_window_basis', {}))
        reads.update(u['unit_id'] for c in packet.get('readonly_context', []) for u in c['units'])
        proofs = packet.get('proofs', {})
        for proof in proofs.values() if isinstance(proofs, dict) else proofs:
            if 'unit_id' in proof:
                reads.add(proof['unit_id'])
            for field in ('support', 'counter'):
                reads.update(p['unit_id'] for p in proof.get(field, ()) if 'unit_id' in p)
        reads.update(e['unit_id'] for e in packet.get('fact_context', {}).get('evidence', ()))
        reads.update(packet.get('window_scope', {}).get('required_source_ids', ()))
    group = dict(stage=stage, targets=targets, reads=sorted(reads | set(targets)))
    import name_policy
    if name_policy.policy(packet):
        group['name_checks'] = {k:name_policy.receipt(packet,k) for k in name_policy.policy(packet)}
    facts = _fact_reads(packet)
    if facts:
        group['fact_reads'] = facts
    # Source-only lookups are distinct from the drafts actually delivered.
    group['draft_context'] = sorted({u['unit_id'] for c in packet.get('readonly_context', ())
                                     for u in c['units']} - set(targets))
    if packet.get('scene_context', {}).get('leads', {}).get('items'):
        if packet.get('_lead_receipt'):
            group['lead'] = packet['_lead_receipt']
        else:
            # A legacy in-flight job has no authenticated producer coordinate.
            group['unbound_lead'] = True
    if packet.get('_reference_pins'):
        group['examples'] = [fingerprint(pin) for pin in packet['_reference_pins']]
    return group


def _fact_reads(packet):
    """Pin only delivered facts, not every approval in the originating chapter."""
    reads = {}
    for item in packet.get('machine_reviewed_context', []):
        if item.get('review_id') and item.get('facts'):
            reads[item['review_id']] = {k:[r['id'] for r in item['facts'].get(k, [])]
                                       for k in ('claims','summary_sentences')}
    for entry in packet.get('_scene_recall', []):
        if entry['public'] in packet.get('scene_context', {}).get('confirmed_facts', []):
            reads.setdefault(entry['review'], {}).setdefault('claims', []).append(entry['claim'])
    return reads


def _retired_reads(store, snap, receipt):
    import fact_memory
    failed = set()
    active = {}
    groups = receipt.get('groups', [])
    if not any('fact_reads' in g for g in groups):
        groups = [dict(targets=list(chapter_review.units(snap)), fact_reads=_fact_reads(snap))]
    for group in groups:
        for review, reads in group.get('fact_reads', {}).items():
            if review not in active:
                current = fact_memory.active(store, review) or {}
                active[review] = {k:{r['id'] for r in current.get(k, [])} for k in ('claims','summary_sentences')}
            if any(set(ids)-active[review][kind] for kind,ids in reads.items()):
                failed.update(group['targets'])
    return failed


def capture(store, row, snap):
    """Compact, host-only groups. Never copy the prompt or passages to progress."""
    groups = []
    targets = set(chapter_review.units(snap))
    if not targets:
        return {}
    if store.db.execute("SELECT COUNT(*) FROM sqlite_master WHERE name IN ('stage_window_plans','analysis_plans')").fetchone()[0]==2:
        tasks = store.db.execute("""SELECT p.stage,t.snapshot,t.job,t.result,t.plan,t.ordinal FROM stage_tasks t
            JOIN stage_window_plans p ON p.id=t.plan
            WHERE p.run=? AND p.chapter=? AND t.state='completed'
              AND (p.review=? OR (p.stage='understand' AND EXISTS (
                  SELECT 1 FROM analysis_plans a WHERE a.id=p.id AND a.run=p.run)))
              AND t.snapshot IS NOT NULL""",
            (row['run'], row['chapter'], row['review']))
        for stage, raw, job, saved, pid, ordinal in tasks:
            packet = json.loads(raw)
            if packet.get('analysis_reports'):
                # Syntheses do not write unit proposals. Their graph still
                # retains full-snapshot dependencies at publication.
                continue
            group = packet_group(stage, packet)
            if group and set(group['targets']) <= targets:
                if job:
                    group['job'] = job
                    if stage == 'understand' and saved:
                        key = json.loads(saved).get('review_id')
                        if key:
                            group['artifact'] = dict(id=key, plan=pid, ordinal=ordinal)
                groups.append(group)
    # Derived and old receipts must not acquire a smaller dependency set just
    # because a previous transport did not record its windows.
    for stage in ('understand', 'audit', 'recheck'):
        if stage != 'understand' and not row.get(stage):
            continue
        covered = {k for g in groups if g['stage'] == stage for k in g['targets']}
        missing = targets - covered
        if missing:
            groups.append(dict(stage=stage, targets=sorted(missing), reads=sorted(snap['_sources']), unknown=True))
    return dict(version=VERSION, groups=groups)


def changed_sources(store, snap):
    sources = snap.get('_sources', {})
    if not sources:
        return set()
    current = dict(store.db.execute("""SELECT id,json_extract(data,'$.source_sha256')
        FROM units WHERE book=? AND id IN (SELECT value FROM json_each(?))
        AND id NOT IN (SELECT member FROM unit_groups)""",
        (snap['_book'], dumps(list(sources)))))
    return {k for k, v in sources.items() if current.get(k) != v.get('source_sha256')}


def record_adoption(store, review, run, key, original, selected):
    """Link an actual selection to the review that authorized it, atomically."""
    if not store.db.in_transaction:
        raise RuntimeError('採用回執必須和選稿一起保存')
    store.db.execute("""INSERT OR IGNORE INTO review_adoptions
        (review,unit,original,selected,run) VALUES(?,?,?,?,?)""",
        (review,key,original,selected,run))


def _adoptions(result):
    basis = result.get('obligations', {}).get('basis', {})
    return {k:basis[k]['selected'] for k in result.get('applied', ())
            if basis.get(k, {}).get('selected')}


def _original_result(store, review):
    # Fully reused chapters may point to an earlier review for its graph.
    # They never become the authority for that review's input or output.
    row = store.db.execute("""SELECT result FROM pipeline_chapters WHERE review=? AND (stage='done' OR json_extract(result,'$.products.graph_pending')=1)
        AND result IS NOT NULL AND (audit IS NOT NULL OR recheck IS NOT NULL
            OR json_extract(result,'$.obligations.dependencies') IS NOT NULL)
        ORDER BY rowid DESC LIMIT 1""",(review,)).fetchone()
    return json.loads(row[0]) if row else {}


def changed_drafts(store, snap, result, review=None, *, inherited=None):
    """Compare immutable revision content, not revision counters or the current lock.

    A verified candidate adopted in this review is its output. Use its post-
    apply basis. Other reviews keep their own original input revisions.
    """
    expected = {u['unit_id']:u['revision']
                for c in [*snap.get('draft_chapters', ()), *snap.get('readonly_context', ())]
                for u in c['units'] if u.get('revision')}
    if not expected or not snap.get('_book'):
        return set()
    accepted = _adoptions(result)
    if inherited:
        accepted.update(inherited)
    for key,selected in accepted.items():
        if key in expected:
            expected[key] = selected
    # Includes a verified pending candidate applied in a later transaction.
    # A same-text save is harmless. A different review cannot use this grant.
    return {r[0] for r in store.db.execute("""
        SELECT e.key FROM json_each(?) e
        LEFT JOIN units u ON u.id=e.key AND u.book=?
        LEFT JOIN revisions input ON input.id=e.value AND input.unit=u.id
        LEFT JOIN revisions current ON current.id=u.selected AND current.unit=u.id
        WHERE input.id IS NULL OR current.id IS NULL OR (
          current.text IS NOT input.text AND NOT EXISTS(
            SELECT 1 FROM review_adoptions a JOIN revisions output
              ON output.id=a.selected AND output.unit=a.unit
            WHERE a.review=? AND a.unit=e.key AND a.original=e.value AND output.text=current.text))
        """,(dumps(expected),snap['_book'],review))}


def affected(snap, receipt, changed, *, retired=frozenset(), rules=frozenset(), missing=frozenset(),
             drafts=frozenset()):
    """Data flows within understanding only along actual producer -> consumer links.

    A shared read-only neighbour is not such a link. Stage boundaries still
    propagate changes in a proposal to the checks that saw it.
    """
    if not (changed or drafts or retired or rules or missing):
        return set()
    targets = set(chapter_review.units(snap))
    version = receipt.get('version')
    if version not in (VERSION, LEGACY) or not receipt.get('groups'):
        return targets if changed or drafts or retired or missing else rules & targets
    groups = receipt['groups']
    invalid = set(changed)
    for stage in ('understand', 'audit', 'recheck'):
        current = [g for g in groups if g['stage'] == stage]
        touched = set()
        if stage == 'understand':
            # Work-list closure is independent of SQL order and terminates on
            # repeated links. Legacy receipts stored only the prior end unit.
            consumers = {}
            affected_nodes = set()
            outputs = {g.get('artifact', {}).get('id') for g in current}
            for i, g in enumerate(current):
                lead = g.get('lead')
                if lead:
                    if lead['id'] not in outputs or lead['id'] in missing:
                        affected_nodes.add(i)
                    consumers.setdefault(lead['id'], set()).add(i)
                if version == LEGACY:
                    for key in set(g['reads']) - set(g['targets']):
                        consumers.setdefault(key, set()).add(i)
                if (invalid.intersection(g['reads']) or retired.intersection(g.get('examples', ()))
                        or g.get('unbound_lead') or g.get('artifact',{}).get('id') in missing):
                    affected_nodes.add(i)
            for i,g in enumerate(current):
                # A delivered lead depends on the whole producer. Standalone
                # verdicts belong to their individual targets. A read-only
                # draft is background for all targets of its consumer.
                context = g.get('draft_context', set(g['reads']) - set(g['targets']))
                producer = g.get('artifact', {}).get('id') in consumers
                if (drafts.intersection(context) or
                        ((producer or version == LEGACY or g.get('unknown'))
                         and drafts.intersection(g['targets']))):
                    affected_nodes.add(i)
            queue = list(affected_nodes)
            # A change to a single applicable name need not affect every
            # sibling. It does invalidate leads derived from that window.
            for i,g in enumerate(current):
                if rules.intersection(g['reads']):
                    touched.update(rules.intersection(g['targets']))
                    queue.append(i)
            visited = set()
            while queue:
                i = queue.pop()
                if i in visited:
                    continue
                visited.add(i)
                group = current[i]
                keys = group['targets'] if version == LEGACY else [group.get('artifact',{}).get('id')]
                for key in keys:
                    for nxt in consumers.get(key, ()):
                        if nxt not in affected_nodes:
                            affected_nodes.add(nxt)
                            queue.append(nxt)
            for i in affected_nodes:
                touched.update(current[i]['targets'])
            # Rules by themselves are verified per target by the callers.
            if rules and not (changed or drafts or retired or missing):
                touched -= set(rules)
        else:
            for group in current:
                context = group.get('draft_context', set(group['reads']) - set(group['targets']))
                if (invalid.intersection(group['reads']) or drafts.intersection(context)
                        or retired.intersection(group.get('examples', ()))):
                    touched.update(group['targets'])
        invalid.update(touched)
    return targets & (invalid | set(rules) | drafts)


def linked_dependencies(store, book, snap, receipt):
    """Check the parent of every delivered lead against its original saved result."""
    groups = receipt.get('groups', ())
    links = {g['lead']['id']:g['lead'] for g in groups if g.get('lead')}
    if not links and (receipt.get('version') != LEGACY or not any(
            set(g['reads'])-set(g['targets']) for g in groups if g['stage']=='understand')):
        return set(), set()
    import glossary_dependencies, person_search
    missing = set()
    if links:
        for key, item in links.items():
            row = store.db.execute("""SELECT f.data FROM requests r JOIN jobs j ON r.job=j.id
                JOIN fragment_reviews f ON f.id=json_extract(r.receipt,'$.review_id')
                WHERE f.id=? AND r.job=? AND j.book=? AND json_extract(r.receipt,'$.saved')=1""",
                (key,item['job'],book)).fetchone()
            if not row or fingerprint(json.loads(row[0])) != item['version']:
                missing.add(key)
    terms = store.terms(book)
    rules = {k for k in chapter_review.units(snap)
             if not store.db.execute('SELECT 1 FROM units WHERE id=? AND book=?',(k,book)).fetchone()
             or not glossary_dependencies.matches_unit(snap,terms,k)
             or not person_search.matches(store,snap,store.unit(k))}
    return missing, rules


def _obsoleted_examples(store, book, review, snap, receipt):
    """An expired example cannot poison a proved independent source window.

    This narrow exception concerns completed unit verdicts only. New lookups,
    derivatives, memory publication and uncommitted replies still require the
    complete original authorization.
    """
    targets = set(chapter_review.units(snap))
    pins = snap.get('_reference_pins')
    if not pins or receipt.get('version') != VERSION or snap.get('prior_examples') or snap.get('approved_series_forms'):
        return targets
    # A stripped host projection is never stored, sent, or used as a prompt.
    rest = {k:v for k,v in snap.items() if k!='_reference_pins'}
    if not reference_examples.current_review(store, book, review, snapshot=rest):
        return targets
    changed = set()
    for pin in pins:
        try:
            reference_examples.guard(store,book,dict(_reference_pins=[pin]))
        except (ValueError,OSError):
            changed.add(fingerprint(pin))
    if not changed:
        return targets
    links = [g for g in receipt.get('groups',[]) if g['stage']=='understand']
    known = {v for g in links for v in g.get('examples',[])}
    if not changed <= known or any(g.get('unknown') for g in links):
        return targets
    return affected(snap, receipt, set(), retired=changed)


def invalid_units(store, book, review, snap, result=None):
    """Historical eligibility differs from permission to send another packet."""
    result = result or {}
    if result.get('reuse_provenance') and not result.get('obligations',{}).get('dependencies'):
        result = _original_result(store,review) or result
    receipt = result.get('obligations', {}).get('dependencies', {})
    denied = set()
    if not reference_examples.current_review(store, book, review, snapshot=snap):
        denied = _obsoleted_examples(store,book,review,snap,receipt)
    missing, rules = linked_dependencies(store, book, snap, receipt)
    rules.update(_retired_reads(store,snap,receipt))
    return denied | affected(snap, receipt, changed_sources(store, snap), rules=rules, missing=missing,
                             drafts=changed_drafts(store, snap, result, review))


def entry_current(store, book, chapter, run, cache):
    """Re-read the actual review inside the write lock, not the preview result."""
    key = book, chapter, run
    if key not in cache:
        row = store.db.execute("""SELECT c.review,c.result,r.snapshot FROM pipeline_chapters c
            JOIN book_pipelines b ON b.id=c.run LEFT JOIN chapter_reviews r ON r.id=c.review
            WHERE c.run=? AND c.chapter=? AND b.book=?""", (run, chapter, book)).fetchone()
        if not row or (row['review'] and not row['snapshot']):
            cache[key] = None
        elif not row['review']:
            cache[key] = set()
        else:
            snapshot = json.loads(row['snapshot'])
            cache[key] = invalid_units(store, book, row['review'], snapshot, json.loads(row['result'] or '{}'))
    return cache[key]


def _verify_people(store, book, people):
    """Validate an explicit human decision without recursing into the progress UI."""
    if not people:
        return
    import progress_cache
    import review_state
    import finalization
    decisions = {r['issue']: r for r in finalization.ordered_decisions(store,book)}
    inputs = progress_cache._Inputs(store, book, store.terms(book), decisions)
    bases = {}
    import claim_guard
    checked = {}
    for person in people:
        decision = decisions.get(person.get('issue_id'))
        if not decision or decision['id'] != person.get('decision_id') or decision['action'] != 'confirm':
            raise Conflict('先前採用的人工人物判定已變更')
        item = json.loads(decision['item'])
        if claim_guard.held_decision(store,book,item,checked):
            raise Conflict('先前人物資料的證據有疑義，已停止引用該主張')
        chapters = item.get('chapters', [item['chapter']])
        for n in chapters:
            if n not in bases:
                bases[n] = progress_cache._chapter(store, book, n, inputs, review_state.digest)[5]
        expected = (review_state.digest([(n, bases[n]) for n in chapters]) if 'origins' in item
                    else bases[item['chapter']])
        if expected != decision['basis'] or expected != person.get('basis'):
            raise Conflict('先前人工判定的證據已改變')


def verify_background(store, book, snapshot):
    """Walk only delivered graph versions. Never ask the progress view for its own validity."""
    import book_pipeline
    import context_access
    import memory_pages
    pending = [snapshot]
    visited = set()
    while pending:
        packet = pending.pop()
        people = packet.get('human_checked_context', {})
        _verify_people(store, book, people.get('items', []) if isinstance(people, dict) else people)
        chapters = {m['chapter'] for m in packet.get('machine_reviewed_context', [])}
        from memory_events import directory_chapters
        chapters.update(directory_chapters(packet.get('machine_context_coverage')))
        chapters.update(packet.get('_read_memory_chapters', []))
        if not chapters:
            continue
        access = context_access.scope(store, book, context_access.chapters(packet))
        _, catalog = memory_pages.catalog(store, packet)
        expected = {m['chapter']: m for m in catalog if m['chapter'] in chapters}
        parents = []
        actual = {m['chapter']: m for m in book_pipeline.memory(
            store, book, access=access, only=chapters, _parents=parents)}
        if chapters != expected.keys() or expected != actual:
            raise Conflict('本次引用的前章人物或關係記憶已變更')
        # Validate underlying grants and dependencies only once per review.
        # Deliberately iterative: a long web novel can span thousands of chapters.
        for rid in parents:
            if rid in visited:
                continue
            visited.add(rid)
            row = store.db.execute('SELECT snapshot FROM chapter_reviews WHERE book=? AND id=?',
                                   (book, rid)).fetchone()
            if not row:
                raise Conflict('找不到前章記憶來源')
            parent = json.loads(row[0])
            if (parent.get('_reference_pins') or parent.get('_volume_grant') or '_limited_scope' in parent
                    or changed_sources(store, parent)):
                raise Conflict('前章記憶的來源或授權已變更')
            context_access.check_snapshot(store, book, parent, history=True)
            reference_examples.guard(store, book, parent)
            pending.append(parent)


def pin_lookups(store, request, snapshot, *, plan=None):
    """Bind just the matches actually read, including completed child windows.

    The synthesis request does not repeat lookups made in a child. Only durable
    results are parents. Superseded tasks and unanswered attempts contribute
    nothing, even if the provider queried the same chapter.
    """
    ref = snapshot.get('_memory_catalog')
    if not ref or ref.get('chapters') == 0:
        return
    import memory_pages
    keys = set()
    if request:
        keys.update(map(tuple, store.db.execute(
            'SELECT DISTINCT catalog,query FROM memory_page_reads WHERE request=?', (request,))))
    if plan:
        keys.update(map(tuple, store.db.execute("""SELECT DISTINCT m.catalog,m.query
            FROM stage_tasks t JOIN requests r ON r.job=t.job JOIN memory_page_reads m ON m.request=r.id
            WHERE t.plan=? AND t.state='completed' AND r.receipt IS NOT NULL
              AND json_extract(r.receipt,'$.review_id')=json_extract(t.result,'$.review_id')""", (plan,))))
    if plan:
        # A planned leaf can be split, cancelled or never sent. Only bind
        # authorized evidence from the request behind a completed receipt.
        delivered=set(snapshot.get('_read_memory_chapters',[]))
        from memory_events import directory_chapters
        for row in store.db.execute("""SELECT DISTINCT json_extract(r.snapshot,'$.machine_reviewed_context'),
                json_extract(r.snapshot,'$.machine_context_coverage')
                FROM stage_tasks t JOIN requests r ON t.job=r.job
                WHERE t.plan=? AND t.state='completed' AND r.receipt IS NOT NULL
                AND json_extract(r.receipt,'$.review_id')=json_extract(t.result,'$.review_id')
                AND json_extract(r.snapshot,'$._memory_catalog.id')=?""",(plan,ref['id'])):
            delivered.update(m['chapter'] for m in json.loads(row[0] or '[]'))
            delivered.update(directory_chapters(json.loads(row[1] or '{}')))
        if delivered:
            snapshot['_read_memory_chapters']=sorted(delivered)
    if not keys:
        return
    if any(key != ref['id'] for key, _ in keys):
        raise Conflict('分窗補讀的記憶目錄與本次工作不符')
    _, catalog = memory_pages.catalog(store, snapshot)
    matches = set()
    for key,q in keys:
        rows=store.db.execute('SELECT chapter_ids FROM memory_usage WHERE catalog=? AND query=? AND request=?',(key,q,request)).fetchall() if request else []
        if plan:
            rows+=store.db.execute('''SELECT m.chapter_ids FROM memory_usage m JOIN requests r ON m.request=r.id
                JOIN stage_tasks t ON t.job=r.job WHERE t.plan=? AND t.state='completed' AND m.catalog=? AND m.query=?
                AND json_extract(r.receipt,'$.review_id')=json_extract(t.result,'$.review_id')''',(plan,key,q)).fetchall()
        if rows:
            matches.update(c for row in rows for c in json.loads(row[0]))
        else:
            matches.update(m['chapter'] for m in memory_pages.resolve(snapshot,catalog,q)[0])
    snapshot['_read_memory_chapters'] = sorted(matches.union(snapshot.get('_read_memory_chapters', [])))


def verify_packet(store, review, book):
    record = store.db.execute('SELECT snapshot FROM chapter_reviews WHERE id=? AND book=?',
                              (review, book)).fetchone()
    if not record:
        raise Conflict('找不到原始核對依據')
    original = json.loads(record[0])
    if not reference_examples.current_review(store, book, review, snapshot=original):
        raise Conflict('先前引用的譯例或卷內設定已變更，請重新檢查這個範圍')
    return original


def verify_origins(store, book, snapshot, config=None, *, owner=None):
    """A derivative can restrict scope but cannot renew or expand a grant."""
    # When several scopes were combined, their approval was recorded on the
    # child review. Pass only its actually adopted units back up their links.
    adopted = _adoptions(_original_result(store,owner)) if owner else {}
    queue = list(snapshot.get('_unit_origins', ()))
    seen = {}
    while queue:
        link = queue.pop()
        rid = link['review']
        # Two derived scopes can lead to disjoint units on the same review.
        seen_units = seen.setdefault((rid, link['run']), set())
        needed = set(link['units']) - seen_units
        if not needed:
            continue
        seen_units.update(needed)
        row = store.db.execute('SELECT snapshot FROM chapter_reviews WHERE id=? AND book=?',
                               (rid, book)).fetchone()
        if not row:
            raise Conflict('缺少局部理解的原始依據')
        parent = json.loads(row[0])
        import context_access
        context_access.check_snapshot(store, book, parent, history=True)
        reference_examples.guard(store, book, parent)
        verify_background(store, book, parent)
        if config:
            import hierarchy_context
            reference_examples.guard_destination(store, book, parent, config)
            hierarchy_context.verify(store, parent, config)
        changed = changed_sources(store, parent)
        if changed or parent.get('_scene_index') or parent.get('draft_chapters'):
            previous = store.db.execute('SELECT result FROM pipeline_chapters WHERE review=? AND run=?',
                                        (rid, link['run'])).fetchone()
            result = json.loads((previous and previous[0]) or '{}')
            proof = result.get('obligations', {}).get('dependencies', {})
            missing, rules = linked_dependencies(store, book, parent, proof)
            if affected(parent, proof, changed, missing=missing, rules=rules,
                        drafts=changed_drafts(store,parent,result,rid,
                            inherited={k:adopted[k] for k in needed if k in adopted})).intersection(needed):
                raise Conflict('先前理解所讀的原文或譯稿已改變')
        queue.extend(parent.get('_unit_origins', ()))
