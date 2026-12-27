"""D04. Independent text, shared facts and edition readiness on a chapter receipt."""
import copy
import json

import chapter_review
import check_targets
import fact_memory
import claim_guard
import graph_conflicts
import product_links
import workflow_policy
from store import Conflict
from reuse_evidence import fingerprint

VERSION = 'chapter_products.v1'


def pending(row):
    result = row['result'] if 'result' in row.keys() else None
    if result:
        value = json.loads(result)
        if value.get('products', {}).get('graph_pending'):
            return value
    return None


def _seal(row, result, saved):
    # Binding belongs to this run and these checks. It is not a new write grant.
    return fingerprint([row['run'], row['chapter'], row['review'], saved['snapshot'], saved['data'],
                        row['audit'], row['recheck'], result['obligations'], result['unit_outcomes'],
                        result['applied'], result['pending_units'], result['locked'],
                        result['products']['text'], result['products']['graph_pending']])


def rebound(store, row, original, checkpoint, saved):
    """Advance *only* selections adopted by this receipt, in a temporary read view."""
    if not checkpoint:
        return original
    product = checkpoint['products']
    if (product.get('version') != VERSION or product.get('review') != row['review']
            or product.get('checkpoint') != _seal(row, checkpoint, saved)):
        raise Conflict('正文採用回執與原核對基準不符，已保留原稿')
    bases = checkpoint['obligations']['basis']
    adoptions = {r['unit']: (r['original'], r['selected']) for r in store.rows(
        'SELECT * FROM review_adoptions WHERE run=? AND review=?', (row['run'], row['review']))}
    snap = copy.deepcopy(original)
    drafts = chapter_review.units(snap)
    for key in checkpoint['applied']:
        draft, basis = drafts.get(key), bases.get(key)
        if (not draft or not basis or adoptions.get(key) != (draft['revision'], basis['selected'])
                or basis['source_sha256'] != snap['_sources'][key]['source_sha256']):
            raise Conflict('缺少對應版本的正文採用回執，未繼續發布')
        draft.update(revision=basis['selected'], version=basis['version'])
        if key in snap.get('_window_basis', {}):
            snap['_window_basis'][key].update(revision=basis['selected'], version=basis['version'])
    return snap


def verify_dispatch(store, ref, original, saved):
    row = store.db.execute("""SELECT c.* FROM machine_resolution_attempts m JOIN pipeline_chapters c
        ON c.run=m.run AND c.chapter=m.chapter AND c.review=m.review
        WHERE m.id=? AND m.unit='@graph' AND c.review=?""", (ref.get('attempt'), ref['review'])).fetchone()
    previous = pending(row) if row else None
    snap = rebound(store, row, original, previous, saved)
    chapter_review.verify(store, snap, adopted_by=row['review'] if previous else None)


def select_graph(store, run, row, data, policy, resolved, *, confirmed=()):
    """Apply the same proof closure before and after graph adjudication."""
    from book_pipeline import items, memory
    all_items = items(data['entity_graph'])
    votes = [check_targets.graph_verdicts(all_items, json.loads(row[s] or '{}'), s)
             for s in ('audit', 'recheck')]
    judged = {v['id']: v for v in resolved.get('@graph', {}).get('graph', [])}
    graph = {k: [] for k in ('entities', 'aliases', 'relations')}
    if data.get('fact_graph'):
        graph['claims'] = []
    held = []
    for item in all_items:
        key, kind, value = item['id'], item['kind'], item['value']
        automatic = (policy['adoption'] == 'automatic' and workflow_policy.requirements(policy)
                     and all(check.get(key) == 'approved' for s, check in zip(('audit', 'recheck'), votes) if policy[s])
                     and not any(check.get(key) in ('rejected', 'uncertain') for check in votes))
        approved = automatic or judged.get(key, {}).get('verdict') == 'approved' or key in confirmed
        if approved and (kind != 'relations' or value['certainty'] == 'explicit'):
            graph[kind].append(value)
        else:
            held.append(item)
    entities = {e['id'] for e in graph['entities']}
    graph['aliases'] = [v for v in graph['aliases'] if v['entity_id'] in entities]
    graph['relations'] = [v for v in graph['relations'] if {v['subject_id'], v['object_id']} <= entities]
    graph, conflicts = graph_conflicts.filter_graph(graph, all_items, memory(store, run['book']), store.terms(run['book']))
    held = [i for i in all_items if i['value'] not in graph[i['kind']]]
    valid = set()
    if data.get('fact_graph'):
        valid = fact_memory.restrict(graph, data['fact_graph'], held)
        held = [i for i in all_items if i['value'] not in graph[i['kind']]]
    held.extend(data.get('analysis_deferred', []))
    return graph, held, bool(conflicts), valid, judged


