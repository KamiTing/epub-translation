"""Per-issue decisions, their original evidence and historical graph batches."""
import json

import book_pipeline
import chapter_routes
import desktop_contract as contract
import desktop_snapshot
import desktop_workflow
import finalization
import hierarchy
import progress_cache
import resolution_graph
import resolution_queue
import review_state
from store import Conflict


def _pin(item):
    # An older analysis can have the same stable issue id and text basis, yet
    # different objections or evidence. Bind the actual item the reader saw.
    return dict(id=item['id'], basis=item['basis'], decision_version=item['decision_version'],
                revision=contract.digest({k:v for k,v in item.items() if k != 'claim_links'}))


def checked(store, bid, chapter, pin):
    contract.fields(pin, ('id','basis','decision_version','revision'))
    item = next((i for i in review_state.projection(store,bid)['issues'] if i['id'] == pin['id']), None)
    if not item or item['chapter'] != chapter or _pin(item) != pin:
        raise Conflict('此疑點、依據或判定已變更，請重新載入並核對。')
    return item


def repair(store, bid, unit, pin):
    item = checked(store, bid, unit['chapter'], pin)
    if (item['kind'] != 'translation' or item['unit_id'] != unit['id']
            or item['state'] not in ('open','warning','stale')):
        raise Conflict('請重新選取此區塊仍待處理的譯文疑點。')
    return dict(pin=pin, title=item['title'], reason=item['reason'], evidence=item.get('evidence') or '',
                instruction=('只修此引句中與下列問題有關的錯誤；不可擅猜姓名漢字：' + item['reason'])[:1000])


def _subject(item):
    value = item.get('payload') or {}
    if item['kind'] == 'claims':
        return value.get('statement') or value.get('text')
    if item['kind'] not in ('entities','aliases','relations'):
        return None
    people = {e['id']:e.get('target') or e.get('canonical_source',e['id'])
              for e in item.get('context_entities',())}
    if item['kind'] == 'relations':
        return ' · '.join((people.get(value[k],value[k]) if k != 'predicate' else value[k])
                          for k in ('subject_id','predicate','object_id'))
    return (value.get('canonical_source') or value.get('source','')) + ' → ' + value.get('target','')


def _detail(store, bid, item):
    from native_review import _candidate
    key, chapter = item['unit_id'], item['chapter']
    data = desktop_snapshot.snapshot(store,bid,dict(chapter=chapter,include_text=True))
    card = next((c for c in data['units'] if c['id'] == key), None)
    parts = [p for p in data['paragraphs'] if p['unit'] == key]
    history = review_state.history(store,bid,item['id'])
    actions = []
    payload = item.get('payload') or {}
    counter = [e['quote'] for e in payload.get('counter_evidence',[]) or payload.get('counter',[])
               if isinstance(e,dict) and e.get('quote')]
    result = dict(pin=_pin(item), unit=key, chapter=chapter, subject=_subject(item),
                  title=item['title'], kind=item['kind'], reason=item['reason'], state=item['state'],
                  evidence=item.get('evidence') or '', counter=counter, source_stale=item['source_stale'],
                  history=history, actions=actions, parts=parts, chapter_id=data['chapter_id'])
    if card:
        result.update(selected=card['selected'], version=card['version'], draft_version=card['draft_version'])
        if item['candidate'] and item['kind'] == 'translation':
            from audit_history import visible
            row = store.db.execute('SELECT text FROM revisions WHERE unit=? AND id=?',
                                   (key, item['candidate'])).fetchone()
            if row:
                result.update(candidate=visible(row[0]))
    # A reopen in human_decisions can also invalidate the unit's finalization.
    # Its explicit, reasoned block command must remain the only way to do that.
    if item['kind'] == 'finalization' or card and card['finalization'] in ('finalized','stale'):
        return dict(result, blocked='此區塊有定案保護。如需重開審查，請回區塊填寫原因並確認。')
    if key and not card:
        return dict(result, blocked='原區塊不在本章。請重新確認稿件。')
    if book_pipeline.active(store,bid) or card and (
            card['actions']['confirm']['reason'] in ('pipeline_active','unresolved_request','working_copy')
            or card.get('draft_blocked') in ('pipeline_active','unresolved_request')):
        return dict(result, blocked='請先處理暫存、進行中的工作或待查的派送，再重新載入。')
    if item['state'] in ('resolved','dismissed'):
        actions.append('reopen')
        return result
    if payload.get('dependencies') or item.get('requires_unit_approval'):
        result['blocked'] = '請先核對相依的人物與關係或整個區塊。單項判定不能代替定案。'
    elif item['kind'] == 'translation':
        actions.extend(('resolve','dismiss'))
    elif item['source_stale'] and item['kind'] in ('claims','entities','aliases','relations','relationship'):
        result['blocked'] = '人物或關係的依據已變更，請重新核對。'
    else:
        actions.extend(('confirm','dismiss'))
    if item['kind'] == 'translation' and card and card['actions']['edit']['enabled']:
        if data['source_language'] not in chapter_routes.LOCAL:
            actions.append('repair')
            result['tree_revision'] = hierarchy.tree(store,bid)['works'][0]['revision']
        if (not card['locked'] and result.get('candidate') and 'resolve' in actions
                and _candidate(store,bid,card,[item]) == item['candidate']):
            actions.append('adopt')
    return result


