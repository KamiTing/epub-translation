"""User-reviewed term impact plans; repairs create candidates, never replace text."""
import json,time
import understanding
import term_forms
from store import uid,dumps,Conflict

def setup(db):
    db.execute('CREATE TABLE IF NOT EXISTS term_impact_plans(id TEXT PRIMARY KEY,book TEXT REFERENCES books,data TEXT NOT NULL,job TEXT REFERENCES jobs,created REAL)')

def term(store,bid,tid):
    found=next((t for t in store.terms(bid) if t['id']==tid),None)
    if found is None or found['kind']=='記憶':raise ValueError('請選擇本書的人物或術語')
    return found

def preview(store,bid,tid,version,chapter=None):
    with store.lock,store.db:
        t=term(store,bid,tid)
        if type(version) is not int or t['version']!=version:raise Conflict('詞條已更新，請重新載入')
        rows=store.rows('SELECT id FROM units WHERE book=? AND selected IS NOT NULL AND id NOT IN (SELECT member FROM unit_groups) ORDER BY ordinal',(bid,));items=[]
        for row in rows:
            u=store.unit(row['id'])
            if chapter is not None and u['chapter']!=chapter:continue
            source=understanding.plain(u)
            import name_consistency,finalization
            present=name_consistency.matched_sources(source,{s for s,_ in term_forms.mappings(t)})
            matched=[{'source':s,'target':target} for s,target in term_forms.mappings(t) if s in present]
            protected=finalization.status(store,u)['state'] in ('finalized','stale')
            if not matched:continue
            current=store.db.execute('SELECT text FROM revisions WHERE id=?',(u['selected'],)).fetchone()[0]
            translated=understanding.plain(dict(u,source_text=current))
            found=max(matched,key=lambda m:len(m['source']));i=source.index(found['source']);evidence=source[max(0,i-80):i+len(found['source'])+80]
            items.append({'unit_id':u['id'],'chapter':u['chapter'],'revision':u['selected'],'version':u['version'],'source_sha256':u['source_sha256'],'locked':bool(u['locked']),'finalized_protected':protected,'source_text':source,'translation':translated,'target_present':all(m['target'] in translated for m in matched),'matched_forms':matched,'evidence':evidence})
            if len(items)>500:raise ValueError('影響超過 500 區塊，請先縮小章節範圍')
        pid=uid();plan={'id':pid,'term':t,'items':items,'selected_ids':[]}
        store.db.execute('INSERT INTO term_impact_plans VALUES(?,?,?,NULL,?)',(pid,bid,dumps(plan),time.time()))
        return plan

def get(store,bid,pid):
    r=store.db.execute('SELECT * FROM term_impact_plans WHERE id=? AND book=?',(pid,bid)).fetchone()
    if not r:raise ValueError('修正計畫不屬於這本書')
    plan=json.loads(r['data']);plan['job']=r['job'];plan['candidates']=[]
    if r['job']:
        plan['job_state']=store.db.execute('SELECT state FROM jobs WHERE id=?',(r['job'],)).fetchone()[0]
        for c in store.rows('SELECT v.id,v.unit,v.text FROM revisions v JOIN requests r ON r.id=v.request WHERE r.job=?',(r['job'],)):
            u=store.unit(c['unit']);base=next(x for x in plan['items'] if x['unit_id']==c['unit'])
            c['selected']=u['selected']==c['id'];c['stale']=not c['selected'] and (u['selected']!=base['revision'] or u['version']!=base['version'] or u['source_sha256']!=base['source_sha256']);plan['candidates'].append(c)
    return plan

def verify_item(store,bid,plan,item):
    if term(store,bid,plan['term']['id'])!=plan['term']:raise Conflict('核准詞條已變更，請重新建立預覽')
    u=store.unit(item['unit_id'])
    import finalization
    finalization.guard_model_edit(store,u)
    if u['book']!=bid or u['selected']!=item['revision'] or u['version']!=item['version'] or u['source_sha256']!=item['source_sha256']:raise Conflict('待修正選稿已變更，請重新預覽')

def specs(store,bid,pid,ids):
    if not isinstance(ids,list) or not 1<=len(ids)<=100 or any(not isinstance(i,str) for i in ids) or len(ids)!=len(set(ids)):raise ValueError('請選擇 1～100 個區塊')
    plan=get(store,bid,pid);items={r['unit_id']:r for r in plan['items']}
    if any(i not in items for i in ids):raise ValueError('所選區塊不屬於這份預覽')
    if plan['job']:
        if plan['selected_ids']!=ids:raise Conflict('這份預覽已用於不同選取範圍')
        return plan,{}
    result={}
    for id in ids:
        item=items[id];verify_item(store,bid,plan,item)
        result[id]={'revision':item['revision'],'version':item['version'],'source_sha256':item['source_sha256'],'term':plan['term'],'plan_id':pid,'matched_forms':item['matched_forms'],'instruction':'只核對 matched_forms 的逐項稱呼對應，不把簡稱、小名、稱號擴寫成全名；保留原文敬稱與親疏語氣。只修相關譯名及必要文法，不增刪情節；若是不同實體，不強制取代。'}
    return plan,result
