"""One saved passage, one optional dispatch, no implicit selection of its reply."""
import json

import chapter_routes
import desktop_correction
import desktop_work
import desktop_workflow
import dispatch_state
import finalization
import model_routes
import native_issues
from desktop_contract import Rejected, digest, fields, query_args


def _plan(store, bid, spec):
    fields(spec, ('query','paragraph_id','before','range_utf16','selected','version',
                  'draft_version','instruction','profile'), ('issue',))
    query = query_args(spec['query'])
    if (not isinstance(spec['instruction'],str)
            or len(spec['instruction'])>1000 or not isinstance(spec['profile'],dict)
            or 'api_key' in spec['profile']):
        raise ValueError('請重新確認章段、修正要求和模型')
    profile = desktop_workflow._profiles({'understanding':spec['profile']})['understanding']
    model_routes.validate('understanding', profile, job=True)
    if (not profile.get('model') or profile.get('backend') not in model_routes.MODEL_BACKENDS
            or profile.get('output_mode') not in (None,'structured','legacy')):
        raise ValueError('請先設定支援結構化修正的長篇理解模型')
    chapter_routes.require_model(store,bid,[query['chapter']])
    unit,card,block,_ = desktop_correction._target(store,bid,query,spec['paragraph_id'])
    finalization.guard_model_edit(store,unit)
    desktop_workflow._ready(store,bid,{unit['id']},pipeline=False)
    if any(type(spec[k]) is not type(card[k]) or spec[k]!=card[k]
           for k in ('version','selected','draft_version')):
        raise Rejected('stale_preview','譯稿已變更，請回原段重新框選')
    _,_,a,b = desktop_correction.locate(unit,block,spec['before'],spec['range_utf16'])
    issue = None
    if 'issue' in spec:
        if spec['instruction']:
            raise ValueError('指定疑點的修正理由由原判定帶入，請勿混用其他要求')
        issue = native_issues.repair(store,bid,unit,spec['issue'])
    selection = dict(base_revision_id=card['selected'],unit_version=card['version'],
                     start=a,end=b,text=spec['before'],
                     instruction=issue['instruction'] if issue else spec['instruction'])
    plan = dict(preview_revision=digest([bid,spec,card['verification_basis'],selection]),
                query=query,chapter=query['chapter'],paragraph_id=spec['paragraph_id'],unit_id=unit['id'],
                draft_version=card['draft_version'],range_utf16=spec['range_utf16'],
                model=profile['model'],backend=profile['backend'],effort=profile.get('reasoning_effort','auto'),
                endpoint=profile.get('base_url','') if profile['backend'] in model_routes.API_BACKENDS else '')
    if issue:
        # Keep decision identifiers local to the preview and durable receipt.
        # Only this issue's reason and the exact validated span go to the model.
        plan.update(issue=issue, selected=card['selected'], version=card['version'])
    return plan, dict(book=bid,scope='selected',unit=unit['id'],only_missing=False,
                      selection=selection,config=dict(profile, task='rewrite_selection'))


def preview(store,bid,spec):
    return _plan(store,bid,spec)[0]


def launch(store,bid,spec,revision,keys,start):
    plan, args = _plan(store,bid,spec)
    if plan['preview_revision'] != revision:
        raise Rejected('stale_preview','選稿或派送設定已變更，請重新預覽')
    if keys:
        fields(keys, ('understanding',))
        model_routes.attach_api_key(args['config'], keys['understanding'])
    if latest(store,bid)['state'] in ('ready','running'):
        raise Rejected('pending_result','請先處理上一次的局部重譯')
    result = start(args)
    return dict(plan, action='suggest',state='accepted',job_id=result['id'])