def reused_owners(store, row, result, links):
    """Follow the original proof for reused positions, including later withdrawals."""
    local = {v['unit_id'] for v in links}
    reused = result.get('reuse_provenance', {})
    origins = {v['from_run'] for k,v in reused.items() if k not in local and v.get('from_run')}
    if not origins:
        return {}
    owners = {}
    for origin, raw in store.db.execute("""SELECT p.run,json_extract(p.result,'$.products.text')
            FROM pipeline_chapters p JOIN book_pipelines b ON p.run=b.id
            JOIN book_pipelines curr ON curr.book=b.book AND curr.id=?
            WHERE p.chapter=? AND p.run IN (SELECT value FROM json_each(?)) AND p.result IS NOT NULL""",
            (row['run'],row['chapter'],json.dumps(sorted(origins)))):
        text = json.loads(raw or '{}')
        previous = {v['unit_id']:origin for v in text.get('dependencies',())}
        previous.update(text.get('forwarded',{}))
        for key, owner in previous.items():
            if key not in local and reused.get(key,{}).get('from_run') == origin:
                owners[key] = owner
    return owners


def describe(store, row, result, data, approved, *, resolving=False, saved=None):
    basis = result['obligations']
    targets = basis['targets']
    links = list(product_links.project(data, set(targets), None))
    waiting = product_links.blocked(links, approved)
    # A mixed run can leave a position for a different review to settle.
    # Keep its owning receipt. A matching local claim id is not its verdict.
    forwarded = {key: value['from_run'] for key, value in result.get('waiting_reasons', {}).items()
                 if value['reason'] == 'claim_dependency' and value['review'] != row['review']}
    for key in forwarded:
        waiting[key] = result['waiting_reasons'][key]['positions']
    forwarded.update(reused_owners(store,row,result,links))
    pending_units = set(result.get('pending_units', [])) | set(result.get('locked', [])) | set(result['awaiting_confirmation'])
    ready = [u for u in targets if u not in pending_units and u not in waiting and u not in basis.get('pieces', {})]
    refs = result.get('pending_relationships', [])
    summaries = data.get('fact_graph', {}).get('summary_sentences', [])
    facts = data.get('fact_graph')
    issues = claim_guard.inspect(facts, data['entity_graph']) if facts else []
    active = [s['id'] for s in claim_guard.summaries(facts, approved, issues)] if facts else []
    published = sum(map(len, result.get('machine_reviewed_graph', {}).values()))
    memory_state = ('resolving' if resolving else 'partial' if (refs or issues) and published else
                    'pending' if refs or issues else 'published' if published else 'empty')
    # A volume boundary is only a suggestion. Its two ends may depend on different sentences.
    signal = data.get('fact_graph', {}).get('volume_signal', {})
    signals = {side: dict(summary=signal[side+'_ref'], state='available' if signal[side+'_ref'] in active else 'held')
               for side in ('opening','ending') if signal.get(side+'_ref')}
    product = dict(version=VERSION, review=row['review'], graph_pending=resolving,
        text=dict(state='ready' if len(ready) == len(targets) else 'partial' if ready else 'waiting',
                  ready_units=ready, total=len(targets), dependencies=links, waiting=waiting, forwarded=forwarded),
        memory=dict(state=memory_state, published=published, approved_ids=sorted(approved),
                    pending_ids=[i['id'] for i in refs], summary_ids=active, summary_total=len(summaries),
                    volume_signals=signals, publication_holds=issues),
        publication=dict(state='not_checked'))
    result['products'] = product
    if resolving:
        product['checkpoint'] = _seal(row, result, saved)
    return product


def status(result):
    """Small public counters, no manuscript, local proof IDs or selected revisions."""
    p = result.get('products')
    if not p:
        return None
    text, mem = p['text'], p['memory']
    return dict(text=text['state'], ready=len(text['ready_units']), total=text['total'],
                dependent=len(text['waiting']), memory=mem['state'], published=mem['published'],
                pending=len(mem['pending_ids']), summaries=len(mem['summary_ids']),
                summary_total=mem['summary_total'], publication=p['publication']['state'])


def approved_now(store, result):
    """A later adverse check revokes dependent uses, including on the reuse path."""
    product = result.get('products', {})
    valid = set(product.get('memory', {}).get('approved_ids', []))
    if not valid:
        return set()
    facts = fact_memory.active(store, product['review'])
    return valid.intersection(c['id'] for c in facts['claims']) if facts else set()


