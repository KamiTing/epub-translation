"""Read the original remote turn; never issue another model prompt to recover it."""
import hashlib,json
from store import Conflict

def inspect_codex(client,remote):
    if not remote.get('thread_id') or not remote.get('turn_id'):
        return {'state':'unknown','reason':'原派送未保存完整遠端識別，無法自動查回'}
    thread=client.call('thread/read',{'threadId':remote['thread_id'],'includeTurns':True},60).get('thread',{})
    if thread.get('id')!=remote['thread_id']:raise Conflict('遠端傳回其他工作，拒絕恢復')
    turn=next((t for t in thread.get('turns',[]) if t.get('id')==remote['turn_id']),None)
    if not turn:return {'state':'unknown','reason':'原回合不在可讀歷史中，未重送模型'}
    terminal=turn.get('status') in ('completed','failed','interrupted')
    if not terminal:return {'state':'running','reason':'原回合尚未結束，保留等待狀態'}
    # A final prose answer is not a submit receipt. Only the authorized tool's
    # exact arguments can be replayed through the normal source/version guards.
    candidates=[]
    for item in turn.get('items',[]):
        if item.get('type')!='mcpToolCall' or item.get('server')!='epub' or item.get('tool')!='epub_submit_candidates':continue
        args=item.get('arguments',{})
        if isinstance(args,str):
            try:args=json.loads(args)
            except ValueError:continue
        if not isinstance(args,dict) or args.get('request_id')!=remote['request'] or not isinstance(args.get('text'),str):continue
        candidates.append(args['text'])
    return {'state':'terminal','remote_status':turn['status'],'candidates':candidates,
            'sole_turn':len(thread.get('turns',[]))==1}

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
        return store.rows("""SELECT m.attempt,d.request,m.thread_id,m.turn_id,r.receipt
            FROM dispatch_remote m JOIN request_dispatches d ON d.id=m.attempt
            JOIN requests r ON r.id=d.request JOIN jobs j ON j.id=r.job
            WHERE m.provider='codex' AND json_extract(j.config,'$.backend')='codex'
            AND m.turn_id IS NOT NULL AND r.receipt IS NOT NULL
            AND coalesce(m.status,'')!='archived' AND (? IS NULL OR m.attempt=?)""",(attempt,attempt))
