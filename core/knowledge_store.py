"""Immutable, book-scoped versions of the four person-context layers.

Manifests pin the exact version used by a request. Storage is not approval:
candidate observations remain candidates, and editorial evidence stays distinct
from source evidence. Existing term/fact decision stores remain authoritative.
"""
import json
from review_context import digest
from store import dumps
from input_integrity import InputBlocked

LAYERS=('entities','name_forms','mentions','evidence')

def setup(store):
    store.db.execute('CREATE TABLE IF NOT EXISTS knowledge_items(book TEXT,id TEXT,version INTEGER,kind TEXT,content_hash TEXT,data TEXT,PRIMARY KEY(book,id,version),UNIQUE(book,id,content_hash))')
    store.db.execute('CREATE TABLE IF NOT EXISTS knowledge_dependencies(book TEXT,owner_id TEXT,owner_version INTEGER,dependency_id TEXT,dependency_version INTEGER,kind TEXT,PRIMARY KEY(book,owner_id,owner_version,dependency_id,dependency_version,kind))')
    store.db.execute("CREATE TRIGGER IF NOT EXISTS immutable_knowledge_item BEFORE UPDATE ON knowledge_items BEGIN SELECT RAISE(ABORT,'immutable knowledge version');END")

def source_scope(units):
    return [{'unit_id':u['unit_id'],'chapter':u.get('chapter'),'source_sha256':u.get('source_sha256'),
             'view_sha256':digest(u['source_text'])} for u in units]

def validate_projection(projection,units):
    sources={u['unit_id']:u for u in units};seen={}
    for kind in LAYERS:
        for row in projection[kind]:
            if row['id'] in seen:raise InputBlocked('人物資料識別重複')
            seen[row['id']]=kind
    for mention in projection['mentions']:
        unit=sources.get(mention['unit_id']);a,b=mention['start_cp'],mention['end_cp']
        if not unit or type(a) is not int or type(b) is not int or not 0<=a<b<=len(unit['source_text']):raise InputBlocked('人物出現位置超出目前原文')
        if unit['source_text'][a:b]!=mention['source'] or mention['view_sha256']!=digest(unit['source_text']) or mention['source_sha256']!=unit.get('source_sha256'):raise InputBlocked('人物出現位置的原文版本已變更')
    for evidence in projection['evidence']:
        if evidence['kind']!='source_occurrence':continue
        unit=sources.get(evidence['unit_id']);a,b=evidence['start_cp'],evidence['end_cp']
        if not unit or type(a) is not int or type(b) is not int or not 0<=a<b<=len(unit['source_text']) or unit['source_text'][a:b]!=evidence['quote']:raise InputBlocked('人物證據引句與原文位置不符')
    for kind in LAYERS:
        for row in projection[kind]:
            for ref,expected in references(row):
                if seen.get(ref)!=expected:raise InputBlocked('人物資料依賴缺漏或類型錯誤')

def references(row):
    return ([(ref,'evidence') for ref in row.get('evidence_refs',[])]+
            [(ref,'name_forms') for ref in row.get('form_refs',[])]+
            ([(row['entity_ref'],'entities')] if row.get('entity_ref') else []))

def record_projection(store,book,projection,units):
    validate_projection(projection,units);setup(store)
    store.db.execute('SAVEPOINT record_person_projection')
    try:
        refs={};layers={kind:[] for kind in LAYERS}
        for kind in ('evidence','entities','name_forms','mentions'):
            for row in projection[kind]:
                dependencies=sorted({(ref,refs[ref]['version'],expected) for ref,expected in references(row)})
                content_hash=digest([kind,row,dependencies])
                existing=store.db.execute('SELECT version FROM knowledge_items WHERE book=? AND id=? AND content_hash=?',(book,row['id'],content_hash)).fetchone()
                if existing:version=existing[0]
                else:
                    version=store.db.execute('SELECT COALESCE(MAX(version),0)+1 FROM knowledge_items WHERE book=? AND id=?',(book,row['id'])).fetchone()[0]
                    store.db.execute('INSERT INTO knowledge_items VALUES(?,?,?,?,?,?)',(book,row['id'],version,kind,content_hash,dumps(row)))
                ref={'id':row['id'],'version':version,'content_hash':content_hash};refs[row['id']]=ref;layers[kind].append(ref)
        for kind in LAYERS:
            for row in projection[kind]:
                for dependency,dependency_kind in references(row):
                    store.db.execute('INSERT OR IGNORE INTO knowledge_dependencies VALUES(?,?,?,?,?,?)',(book,row['id'],refs[row['id']]['version'],dependency,refs[dependency]['version'],dependency_kind))
        manifest={'version':'person_manifest.v1','book':book,'scope':source_scope(units),'layers':layers,
                  'metadata':{k:v for k,v in projection.items() if k not in LAYERS}}
        manifest['manifest_hash']=digest(manifest)
        store.db.execute('RELEASE record_person_projection');return manifest
    except Exception:
        store.db.execute('ROLLBACK TO record_person_projection');store.db.execute('RELEASE record_person_projection');raise

def read_projection(store,book,manifest,units):
    if manifest.get('version')!='person_manifest.v1' or manifest.get('book')!=book:raise InputBlocked('人物資料不屬於此書')
    if manifest.get('manifest_hash')!=digest({k:v for k,v in manifest.items() if k!='manifest_hash'}):raise InputBlocked('人物資料版本清單已變更')
    if manifest['scope']!=source_scope(units):raise InputBlocked('人物資料與本次原文範圍不符')
    result=dict(manifest['metadata'])
    for kind in LAYERS:
        result[kind]=[]
        for ref in manifest['layers'][kind]:
            row=store.db.execute('SELECT kind,content_hash,data FROM knowledge_items WHERE book=? AND id=? AND version=?',(book,ref['id'],ref['version'])).fetchone()
            if not row or row[0]!=kind or row[1]!=ref['content_hash']:raise InputBlocked('人物資料版本遺失或不符')
            value=json.loads(row[2])
            dependencies=sorted(tuple(r) for r in store.db.execute('SELECT dependency_id,dependency_version,kind FROM knowledge_dependencies WHERE book=? AND owner_id=? AND owner_version=?',(book,ref['id'],ref['version'])).fetchall())
            if digest([kind,value,dependencies])!=row[1]:raise InputBlocked('人物資料內容驗證失敗')
            result[kind].append(value)
    validate_projection(result,units)
    if result['semantic_hash']!=digest({k:v for k,v in result.items() if k!='semantic_hash'}):raise InputBlocked('人物階段投影內容不符')
    return result