def holds(store, run, chapter, inputs, keys):
    """The newest covering receipt wins per unit, including limited reruns."""
    if not keys:
        return {}
    left = set(keys)
    routed = {}
    result = {}
    for row in store.db.execute("""SELECT p.run,p.result FROM pipeline_chapters p JOIN book_pipelines b
        ON p.run=b.id WHERE b.book=? AND p.chapter=? AND p.run!=? AND p.result IS NOT NULL
        ORDER BY b.created DESC,b.rowid DESC""", (run['book'], chapter, run.get('id') or '')):
        old = json.loads(row[1])
        product = old.get('products', {})
        covered = old.get('obligations', {}).get('basis', {})
        links = product.get('text', {}).get('dependencies')
        if product.get('reuse_slice'):
            continue
        forwarded = product.get('text', {}).get('forwarded', {})
        waiting = product_links.blocked(links, approved_now(store, old)) if links else {}
        for key in left.intersection(covered):
            if key in routed and routed[key] != row[0]:
                continue
            if key not in waiting and key not in forwarded:
                left.remove(key)
                continue
            unit = inputs.units[key] if inputs else store.unit(key)
            if key not in routed and any(covered[key][k] != unit[k] for k in ('source_sha256','selected','version')):
                left.remove(key)
                continue
            if key in forwarded:
                routed[key] = forwarded[key]
                continue
            left.remove(key)
            if key in waiting and covered[key]['source_sha256'] == unit['source_sha256']:
                result[key] = dict(reason='claim_dependency', review=product['review'],
                                   positions=waiting[key], from_run=row[0])
        if not left:
            break
    return result


def unchanged_slice(store, run, chapter, reused, waiting):
    """Reading a subset from an intact receipt must not replace that chapter's graph."""
    if str(chapter) not in json.loads(run['config']).get('unit_scope', {}):
        return False
    if any(x['reason'] != 'claim_dependency' for x in waiting.values()):
        return False
    if not (reused or waiting) or any(x.get('warning') for x in reused.values()):
        return False
    prev = store.db.execute("""SELECT p.result FROM pipeline_chapters p JOIN book_pipelines b ON p.run=b.id
        WHERE b.book=? AND p.chapter=? AND p.run!=? AND p.result IS NOT NULL
        AND NOT coalesce(json_extract(p.result,'$.products.reuse_slice'),0)
        ORDER BY b.created DESC,b.rowid DESC LIMIT 1""", (run['book'],chapter,run['id'])).fetchone()
    last = json.loads(prev[0]) if prev else {}
    if not last.get('products') or last['products'].get('graph_pending') or (
            last.get('workflow') != workflow_policy.normalize(json.loads(run['config']).get('workflow'))):
        return False
    basis = last['obligations']['basis']
    for key in set(reused) | set(waiting):
        unit = store.unit(key)
        if key not in basis or any(basis[key][k] != unit[k] for k in ('selected','version','source_sha256','locked')):
            return False
    return True


def inherit(store, run, row, reused, waiting):
    """Carry one intact chapter. No added permissions or new fact verdicts."""
    group = {k for k, v in waiting.items() if v['reason'] == 'claim_dependency'}
    keys = set(reused) | group
    if not keys or set(waiting) - group:
        return None
    prev = store.db.execute("""SELECT p.review,p.result,m.data,r.data AS original,r.snapshot
        FROM pipeline_chapters p JOIN book_pipelines b ON p.run=b.id
        JOIN chapter_reviews r ON r.id=p.review LEFT JOIN pipeline_memory m
        ON p.run=m.run AND p.chapter=m.chapter
        WHERE b.book=? AND p.chapter=? AND p.run!=? AND p.result IS NOT NULL
        ORDER BY b.created DESC,b.rowid DESC LIMIT 1""", (run['book'], row['chapter'], run['id'])).fetchone()
    if not prev:
        return None
    last = json.loads(prev['result'])
    product = last.get('products')
    if not product or product['review'] != prev['review'] or product.get('graph_pending'):
        return None
    if any(key not in group for key in product['text'].get('forwarded',{})):
        return None
    before = last['obligations']['basis']
    if set(before) != keys:
        return None
    for key, basis in before.items():
        unit = store.unit(key)
        if basis['source_sha256'] != unit['source_sha256']:
            return None
        if unit['selected'] != basis['selected'] or unit['version'] != basis['version']:
            if not store.db.execute("""SELECT 1 FROM review_adoptions WHERE review=? AND unit=?
                    AND original=? AND selected=?""", (prev['review'],key,basis['selected'],unit['selected'])).fetchone():
                return None
    import receipt_scope
    if receipt_scope.invalid_units(store, run['book'], prev['review'], json.loads(prev['snapshot']), last):
        return None
    facts = json.loads(prev['original'])
    graph = fact_memory.project_graph(store, prev['review'], json.loads(prev['data'])) if prev['data'] else {}
    return prev['review'], facts, graph, last


