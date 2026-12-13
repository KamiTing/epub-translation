"""Durable per-stage graph batches. A receipt is the only continuation cursor."""
import json
import time

import chapter_review
import dispatch_state
import input_integrity
import resolution_graph as graph
import workflow_policy
from reuse_evidence import fingerprint
from store import Conflict, dumps, uid


def _attempt(store, run, row):
    return store.db.execute("""SELECT * FROM machine_resolution_attempts
        WHERE run=? AND chapter=? AND unit='@graph' AND review=?""",
        (run['id'], row['chapter'], row['review'])).fetchone()


def _legacy(store, attempt, old, plan):
    """Retain sealed 0.29 decisions only if their quotes still belong to this item."""
    for stage in plan['stages']:
        step = 'graph1' if stage == 'audit' else 'graph_recheck1'
        saved = store.db.execute('SELECT * FROM machine_resolution_steps WHERE attempt=? AND step=?',
                                 (attempt, step)).fetchone()
        if not saved:
            continue
        dispatch_state.require_job_ready(store, saved['job'])
        request = store.db.execute('SELECT receipt FROM requests WHERE job=? AND receipt IS NOT NULL ORDER BY rowid DESC LIMIT 1',
                                   (saved['job'],)).fetchone()
        seal = json.loads(request[0]) if request else {}
        if not saved['result'] or not seal.get('saved') or seal.get('resolution') != dict(attempt=attempt, step=step):
            plan['blocked'].update(dict.fromkeys(plan['context']['items'], '舊工作這一批缺少回執，未自動重送'))
            continue
        before = {i['id']: i['value'] for i in old['context']['graph_items']}
        ctx = plan['context']
        for d in json.loads(saved['result'])['decisions']:
            key, e = d['id'], d['evidence']
            if key not in ctx['items'] or key in plan['blocked']:
                continue
            it = ctx['items'][key]
            refs = [q for q in (it['support_ids'] if d['verdict']=='approved' else graph.quote_ids(ctx, it)) if ctx['citations'][q]['unit_id'] == e['unit_id']
                    and e['quote'] in ctx['citations'][q]['quote']]
            if (not refs or any(before.get(key, {}).get(k) != v for k, v in it['value'].items())
                    or any(ctx['proofs'][p]['counter'] for p in it['proof_ids'])):
                plan['blocked'][key] = '舊判定未能確認本項完整證據，保留待確認'
                continue
            plan.setdefault('legacy', {}).setdefault(stage, []).append(dict(d, legacy=True))


def create(store, run, row, profiles, original, data, unresolved, old):
    import book_pipeline
    attempt = old['id'] if old else uid()
    plan = graph.catalog(store, row, original, data, unresolved)
    plan['stages'] = list(workflow_policy.requirements(profiles.get('workflow')))
    if old:
        _legacy(store, attempt, json.loads(old['plan']), plan)
    all_ids = list(plan['context']['items'])
    plan['windows'] = {}
    for stage in plan['stages']:
        config = book_pipeline.profile_for_stage(profiles, stage)
        done = {d['id'] for d in plan.get('legacy', {}).get(stage, [])}
        ids = [i for i in all_ids if i not in plan['blocked'] and i not in done]
        plan['windows'][stage] = graph.windows(plan, config, stage, ids)
    plan['progress'] = dict(total=len(all_ids), held=len(plan['blocked']),
                            counts={s: len(plan.get('legacy', {}).get(s, [])) for s in plan['stages']})
    if old:
        store.db.execute('UPDATE machine_resolution_attempts SET plan=? WHERE id=?', (dumps(plan), attempt))
    else:
        store.db.execute('INSERT INTO machine_resolution_attempts VALUES(?,?,?,?,?,?,NULL,?)',
                         (attempt, run['id'], row['chapter'], '@graph', row['review'], dumps(plan), time.time()))
    return attempt, plan


def receipt(ref, value):
    return dict(completed_ids=[d['id'] for d in value['decisions']], remaining_ids=value['remaining_ids'],
                decision_hash=fingerprint([ref, value]))