def _result(store,bid):
    row = store.db.execute("""SELECT result FROM desktop_commands_v1 WHERE book=?
        AND json_extract(result,'$.action')='suggest' AND json_extract(result,'$.state')='accepted'
        ORDER BY rowid DESC LIMIT 1""",(bid,)).fetchone()
    if not row:
        return dict(state='none'),None
    data = json.loads(row[0])
    command = data['command_id']
    if store.db.execute("""SELECT 1 FROM desktop_commands_v1 WHERE book=?
            AND json_extract(result,'$.suggestion_id')=?""",(bid,command)).fetchone():
        return dict(state='none'),None
    job = data['job_id']
    info = store.db.execute('SELECT state,config FROM jobs WHERE book=? AND id=?',(bid,job)).fetchone()
    if not info:
        return dict(state='none'),None
    dispatches,unresolved = desktop_work._deliveries(store.db,bid,job,False)
    records = [json.loads(x[0]) for x in store.db.execute('SELECT data FROM model_usage WHERE job=?',(job,))]
    total = (sum(r['input_tokens']+r['output_tokens'] for r in records)
             if records and all(r.get('known') for r in records) else None)
    running = info['state'] in ('running','queued','paused')
    status = dict(state='running' if running else 'failed',suggestion_id=command,job_id=job,
                  model=data['model'],chapter=data['chapter'],unit_id=data['unit_id'],
                  paragraph_id=data['paragraph_id'],dispatches=dispatches,tokens=total,
                  unresolved=unresolved,range_utf16=data['range_utf16'])
    if 'issue' in data:
        status.update(issue=data['issue'],selected=data['selected'],version=data['version'])
    if running:
        return status,None
    if info['state']!='completed':
        span = json.loads(info['config']).get('selection',{})
        current = store.unit(data['unit_id'])
        if (current['selected'],current['version']) != (span.get('base_revision_id'),span.get('unit_version')):
            status.update(state='stale')
        return status,None
    row = store.db.execute("""SELECT r.id,r.snapshot,r.receipt,c.text FROM requests r
        JOIN revisions c ON c.id=json_extract(r.receipt,'$.candidate_id') AND c.unit=r.unit AND c.request=r.id
        WHERE r.job=? AND r.unit=?""",(job,data['unit_id'])).fetchone()
    if not row:
        return status,None
    snapshot = json.loads(row['snapshot'])
    span,base = snapshot['selection'],snapshot['current_translation']
    left,right = span['start'],span['end']
    after = row['text'][left:len(row['text'])-(len(base)-right)]
    if row['text'] != base[:left] + after + base[right:]:
        return status,None
    spec = dict(query=data['query'],paragraph_id=data['paragraph_id'],
                before=span['text'],after=after,range_utf16=data['range_utf16'],
                selected=span['base_revision_id'], version=span['unit_version'],
                draft_version=data['draft_version'])
    status.update(before=spec['before'],after=after)
    if spec['before']==after:
        status.update(state='unchanged')
    elif json.loads(row['receipt']).get('new_name_conflicts'):
        status.update(state='name_conflict')
    else:
        try:
            # Recheck original delivery pins, including a later series withdrawal.
            dispatch_state.check(store,row['id'],snapshot,legacy=True)
            if 'issue' in data:
                unit = store.unit(data['unit_id'])
                finalization.guard_model_edit(store,unit)
                issue = native_issues.repair(store,bid,unit,data['issue']['pin'])
                if (issue != data['issue'] or span['instruction'] != issue['instruction']
                        or (data['selected'],data['version']) != (span['base_revision_id'],span['unit_version'])):
                    raise ValueError('適用疑點已改變')
            view,content = desktop_correction.plan(store,bid,spec)
            if content != row['text']:
                raise ValueError('替換內容已變更')
            status.update(state='ready',correction=view['preview_revision'])
        except ValueError:
            status.update(state='stale')
    return status,spec


def latest(store,bid):
    result,_ = _result(store,bid)
    return dict(result, preview_revision=digest(result))


def resolve(store,bid,action,spec,revision):
    fields(spec, ('suggestion_id',))
    status,edit = _result(store,bid)
    if (status.get('suggestion_id') != spec['suggestion_id'] or digest(status)!=revision
            or status['state'] in ('none','running')):
        raise Rejected('stale_preview','局部重譯或選稿已變更，請重新比較')
    if action=='adopt':
        if status['state']!='ready':
            raise Rejected('action_blocked','這份候選現在無法套用')
        result = desktop_correction.apply(store,bid,edit,status['correction'])
    else:
        result = dict(state='saved',action='dismiss')
    store.event('desktop.'+action,dict(book=bid,unit=status['unit_id'],job=status['job_id']))
    if 'issue' in status:
        result.update(issue=status['issue']['pin'])
    return dict(result,suggestion_id=spec['suggestion_id'],preview_revision=revision)
