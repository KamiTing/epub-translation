"""Changes to a paused run. Generation zero is the original step namespace.

A policy revision is not a retry. Only an explicit transition into retry starts
a new namespace for a finished warning. Steps and seals never move or change.
"""
import json
import re

import dispatch_state
from reuse_evidence import fingerprint
from store import Conflict, dumps


def prefix(generation):
    return f'g{generation}/' if generation else ''


def revision(store, run):
    row = store.db.execute('SELECT id FROM pipeline_policy_changes WHERE run=? ORDER BY rowid DESC LIMIT 1',
                           (run,)).fetchone()
    return row[0] if row else 'initial'


def blocked(store, run):
    # The dispatch table is lazy in older libraries. A preview must not create it.
    if not store.db.execute("SELECT 1 FROM sqlite_master WHERE name='request_dispatches'").fetchone():
        return False
    return bool(store.db.execute(f"""SELECT 1 FROM request_dispatches d JOIN requests r ON r.id=d.request
        JOIN jobs j ON j.id=r.job WHERE d.state IN {dispatch_state.OPEN} AND r.receipt IS NULL
        AND (json_extract(j.config,'$._pipeline_id')=? OR EXISTS (
            SELECT 1 FROM machine_resolution_steps s JOIN machine_resolution_attempts a ON a.id=s.attempt
            WHERE s.job=j.id AND a.run=?)) LIMIT 1""",(run,run)).fetchone())


def new_retry(previous, policy):
    return policy['review_mode']=='machine' and policy['retry_unresolved'] and (
        not previous['retry_unresolved'] or previous['review_mode']!='machine')


def selection(store, row, previous, policy):
    """A saved retry option is not a new instruction for completed chapters."""
    retry=new_retry(previous,policy)
    extend=set()
    if policy['review_mode']=='machine' and previous['review_mode']=='machine':
        for r in store.db.execute("""SELECT unit,plan,result FROM machine_resolution_attempts
                WHERE run=? AND chapter=? AND review=? AND unit!='@graph'""",
                (row['run'],row['chapter'],row['review'])):
            # Do not let an older warning cancel an already saved extension
            # when the paused user saves the same policy a second time.
            if (not r['result'] or (
                    policy['max_repair_rounds']>previous['max_repair_rounds']
                    and json.loads(r['result']).get('exhausted')
                    and json.loads(r['plan'])['limit']<policy['max_repair_rounds'])):
                extend.add(r['unit'])
    return dict(retry=retry,extend=extend,run=row['run'])


def changes(store, row, plan, previous, policy):
    """Derive a token-bound plan for *existing* attempts on the same review."""
    cp = plan.get('checkpoint')
    if (not cp or not cp.get('review') or plan['next_stage']!='resolve'
            or policy['review_mode']!='machine'):
        return []
    targets = set(plan['targets'])
    retry = new_retry(previous,policy)
    result = []
    positions={k:i for i,(k,) in enumerate(store.db.execute("""SELECT id FROM units
        WHERE book=(SELECT book FROM book_pipelines WHERE id=?) AND chapter=?
        AND id NOT IN (SELECT member FROM unit_groups) ORDER BY ordinal""",(row['run'],row['chapter'])))}
    for record in store.rows("""SELECT a.id,a.plan,a.result,a.unit FROM machine_resolution_attempts a
            JOIN units u ON u.id=a.unit WHERE a.run=? AND a.chapter=? AND a.review=? ORDER BY u.ordinal""",
            (row['run'],row['chapter'],cp['review'])):
        if record['unit'] not in targets or record['unit'] not in positions:
            continue
        saved = json.loads(record['plan'])
        outcome = json.loads(record['result'] or '{}')
        generation = saved.get('generation',0)
        pattern = re.compile(re.escape(prefix(generation))+r'(?:judge|repair|verify|verify_recheck)([0-9]+)')
        steps = list(map(tuple,store.db.execute("""SELECT step,job,result FROM machine_resolution_steps
            WHERE attempt=? ORDER BY rowid""",(record['id'],))))
        used = max((int(m[1]) for step,_,_ in steps if (m:=pattern.fullmatch(step))),default=0)
        limit = policy['max_repair_rounds']
        if not outcome:
            action = 'continue'
        elif outcome.get('status')=='warning' and retry and outcome.get('route')!='hold':
            action = 'retry'
        elif outcome.get('exhausted') and used<limit:
            action = 'extend'
        else:
            action = 'preserve'
        remaining = limit if action=='retry' else 0 if action=='preserve' else max(0,limit-used)
        result.append(dict(attempt=record['id'],unit=record['unit'],ordinal=positions[record['unit']],
                           generation=generation,action=action,used=used,limit=limit,
                           remaining=remaining,previous_limit=saved['limit'],
                           basis=fingerprint([record['plan'],record['result'],steps])))
    return result


def commit(store, changes, policy_id, review):
    for item in changes:
        attempt = item['attempt']
        row = store.db.execute('SELECT plan,result,review FROM machine_resolution_attempts WHERE id=?',
                               (attempt,)).fetchone()
        plan = json.loads(row['plan'])
        # A narrower execution view gets a new review ID. Keep the attempt
        # and step IDs: their sealed responses belong to this exact unit.
        if row['review']!=review:
            plan.setdefault('previous_reviews',[]).append(row['review'])
        if item['action'] in ('retry','extend'):
            # Keep the prior result even if the new generation is interrupted.
            plan.setdefault('history',[]).append(dict(generation=item['generation'],
                policy=plan.get('policy','initial'),limit=plan['limit'],used=item['used'],
                result=json.loads(row['result']),action=item['action']))
            if item['action']=='retry':
                plan['generation']=item['generation']+1
                plan['refresh_context']=True
        preserve=item['action']=='preserve'
        if not preserve:
            plan.update(limit=item['limit'],policy=policy_id)
        updated=store.db.execute("""UPDATE machine_resolution_attempts SET review=?,plan=?,result=?
            WHERE id=? AND review=? AND plan=? AND result IS ?""",
            (review,dumps(plan),row['result'] if preserve else None,attempt,row['review'],row['plan'],row['result']))
        if updated.rowcount!=1:
            raise Conflict('自動修正進度已變更，請重新預覽')
