"""Explicit whole-draft approval, independent of provider and workflow settings."""
import json
from reuse_evidence import fingerprint
from term_forms import mappings,sources

def stamp(store,u):
    revision=store.db.execute('SELECT text FROM revisions WHERE id=?',(u['selected'],)).fetchone()
    dependencies=[]
    from person_search import current_choices
    local_choices=current_choices(store,u)
    if local_choices:dependencies.append({'occurrence_choices':local_choices})
    for term in store.terms(u['book']):
        if term['kind']=='記憶':
            dependencies.append({'guidance':term['target'],'note':term.get('note','')})
        elif any(s and s in u['source_text'] for s in sources(term)):
            dependencies.append({'kind':term['kind'],'forms':sorted(mappings(term)),
                                 'aliases':sorted(term.get('aliases',[]))})
    return {'source':fingerprint(u['source_text']),
            'text':fingerprint(revision['text'] if revision else None),
            'format':fingerprint([u.get('mapping'),u.get('parts'),u.get('boundaries')]),
            'dependencies':fingerprint(sorted(dependencies,key=lambda x:json.dumps(x,sort_keys=True)))}

def status(store,u):
    d=store.db.execute("SELECT * FROM human_decisions WHERE book=? AND issue=? ORDER BY created DESC,rowid DESC LIMIT 1",(u['book'],'unit:'+u['id'])).fetchone()
    if not d or d['action']!='confirm':return {'state':'none'}
    d=dict(d);item=json.loads(d['item'])
    latest={}
    for r in store.rows('SELECT issue,action,item FROM human_decisions WHERE book=? AND created>? ORDER BY created,rowid',(u['book'],d['created'])):latest[r['issue']]=r
    reopened=any(r['action']=='reopen' and json.loads(r['item']).get('unit_id')==u['id'] for r in latest.values())
    if reopened:return {'state':'reopened','decision':d}
    if item.get('_finalization'):
        current=stamp(store,u);old=item['_finalization']['stamp']
        changed=[k for k in current if old.get(k)!=current[k]]
        return {'state':'stale' if changed else 'finalized','changed':changed,'decision':d}
    from human_reuse import matches
    return {'state':'finalized' if matches(store,u,d) else 'stale','changed':['legacy_basis'],'decision':d}

def evidence(store,bid,chapter):
    out={}
    for r in store.rows('SELECT id FROM units WHERE book=? AND chapter=? AND id NOT IN (SELECT member FROM unit_groups)',(bid,chapter)):
        u=store.unit(r['id']);value=status(store,u)
        if value['state']!='finalized' or not u['selected'] or store.db.execute('SELECT 1 FROM workspace_drafts WHERE unit=?',(u['id'],)).fetchone():continue
        d=value['decision'];out[u['id']]={'basis':{k:u[k] for k in ('id','selected','version','source_sha256')},'completion_basis':'human_verified','decision_ids':[d['id']],'decision_refs':{d['issue']:d['id']}}
    return out


def guard_model_edit(store,u):
    """Check both before dispatch and before persisting a delayed response."""
    from store import Conflict
    value=status(store,u)
    if value['state'] in ('finalized','stale'):
        raise Conflict('此段已有人工定案，未呼叫模型或保存改稿；請先明確重新開啟此段的人工審查')
    if store.db.execute('SELECT 1 FROM workspace_drafts WHERE unit=?',(u['id'],)).fetchone():
        raise Conflict('此段有未保存的人工草稿，請先處理')
