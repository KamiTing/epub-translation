"""Immutable render artifacts and delivered evidence, shared by MCP and APIs."""
import json
from review_context import canonical,digest
from review_render import lookup_text

def setup(db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS review_render_artifacts(request TEXT PRIMARY KEY REFERENCES requests,data TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS review_deliveries(request TEXT REFERENCES requests,render_hash TEXT NOT NULL,kind TEXT NOT NULL,key TEXT NOT NULL,data TEXT NOT NULL,PRIMARY KEY(request,render_hash,kind,key));
    ''')

def enabled(snapshot):return snapshot.get('transport_version')=='review_text.1'

def bind(store,rid,snapshot):
    bundle=snapshot['_render']
    old=store.db.execute('SELECT data FROM review_render_artifacts WHERE request=?',(rid,)).fetchone()
    if old and json.loads(old[0])!=bundle:raise ValueError('核對呈現版本已變更')
    store.db.execute('INSERT OR IGNORE INTO review_render_artifacts VALUES(?,?)',(rid,canonical(bundle)))
    return bundle

def delivered(store,rid,snapshot,kind,key,spans):
    store.db.execute('INSERT OR IGNORE INTO review_deliveries VALUES(?,?,?,?,?)',(rid,snapshot['_render']['render_hash'],kind,str(key),canonical(spans)))

def page(store,rid,snapshot,number):
    bundle=bind(store,rid,snapshot)
    if type(number) is not int or not 0<=number<len(bundle['pages']):raise ValueError('核對頁碼無效')
    p=bundle['pages'][number];delivered(store,rid,snapshot,'page',number,p['source_spans'])
    return {'_presentation_kind':'review_text','page':number,'total_pages':len(bundle['pages']),'render_hash':bundle['render_hash'],'content_sha256':p['content_sha256'],'content_type':p['content_type'],'text':p['text']}

def deliver_initial(store,rid,snapshot):
    bundle=bind(store,rid,snapshot)
    for p in bundle['pages']:delivered(store,rid,snapshot,'page',p['page'],p['source_spans'])

def deliver_lookup(store,rid,snapshot,result):
    rows=result.get('hits',result.get('occurrences',[result]));spans=[]
    for row in rows:
        if 'source_text' not in row:continue
        uid=row['unit_id'];text=row['source_text'];offset=row.get('offset',0)
        source=snapshot['_sources'].get(uid)
        if source is None or source['text'][offset:offset+len(text)]!=text:raise ValueError('回查內容與原文位置不符')
        spans.append({'unit_id':uid,'start_cp':offset,'end_cp':offset+len(text),'text':text,'source_sha256':source['source_sha256']})
    delivered(store,rid,snapshot,'lookup',digest(result),spans)

def lookup_response(store,rid,snapshot,result):
    deliver_lookup(store,rid,snapshot,result)
    return {'_presentation_kind':'review_text','render_hash':snapshot['_render']['render_hash'],'text':lookup_text(result,snapshot['input_presentation'])}

def complete(store,rid,snapshot):
    got={r['key'] for r in store.rows("SELECT key FROM review_deliveries WHERE request=? AND render_hash=? AND kind='page'",(rid,snapshot['_render']['render_hash']))}
    return got=={str(p['page']) for p in snapshot['_render']['pages']}

def exposed(store,rid,snapshot):
    groups={}
    for row in store.rows('SELECT data FROM review_deliveries WHERE request=? AND render_hash=?',(rid,snapshot['_render']['render_hash'])):
        for span in json.loads(row['data']):groups.setdefault(span['unit_id'],[]).append(span)
    result={}
    for uid,spans in groups.items():
        merged=[]
        for s in sorted(spans,key=lambda s:(s['start_cp'],s['end_cp'])):
            if merged and s['start_cp']<=merged[-1][1]:merged[-1][1]=max(merged[-1][1],s['end_cp'])
            else:merged.append([s['start_cp'],s['end_cp']])
        result[uid]=[snapshot['_sources'][uid]['text'][a:b] for a,b in merged]
    return result

def messages(snapshot,contract):
    import review_contracts
    bundle=snapshot['_render']
    rules=contract+'\n'+snapshot['context_contract']+'\n資料頁依 path 與範圍排列；讀完所有頁面，跨頁是同一內容的續文。只回傳原指定 JSON，不要回傳 Markdown。'
    rules=review_contracts.contract(snapshot,rules)
    data='\n\n'.join('資料頁 '+str(p['page']+1)+'/'+str(len(bundle['pages']))+'\n'+p['text'] for p in bundle['pages'])
    return [{'role':'system','content':rules},{'role':'user','content':data}]
