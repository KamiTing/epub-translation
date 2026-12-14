"""Explicit whole-draft approval, independent of provider and workflow settings."""
import json
from reuse_evidence import fingerprint
from term_forms import mappings,sources

def stamp(store,u,*,inputs=None):
    if inputs is None:
        from person_search import current_choices
        revision=store.db.execute('SELECT text FROM revisions WHERE id=?',(u['selected'],)).fetchone()
        inputs=(store.terms(u['book']),current_choices(store,u),revision['text'] if revision else None)
    terms,local_choices,selected_text=inputs
    dependencies=[]
    if local_choices:dependencies.append({'occurrence_choices':local_choices})
    for term in terms:
        if term['kind']=='記憶':
            dependencies.append({'guidance':term['target'],'note':term.get('note','')})
        elif any(s and s in u['source_text'] for s in sources(term)):
            dependencies.append({'kind':term['kind'],'forms':sorted(mappings(term)),
                                 'aliases':sorted(term.get('aliases',[]))})
    return {'source':fingerprint(u['source_text']),
            'text':fingerprint(selected_text),
            'format':fingerprint([u.get('mapping'),u.get('parts'),u.get('boundaries')]),
            'dependencies':fingerprint(sorted(dependencies,key=lambda x:json.dumps(x,sort_keys=True)))}

def decision_order(row):
    # The ordinal only breaks ties within human_decisions. It never leaves the
    # read snapshot as a revision ID or a receipt.
    return row['created'],row.get('_decision_seq',0)

def ordered_decisions(store,bid):
    return store.rows('SELECT *,rowid AS _decision_seq FROM human_decisions WHERE book=? ORDER BY created,rowid',(bid,))

class DecisionIndex:
    """Latest action per issue, restricted to one book and one snapshot."""
    def __init__(self,decisions):
        self.latest=decisions
        self.reopened={}
        for r in decisions.values():
            if r['action']=='reopen':
                unit=json.loads(r['item']).get('unit_id')
                key=decision_order(r)
                self.reopened[unit]=max(key,self.reopened.get(unit,key))

def status(store,u,*,decisions=None,inputs=None):
    issue='unit:'+u['id']
    d=decisions.latest.get(issue) if decisions else store.db.execute(
        "SELECT *,rowid AS _decision_seq FROM human_decisions WHERE book=? AND issue=? ORDER BY created DESC,rowid DESC LIMIT 1",
        (u['book'],issue)).fetchone()
    if not d or d['action']!='confirm':return {'state':'none'}
    d=dict(d);item=json.loads(d['item'])
    key=decision_order(d)
    d.pop('_decision_seq',None)
    if decisions is None:
        latest={}
        for r in store.rows('''SELECT issue,action,item,created,rowid AS _decision_seq FROM human_decisions
                WHERE book=? AND (created,rowid)>(?,?) ORDER BY created,rowid''',(u['book'],*key)):
            latest[r['issue']]=r
        decisions=DecisionIndex(latest)
    reopened=decisions.reopened.get(u['id'],key)>key
    if reopened:return {'state':'reopened','decision':d}
    if item.get('_finalization'):
        current=stamp(store,u,inputs=inputs);old=item['_finalization']['stamp']
        changed=[k for k in current if old.get(k)!=current[k]]
        return {'state':'stale' if changed else 'finalized','changed':changed,'decision':d}
    from human_reuse import matches
    return {'state':'finalized' if matches(store,u,d) else 'stale','changed':['legacy_basis'],'decision':d}

def verified_basis(u,d):
    return {'basis':{k:u[k] for k in ('id','selected','version','source_sha256')},'completion_basis':'human_verified','decision_ids':[d['id']],'decision_refs':{d['issue']:d['id']}}

def evidence(store,bid,chapter):
    out={}
    for r in store.rows('SELECT id FROM units WHERE book=? AND chapter=? AND id NOT IN (SELECT member FROM unit_groups)',(bid,chapter)):
        u=store.unit(r['id']);value=status(store,u)
        if value['state']!='finalized' or not u['selected'] or store.db.execute('SELECT 1 FROM workspace_drafts WHERE unit=?',(u['id'],)).fetchone():continue
        out[u['id']]=verified_basis(u,value['decision'])
    return out


def guard_model_edit(store,u):
    """Check both before dispatch and before persisting a delayed response."""
    from store import Conflict
    import manual_review
    if manual_review.decision(store,u):raise Conflict('此段已由人工保留，請先解除保留再交由模型處理')
    value=status(store,u)
    if value['state'] in ('finalized','stale'):
        raise Conflict('此段已有人工定案，未呼叫模型或保存改稿；請先明確重新開啟此段的人工審查')
    if store.db.execute('SELECT 1 FROM workspace_drafts WHERE unit=?',(u['id'],)).fetchone():
        raise Conflict('此段有未保存的人工草稿，請先處理')
