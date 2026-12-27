"""Read the original remote turn; never issue another model prompt to recover it."""
import hashlib,json
from store import Conflict


def _turn(client,thread_id,turn_id):
    """Read-only, bounded pagination. Never open/resume a conversation to inspect it."""
    from providers import CodexRpcError
    params={'threadId':thread_id,'itemsView':'full','limit':8}
    seen=set()
    for _ in range(32):
        try:
            page=client.call('thread/turns/list',params.copy(),60)
        except CodexRpcError as error:
            if error.code!=-32601 or seen:raise
            # Older app servers do not implement the paginated method.
            thread=client.call('thread/read',{'threadId':thread_id,'includeTurns':True},60).get('thread',{})
            if thread.get('id')!=thread_id:raise Conflict('遠端傳回其他工作，拒絕恢復')
            page={'data':thread.get('turns',[])}
        if page.get('threadId',thread_id)!=thread_id or not isinstance(page.get('data'),list):
            raise Conflict('歷史回合與原工作不符')
        turns=page['data']
        cursor=page.get('nextCursor')
        matches=[t for t in turns if isinstance(t,dict) and t.get('id')==turn_id]
        if matches:
            if len(matches)!=1 or matches[0].get('itemsView','full')!='full':
                raise Conflict('無法確認完整的原回合')
            return matches[0],not seen and not cursor and len(turns)==1
        if not cursor:break
        if not isinstance(cursor,str) or cursor in seen:raise Conflict('歷史分頁異常，保留待確認')
        seen.add(cursor)
        params['cursor']=cursor
    return None,False

def inspect_codex(client,remote):
    if not remote.get('thread_id') or not remote.get('turn_id'):
        return {'state':'unknown','reason':'原派送未保存完整遠端識別，無法自動查回'}
    turn,sole=_turn(client,remote['thread_id'],remote['turn_id'])
    if not turn:return {'state':'unknown','reason':'原回合不在可讀歷史中，未重送模型'}
    terminal=turn.get('status') in ('completed','failed','interrupted')
    if not terminal:return {'state':'running','reason':'原回合尚未結束，保留等待狀態'}
    # A final prose answer is not a submit receipt. Only the authorized tool's
    # exact arguments can be replayed through the normal source/version guards.
    candidates=[]
    tools={'epub_submit_candidates'}
    if remote.get('task')=='extract_catalog':tools.add('epub_propose_catalog_changes')
    for item in turn.get('items',[]):
        if not isinstance(item,dict) or item.get('type')!='mcpToolCall' or item.get('server')!='epub' or item.get('tool') not in tools:continue
        args=item.get('arguments',{})
        if isinstance(args,str):
            try:args=json.loads(args)
            except ValueError:continue
        if not isinstance(args,dict) or args.get('request_id')!=remote['request'] or not isinstance(args.get('text'),str):continue
        candidates.append(args['text'])
    return {'state':'terminal','remote_status':turn['status'],'candidates':candidates,
            'sole_turn':sole}

def can_archive(client,remote):
    """Check the app-created single turn against its committed submission."""
    receipt=json.loads(remote['receipt']) if remote.get('receipt') else {}
    if not isinstance(receipt,dict) or receipt.get('saved') is not True or not receipt.get('hash'):
        return False
    result=inspect_codex(client,remote)
    if not result.get('sole_turn') or result.get('remote_status')!='completed':
        return False
    return any(hashlib.sha256(text.encode('utf-8')).hexdigest()==receipt['hash']
               for text in result['candidates'])

def archive_saved(client,remote):
    if not can_archive(client,remote):return False
    client.call('thread/archive',{'threadId':remote['thread_id']},30)
    return True

def pending_archives(store,attempt=None):
    import dispatch_state
    with store.lock,store.db:
        dispatch_state.setup(store)
        return store.rows("""SELECT m.attempt,d.request,m.thread_id,m.turn_id,r.receipt,
            coalesce(c.origin,'desktop-v0') AS origin,c.principal,json_extract(r.snapshot,'$.task') AS task
            FROM dispatch_remote m JOIN request_dispatches d ON d.id=m.attempt
            LEFT JOIN dispatch_codex c ON c.attempt=m.attempt
            JOIN requests r ON r.id=d.request JOIN jobs j ON j.id=r.job
            WHERE m.provider='codex' AND json_extract(j.config,'$.backend')='codex'
            AND m.turn_id IS NOT NULL AND r.receipt IS NOT NULL
            AND coalesce(m.status,'')!='archived' AND (? IS NULL OR m.attempt=?)""",(attempt,attempt))