def _read(store, attempt, step, snap):
    saved = store.db.execute("""SELECT s.job,s.result,r.receipt FROM machine_resolution_steps s
        LEFT JOIN requests r ON r.job=s.job AND r.receipt IS NOT NULL
        WHERE s.attempt=? AND s.step=? ORDER BY r.rowid DESC LIMIT 1""", (attempt, step)).fetchone()
    if not saved:
        return None
    if not saved['result']:
        dispatch_state.require_job_ready(store, saved['job'])
        state = input_integrity.job_state(store, saved['job'])
        if any(i['code'] == 'OUTPUT_TRUNCATED' for i in state.get('input_issues', [])):
            return {'truncated': True}
        job = store.db.execute('SELECT error FROM jobs WHERE id=?', (saved['job'],)).fetchone()
        return {'failure': (job[0] if job and job[0] else '此批未保存有效判定，未自動重送')[:500]}
    result = json.loads(saved['result'])
    seal = json.loads(saved['receipt'] or '{}')
    ref = snap['_resolution']
    if (not seal.get('saved') or seal.get('resolution') != ref
            or seal.get('graph_progress') != receipt(ref, result)):
        raise Conflict('關係分批回執與判定不符，未採用')
    raw = dict(decisions=[{k: v for k, v in d.items() if k != 'evidence'} for d in result['decisions']],
               remaining_ids=result['remaining_ids'])
    if graph.parse(snap, raw) != result:
        raise Conflict('關係分批的必要證據已變更')
    return result


def combine(plan, checks, blocked):
    """An approved dependent cannot outlive a rejected or missing parent."""
    votes = {s: {d['id']: d for d in rows} for s, rows in checks.items()}
    decisions = {}
    for key, it in plan['context']['items'].items():
        rows = [v[key] for v in votes.values() if key in v]
        value = it['value']
        reason = blocked.get(key, '')
        if not reason and len(rows) != len(plan['stages']):
            reason = '仍缺少必要的審核或複查判定'
        if not reason and ((it['kind'] == 'relations' and value.get('certainty') != 'explicit')
                           or (it['kind'] == 'claims' and value.get('certainty') == 'hypothesis')):
            reason = '原主張仍是推測，未作為已確認關係'
        verdict = ('rejected' if any(d['verdict'] == 'rejected' for d in rows)
                   else 'uncertain' if reason or any(d['verdict'] != 'approved' for d in rows) else 'approved')
        chosen = next((d for d in rows if d['verdict'] == verdict), {})
        decisions[key] = dict(chosen, id=key, verdict=verdict,
                              reason=reason or '；'.join(d['reason'] for d in rows)[:2000])
    changed = True
    while changed:
        changed = False
        for key, d in decisions.items():
            if d['verdict'] != 'approved':
                continue
            missing = [k for k in plan['context']['items'][key]['dependencies']
                       if decisions[k]['verdict'] != 'approved']
            if missing:
                d.update(verdict='uncertain', reason='必要人物身分或主張尚未成立，保留待確認', blocked_by=missing)
                changed = True
    return dict(graph=list(decisions.values()), checks=checks, blocked=blocked, graph_version=graph.VERSION)


def _walk(store, plan, attempt, dispatch=None, stopped=lambda: False):
    """Replay the immutable plan, skipping every completed ID, including partial replies."""
    checks = {s: list(plan.get('legacy', {}).get(s, [])) for s in plan['stages']}
    blocked = dict(plan['blocked'])
    for stage in plan['stages']:
        queue = list(reversed(plan['windows'][stage]))
        while queue:
            if stopped():
                return None
            ids = [i for i in queue.pop() if i not in blocked]
            if not ids:
                continue
            step = 'graph_' + stage + '_' + fingerprint(ids)[:20]
            snap = graph.packet(plan, stage, ids, attempt, step)
            with store.lock:
                graph.verify(store, snap)
                saved = _read(store, attempt, step, snap)
            if saved is None:
                if not dispatch:
                    raise Conflict('關係分批缺少已保存的判定，不得套用')
                try:
                    dispatch(step, snap)
                except InterruptedError:
                    return None
                except (Conflict, dispatch_state.DeliveryUnknown):
                    raise
                except Exception as exc:
                    # A positive OUTPUT_TRUNCATED receipt is the only basis for splitting.
                    with store.lock:
                        saved = _read(store, attempt, step, snap)
                    if saved is None:
                        raise ValueError('關係分批尚未建立派送，請檢查模型設定') from exc
                if saved is None:
                    with store.lock:
                        saved = _read(store, attempt, step, snap)
                    if saved is None:
                        raise Conflict('關係分批沒有對應的工作回執')
            if saved.get('truncated'):
                if len(ids) == 1:
                    blocked[ids[0]] = '單項回覆仍被截斷，保留待確認'
                else:
                    mid = len(ids) // 2
                    queue.extend([ids[mid:], ids[:mid]])
            elif saved.get('failure'):
                blocked.update(dict.fromkeys(ids, saved['failure']))
            else:
                checks[stage].extend(saved['decisions'])
                if saved['remaining_ids']:
                    queue.append(saved['remaining_ids'])
    return combine(plan, checks, blocked)