def _graphs(store, bid, chapter, offset):
    # A page is one historical attempt. Never mix q1 in one run with q1 in
    # another. Only project reader-facing quotes, never a plan or snapshot.
    row = store.db.execute("""SELECT a.*,count(*) OVER () AS total FROM machine_resolution_attempts a
        JOIN book_pipelines p ON p.id=a.run JOIN chapter_reviews r ON r.id=a.review AND r.book=p.book
        WHERE p.book=? AND a.chapter=? AND a.unit='@graph' AND json_extract(a.plan,'$.graph_version')=?
        ORDER BY a.created DESC,a.rowid DESC LIMIT 1 OFFSET ?""",
        (bid,chapter,resolution_graph.VERSION,offset)).fetchone()
    if not row:
        return dict(items=[],total=0,batches=[])
    steps = store.rows('SELECT step,result FROM machine_resolution_steps WHERE attempt=? ORDER BY rowid',
                       (row['id'],))
    detail = resolution_queue.detail(json.loads(row['plan']),json.loads(row['result'] or '{}'),steps)
    for item in detail['items']:
        for side in ('support','counter'):
            item[side] = [dict(id=q, quote=detail['citations'][q]['quote'],
                               unit=detail['citations'][q]['unit_id']) for q in item[side]]
    return dict(items=detail['items'], batches=detail['batches'], run=row['run'], created=row['created'],
                total=row['total'])


def _read(store, bid, body):
    chapter, view = body['chapter'], body['view']
    if view == 'detail':
        contract.fields(body, ('chapter','view','issue'))
        return _detail(store,bid,checked(store,bid,chapter,body['issue']))
    contract.fields(body, ('chapter','view','offset'), ('state','whole_book') if view == 'issues' else ())
    offset = body['offset']
    if type(offset) is not int or offset < 0:
        raise ValueError('無效的紀錄位置')
    if view == 'graphs':
        return _graphs(store,bid,chapter,offset)
    if view == 'archive':
        return review_state.decision_log(store,bid,offset)
    if view != 'issues' or type(body.get('whole_book',False)) is not bool:
        raise ValueError('無效的疑點檢閱範圍')
    page = review_state.issues(store,bid,None if body.get('whole_book') else chapter,
                               body.get('state','all'),offset)
    return dict(total=page['total'], items=[dict(pin=_pin(i), chapter=i['chapter'], unit=i['unit_id'],
                state=i['state'], title=i['title'], reason=i['reason']) for i in page['items']])


def handle(store, bid, body):
    if 'view' in body:
        with progress_cache.snapshot(store):
            return dict(_read(store,bid,body), book=bid, view=body['view'], chapter=body['chapter'])
    contract.fields(body, ('chapter','action','command_id','issue','decision','note'))
    command = contract.key(body['command_id'])
    intent = contract.digest(['native-review',body])
    with store.atomic_write():
        saved = contract._receipt(store,bid,command,intent)
        if saved:
            return dict(saved,replayed=True)
        book_pipeline.block_manual(store,bid)
        item = checked(store,bid,body['chapter'],body['issue'])
        action = body['decision']
        detail = _detail(store,bid,item)
        if action == 'repair' or action not in detail['actions']:
            raise Conflict('這項處置目前無法執行，請重新載入。')
        if item['unit_id']:
            desktop_workflow._ready(store,bid,{item['unit_id']},pipeline=False)
        if action == 'adopt':
            finalization.guard_model_edit(store,store.unit(item['unit_id']))
        review_state.decide(store,bid,item['id'],dict(action=action,note=body['note'],
                            basis=item['basis'],decision_version=item['decision_version']))
        return contract._record(store,bid,command,intent,
            dict(saved=True,state='saved',action='issue',decision=action,issue=detail['pin'],
                 unit=item['unit_id'],whole_unit_finalized=False,shared=False))
