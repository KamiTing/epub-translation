"""Unsaved drafts are persistent, distinct from selected revisions."""
import json,time
from store import dumps,Conflict

def setup(db):
    db.execute('CREATE TABLE IF NOT EXISTS workspace_drafts(unit TEXT PRIMARY KEY REFERENCES units(id),data TEXT NOT NULL,version INTEGER NOT NULL,updated REAL NOT NULL)')

def get(store,id):
    with store.lock:
        store.unit(id);r=store.db.execute('SELECT * FROM workspace_drafts WHERE unit=?',(id,)).fetchone()
        return {'data':json.loads(r['data']),'version':r['version'],'updated':r['updated']} if r else {'data':None,'version':0,'updated':None}

def save(store,id,body):
    data=body.get('data')
    if not isinstance(data,dict) or set(data)-{'text','version','grouped','bookId','unitId','sourceHash','updatedAt'}:raise ValueError('草稿欄位無效')
    if not isinstance(data.get('text'),str) or len(data['text'].encode())>1500000 or type(data.get('version')) is not int:raise ValueError('草稿內容或版本無效')
    with store.lock,store.db:
        u=store.unit(id)
        if data.get('bookId',u['book'])!=u['book'] or data.get('unitId',id)!=id:raise ValueError('草稿不屬於此區塊')
        if data.get('sourceHash',u['source_sha256'])!=u['source_sha256']:raise Conflict('草稿來源版本不同，請保留副本後重新確認')
        old=get(store,id)
        if type(body.get('version')) is not int or body['version']!=old['version']:raise Conflict('草稿已更新，未覆蓋新內容')
        store.db.execute('INSERT INTO workspace_drafts VALUES(?,?,?,?) ON CONFLICT(unit) DO UPDATE SET data=excluded.data,version=excluded.version,updated=excluded.updated',(id,dumps(data),old['version']+1,time.time()))
        return get(store,id)

def discard(store,id,body):
    with store.lock,store.db:
        old=get(store,id)
        if body.get('version')!=old['version']:raise Conflict('草稿已更新，未移除新內容')
        store.db.execute('DELETE FROM workspace_drafts WHERE unit=?',(id,))
        return {'saved':True}

def clear_saved(store,id,text):
    old=get(store,id)
    if old['data'] and old['data'].get('text')==text:store.db.execute('DELETE FROM workspace_drafts WHERE unit=?',(id,))

def list_book(store,bid):
    with store.lock:return [{'id':r['unit'],'chapter':r['chapter'],'ordinal':r['ordinal'],'version':r['version'],'data':json.loads(r['data'])} for r in store.rows('SELECT d.*,u.chapter,u.ordinal FROM workspace_drafts d JOIN units u ON u.id=d.unit WHERE u.book=?',(bid,))]