def position_note(data, link):
    """Use source offsets for navigation. Only expose the claim wording to the local UI."""
    claims = {c['id']: c['statement'] for c in data.get('fact_graph', {}).get('claims', [])}
    labels = [claims[k] for k in link['claim_refs'] if k in claims]
    if link.get('unresolved'):
        labels.append('跨視窗的依據尚未成立')
    return '原文第 {}–{} 字，等待確認「{}」。'.format(link['start_cp'] + 1, link['end_cp'], '、'.join(labels))


def human_change(store, book, item, action, decision):
    """Update only the fact closure. A graph click alone never changes selected prose."""
    from store import dumps
    import receipt_scope
    for origin in item.get('origins', [item['origin']]):
        if len(origin) != 4 or origin[0] != 'pipeline':
            continue
        _, run_id, chapter, key = origin
        saved = store.db.execute("""SELECT p.*,r.data,r.snapshot FROM pipeline_chapters p
            JOIN chapter_reviews r ON p.review=r.id WHERE p.run=? AND p.chapter=? AND r.book=?
            AND p.stage='done'""", (run_id, chapter, book)).fetchone()
        if not saved or not saved['result']:
            continue
        result = json.loads(saved['result'])
        product = result.get('products')
        data = json.loads(saved['data'])
        if (not product or product.get('graph_pending') or not data.get('fact_graph')
                or product['review'] != saved['review']):
            continue
        # A human decision may be valid for a carried projection. Verify against
        # its original checks; never synthesize approvals from a reused row.
        source = store.db.execute("""SELECT p.*,b.book FROM pipeline_chapters p
            JOIN book_pipelines b ON b.id=p.run WHERE b.book=? AND p.review=? AND p.chapter=?
            AND p.stage='done' AND (p.audit IS NOT NULL OR p.recheck IS NOT NULL
                OR json_extract(p.result,'$.obligations.dependencies') IS NOT NULL)
            ORDER BY b.created DESC,b.rowid DESC LIMIT 1""", (book,saved['review'],chapter)).fetchone()
        if not source:
            continue
        invalid = receipt_scope.invalid_units(store,book,source['review'],json.loads(saved['snapshot']),json.loads(source['result']))
        # A correction outside the cited evidence and the dependent positions
        # cannot be used to promote the old chapter, nor must it veto this decision.
        proof = {e['unit_id'] for e in data['fact_graph']['evidence']}
        proof.update(v['unit_id'] for v in data.get('text_dependencies', ()))
        if item.get('source_stale') or invalid.intersection(proof):
            continue
        if not any(i['id']==key and i['value']==item.get('payload') for i in result.get('graph_history', result['pending_relationships'])):
            continue
        original = json.loads(source['result'])
        memory = product['memory']
        human = dict(memory.get('human', {}))
        if action == 'confirm':
            human[key] = decision
        else:
            human.pop(key, None)
        machine = original['products']['memory'].get('adjudicated', [])
        resolved = {'@graph':dict(graph=[dict(id=i, verdict='approved') for i in machine])}
        graph, held, _, approved, _ = select_graph(store,dict(book=book),source,data,original['workflow'],resolved,confirmed=human)
        # Never use a confirmation on a different item to revive a withdrawn fact.
        withdrawn = set(memory['approved_ids']) - approved_now(store,result)
        if withdrawn:
            graph['claims'] = [v for v in graph['claims'] if v['id'] not in withdrawn]
            approved = fact_memory.restrict(graph, data['fact_graph'])
        fact_memory.activate(store,saved['review'],approved)
        store.db.execute('UPDATE pipeline_memory SET data=? WHERE run=? AND chapter=?',
                         (dumps(graph),run_id,chapter))
        # Keep the original issues and immutable votes available for reopening.
        effective = dict(result,machine_reviewed_graph=graph,pending_relationships=held)
        updated = describe(store,saved,effective,data,approved)
        updated['memory'].update(human=human,adjudicated=machine)
        result['products'] = updated
        store.db.execute('UPDATE pipeline_chapters SET result=? WHERE run=? AND chapter=?',
                         (dumps(result),run_id,chapter))