def process(store, run, row, profiles, execute, stopped, original, data, unresolved):
    if stopped():
        return False
    with store.lock, store.db:
        old = _attempt(store, run, row)
        if old and old['result']:
            return True
        plan = json.loads(old['plan']) if old else {}
        if plan.get('graph_version') == graph.VERSION:
            attempt = old['id']
        else:
            attempt, plan = create(store, run, row, profiles, original, data, unresolved, old)
        guard(store, plan, profiles)
    result = _walk(store, plan, attempt,
                   lambda step, snap: execute(run, row, profiles, attempt, step, snap), stopped)
    if result is None:
        return False
    with store.lock, store.db:
        guard(store, plan, profiles)
        store.db.execute('UPDATE machine_resolution_attempts SET result=? WHERE id=?', (dumps(result), attempt))
    return True


def guard(store, plan, profiles):
    if plan['stages'] != list(workflow_policy.requirements(profiles.get('workflow'))):
        raise Conflict('必要驗證階段與分批計畫不一致')
    chapter_review.verify(store, plan['snapshot'])
    graph.verify(store, dict(plan['snapshot'], _resolution=plan))


def validate(store, run, row, result):
    saved = _attempt(store, run, row)
    plan = json.loads(saved['plan'])
    if plan.get('graph_version') == graph.VERSION:
        guard(store, plan, json.loads(run['config']))
        if result != _walk(store, plan, saved['id']):
            raise Conflict('關係結果與已保存的分批判定不符，未採用')


def progress(store, chapter):
    if not chapter.get('review'):
        return None
    record = store.db.execute("""SELECT id,json_extract(plan,'$.progress') schedule,
        json_extract(result,'$.graph') decisions FROM machine_resolution_attempts
        WHERE run=? AND chapter=? AND unit='@graph' AND review=?""",
        (chapter.get('run'), chapter['chapter'], chapter['review'])).fetchone()
    if not record or not record['schedule']:
        return None
    schedule = json.loads(record['schedule'])
    counts = schedule['counts']
    batches = 0
    for saved in store.rows("""SELECT step, json_array_length(result,'$.decisions') n
            FROM machine_resolution_steps WHERE attempt=? AND result IS NOT NULL""", (record['id'],)):
        for stage in counts:
            if saved['step'].startswith('graph_' + stage + '_'):
                counts[stage] += saved['n']
                batches += 1
    complete = record['decisions'] is not None
    if complete:
        schedule['held'] = sum(d['verdict'] != 'approved' for d in json.loads(record['decisions']))
    schedule.update(complete=complete, batches=batches)
    return schedule


def detail(plan, out, steps):
    ctx = plan['context']
    votes = {d['id']: d for d in out.get('graph', [])}
    people = {k: e.get('target') or e.get('canonical_source', k) for k, e in ctx['entities'].items()}
    rows, batches = [], []
    for s in steps:
        stage = 'recheck' if 'recheck' in s['step'] else 'audit'
        r = json.loads(s['result']) if s['result'] else {}
        batches.append(dict(stage=stage, saved=len(r.get('decisions', [])),
                            remaining=len(r.get('remaining_ids', [])), sealed=bool(r)))
    for key, it in ctx['items'].items():
        v = it['value']
        if it['kind'] == 'entities':
            label = v['canonical_source'] + ' → ' + v['target']
        elif it['kind'] == 'aliases':
            label = v.get('source', '') + ' → ' + v.get('target', '') + '（' + people.get(v['entity_id'], '') + '）'
        elif it['kind'] == 'relations':
            label = ' · '.join([people.get(v['subject_id'], ''), v['predicate'], people.get(v['object_id'], '')])
        else:
            label = v['statement']
        d = votes.get(key, {})
        refs = {side: list(dict.fromkeys(q for p in it['proof_ids'] for q in ctx['proofs'][p][side]))
                for side in ('support', 'counter')}
        rows.append(dict(label=label, kind=it['kind'], verdict=d.get('verdict'),
                         reason=d.get('reason', plan['blocked'].get(key, '')), **refs))
    return dict(items=rows, citations=ctx['citations'], batches=batches)
