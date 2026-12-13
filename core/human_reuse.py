"""Read-only adapter for legacy human evidence; exact basis required."""
import json
import review_state,chapter_review
from reuse_evidence import content_basis,unit_plan

def legacy_basis(store,u):
    row={k:u[k] for k in ('id','chapter','selected','version','locked','source_sha256')}
    return review_state.digest([row,[(t['id'],t['version']) for t in store.terms(u['book'])]])

def content_stamp(store,u):
    import term_forms
    from reuse_evidence import fingerprint
    revision=store.db.execute('SELECT text FROM revisions WHERE id=?',(u['selected'],)).fetchone()
    text=revision['text'] if revision else None
    terms=[t for t in store.terms(u['book']) if t.get('kind')=='記憶' or any(form and form in u['source_text'] for form in term_forms.sources(t))]
    return fingerprint({'source':u['source_text'],'text':text,'terms':terms,'parts':u.get('parts'),'boundaries':u.get('boundaries')})

def matches(store,u,decision,stamp=None):
    item=json.loads(decision['item'])
    if item.get('_finalization'):
        from finalization import stamp
        return item['_finalization']['stamp']==stamp(store,u)
    if item.get('_content_stamp'):return item['_content_stamp']==content_stamp(store,u)
    return decision['basis']==(stamp or legacy_basis(store,u))

def human_evidence(store,bid,chapter,policy=None):
    import workflow_policy
    required=set(workflow_policy.requirements(policy))
    import receipt_scope
    grants={}
    import finalization
    result=finalization.evidence(store,bid,chapter);latest={}
    for row in store.rows('SELECT * FROM human_decisions WHERE book=? ORDER BY created,rowid',(bid,)):
        latest[row['issue']]=row
    if not latest:return result
    projected=review_state.projection(store,bid)['issues']
    for row in store.rows('SELECT id FROM units WHERE book=? AND chapter=? AND id NOT IN (SELECT member FROM unit_groups)',(bid,chapter)):
        u=store.unit(row['id'])
        if u['id'] in result:continue
        if finalization.status(store,u)['state'] in ('stale','reopened'):continue
        if not u['selected'] or store.db.execute('SELECT 1 FROM workspace_drafts WHERE unit=?',(u['id'],)).fetchone():continue
        stamp=legacy_basis(store,u)
        text=store.db.execute('SELECT text FROM revisions WHERE id=?',(u['selected'],)).fetchone()['text']
        current=content_basis(u['source_text'],text)
        approved=latest.get('unit:'+u['id'])
        reopened=any(d['action']=='reopen' and json.loads(d['item']).get('unit_id')==u['id'] and matches(store,u,d,stamp) and (not approved or d['created']>approved['created']) for d in latest.values())
        if approved and not reopened and not json.loads(approved['item']).get('_finalization') and matches(store,u,approved,stamp) and approved['action']=='confirm':
            result[u['id']]={'basis':{k:u[k] for k in ('id','selected','version','source_sha256')},'completion_basis':'human_verified','decision_ids':[approved['id']],'decision_refs':{approved['issue']:approved['id']}}
            continue
        groups=[]
        for decision in latest.values():
            item=json.loads(decision['item']);origin=item.get('origin',[])
            if item.get('unit_id')!=u['id'] or item.get('kind')!='translation' or not matches(store,u,decision,stamp):continue
            if len(origin)!=5 or origin[0]!='pipeline' or origin[3]!='unit':continue
            invalid=receipt_scope.entry_current(store,bid,chapter,origin[1],grants)
            if invalid is None or u['id'] in invalid:continue
            prior=store.db.execute('SELECT config FROM book_pipelines WHERE id=?',(origin[1],)).fetchone()
            prior_policy=workflow_policy.normalize(json.loads(prior['config']).get('workflow')) if prior else workflow_policy.normalize()
            if not required<=set(workflow_policy.requirements(prior_policy)):continue
            if 'recheck' in required and prior_policy.get('sampling'):
                proof=store.db.execute('SELECT recheck FROM pipeline_chapters WHERE run=? AND chapter=?',
                                       (origin[1],chapter)).fetchone()
                if not proof or not any(d['id']=='unit:'+u['id'] for d in
                                        json.loads(proof[0] or '{}').get('decisions',[])):continue
            checks=store.rows('''SELECT r.snapshot FROM pipeline_checks c JOIN requests r ON r.id=c.request
                WHERE c.run=? AND c.chapter=? AND c.stage IN ('audit','recheck') ''',(origin[1],chapter))
            covered=False
            for check in checks:
                snap=json.loads(check['snapshot']);draft=chapter_review.units(snap).get(u['id'])
                if draft and draft.get('proposed_translation')==text and snap['_sources'][u['id']]['source_sha256']==u['source_sha256']:covered=True
            if not covered:
                import stage_windows
                combined=store.db.execute('SELECT audit,recheck FROM pipeline_chapters WHERE run=? AND chapter=?',(origin[1],chapter)).fetchone()
                for stage in ('audit','recheck'):
                    if not combined or not combined[stage]:continue
                    snap=stage_windows.completed_input(store,origin[1],chapter,stage,json.loads(combined[stage]))
                    draft=chapter_review.units(snap).get(u['id']) if snap else None
                    if draft and draft.get('proposed_translation')==text and snap['_sources'][u['id']]['source_sha256']==u['source_sha256']:
                        covered=True;break
            if not workflow_policy.requirements(prior_policy):
                analysis=store.db.execute('SELECT r.snapshot,r.data FROM pipeline_chapters p JOIN chapter_reviews r ON r.id=p.review WHERE p.run=? AND p.chapter=?',(origin[1],chapter)).fetchone()
                if analysis:
                    snap=json.loads(analysis['snapshot']);draft=chapter_review.units(snap).get(u['id'])
                    candidates={c['unit_id']:c['text'] for c in json.loads(analysis['data'])['candidates']}
                    if draft and text in (draft['editable_translation'],candidates.get(u['id'])) and snap['_sources'][u['id']]['source_sha256']==u['source_sha256']:covered=True
            groups.append({'id':decision['id'],'run':origin[1],'resolution':{'resolve':'resolved','dismiss':'dismissed','adopt':'resolved'}.get(decision['action'],'open'),'covered':covered})
        if not groups:continue
        decided_items=[json.loads(d['item']) for d in latest.values() if d['id'] in {g['id'] for g in groups} and d['action'] in ('resolve','dismiss','adopt')]
        unhandled=[i for i in projected if i['kind']=='translation' and i.get('unit_id')==u['id'] and i['state'] in ('open','stale') and not any(i.get('reason')==d.get('reason') and i.get('evidence')==d.get('evidence') for d in decided_items)]
        if unhandled:continue
        evidence={'basis':current,'dependencies':[],'target_covered':all(g['covered'] for g in groups),'findings':groups}
        planned=unit_plan(current,evidence,[])
        if planned['next_action']=='none':result[u['id']]={'basis':{k:u[k] for k in ('id','selected','version','source_sha256')},'completion_basis':planned['completion_basis'],'review_runs':sorted({g['run'] for g in groups}),'decision_ids':[g['id'] for g in groups],'decision_refs':{d['issue']:d['id'] for d in latest.values() if d['id'] in {g['id'] for g in groups}}}
    return result