def combine(scopes, units, final_states):
    """Newest whole-unit evidence wins. A partial run has no authority outside it."""
    keys = [u['id'] for u in units]
    ready = {k for k in keys if final_states[k] == 'finalized'}
    held = set()
    advisories = {}
    pending = set()
    for receipt, public, relevant, valid, blocked, notices in scopes:
        if valid:
            ready.update(relevant.intersection(receipt['text']['ready_units']) - set(blocked))
        held.update(relevant.intersection(blocked))
        advisories.update({v['unit_id']: v for v in notices if v['unit_id'] in relevant})
        pending.update((receipt['review'], key) for key in receipt['memory']['pending_ids'])
    dependent = [k for k in keys if k in held and final_states[k] != 'finalized']
    # Only the latest memory has publication authority. Do not add approvals from older graphs.
    status = dict(scopes[0][1])
    state = 'ready' if len(ready) == len(keys) else 'partial' if ready else 'waiting'
    status.update(text=state, ready=len(ready), total=len(keys), dependent=len(dependent),
                  pending=len(pending), advisories=len(advisories))
    if pending and status['memory'] in ('published','empty'):
        status['memory'] = 'partial' if status['published'] else 'pending'
    return dict(products=status, dependent_units=dependent, dependency_notices=list(advisories.values()))


def selected_dependencies(store, result, *, valid=True, _active=None):
    """Read-only position checks. Never use these to authorize candidate adoption."""
    import selected_links
    product = result['products']
    current = approved_now(store, result) if _active is None else _active
    held = product_links.blocked(product['text']['dependencies'], current)
    if not held or not valid or product.get('graph_pending') or result.get('cross_chapter_conflict'):
        return held, {}
    return selected_links.project(store, result, held, current)


def display(store, result, final_states, valid, *, local=None):
    """Project the live dependency state without mutating the immutable application evidence."""
    product = result['products']
    active = approved_now(store,result)
    text = product['text']
    blocked, positions = selected_dependencies(store, result, valid=valid, _active=active)
    if local is not None:
        local.update(positions)
    targets = result['obligations']['targets']
    manual = {k for k in targets if final_states.get(k)=='finalized'}
    ready = (set(text['ready_units']) - set(blocked) if valid else set()) | manual
    public = status(result)
    public.update(text='ready' if len(ready)==len(targets) else 'partial' if ready else 'waiting',
                  ready=len(ready),dependent=len(set(blocked)-manual),advisories=len(set(blocked)&manual))
    if not valid:
        public.update(memory='stale', published=0, summaries=0)
    elif active != set(product['memory']['approved_ids']):
        facts = fact_memory.active(store, product['review'])
        original = result.get('machine_reviewed_graph')
        graph = fact_memory.project_graph(store,product['review'],original) if original else {}
        count = sum(len(graph.get(k,())) for k in ('entities','aliases','relations','claims'))
        public.update(memory='partial' if count else 'stale', published=count,
                      summaries=len(facts['summary_sentences']) if facts else 0)
    return public,blocked


def related(data, held, blocked):
    """Map a held phrase to the exact same-review decisions, never to namesakes."""
    facts = data.get('fact_graph')
    if not facts:
        return []
    refs = {ref for position in blocked for ref in position['claim_refs']}
    unresolved = {ref for position in blocked for ref in position.get('unresolved', [])}
    for claim in facts['claims']:
        if claim['id'] in refs:
            for key in ('subject','object'):
                refs.update(facts['entity_dependencies'].get(claim[key], ()))
    return [i['id'] for i in held
            if i['id'] in unresolved or fact_memory.dependencies(facts,[i]).intersection(refs)]


def navigation(rows, page):
    """Return destinations in the same book/chapter filter, including other pages."""
    if not any(i.get('claim_targets') for i in page):
        return page
    destinations = {}
    for idx,item in enumerate(rows):
        if item['kind'] not in ('claims','entities','aliases','relations'):
            continue
        value = item.get('payload') or {}
        name = value.get('statement') or value.get('canonical_source') or value.get('source') or value.get('predicate')
        if not name:
            continue
        for origin in item.get('origins', [item['origin']]):
            if len(origin)==4 and origin[0]=='pipeline':
                destinations[tuple(origin)] = dict(index=idx, id=item['id'], label=name[:100])
    result = []
    for item in page:
        prefix = tuple(item['origin'][:3])
        links = [destinations[prefix + (k,)] for k in item.get('claim_targets', [])
                 if prefix + (k,) in destinations]
        result.append(dict(item,claim_links=links) if links else item)
    return result
