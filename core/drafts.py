"""An editable draft is not a selected revision. Its generation survives deletion."""
import json
import time
from store import dumps, Conflict, uid


def setup(db):
    db.execute('CREATE TABLE IF NOT EXISTS workspace_drafts(unit TEXT PRIMARY KEY REFERENCES units(id),data TEXT NOT NULL,version INTEGER NOT NULL,updated REAL NOT NULL)')
    # A watermark is not an active draft and must not block reuse or finalization.
    db.execute('CREATE TABLE IF NOT EXISTS draft_watermarks(unit TEXT PRIMARY KEY,version INTEGER NOT NULL)')
    db.execute('''CREATE TABLE IF NOT EXISTS draft_copies(
        id TEXT PRIMARY KEY,unit TEXT NOT NULL REFERENCES units(id),version INTEGER NOT NULL,
        data TEXT NOT NULL,updated REAL NOT NULL)''')
    db.execute('CREATE INDEX IF NOT EXISTS draft_copies_unit ON draft_copies(unit)')


def get(store,id):
    with store.lock:
        u=store.unit(id)
        row=store.db.execute('SELECT * FROM workspace_drafts WHERE unit=?',(id,)).fetchone()
        if row:
            return dict(data=json.loads(row['data']),version=row['version'],updated=row['updated'],base=u['version'])
        mark=store.db.execute('SELECT version FROM draft_watermarks WHERE unit=?',(id,)).fetchone()
        return dict(data=None,version=mark[0] if mark else 0,updated=None,base=u['version'])


def _step(store,id,version):
    store.db.execute('''INSERT INTO draft_watermarks VALUES(?,?) ON CONFLICT(unit)
                      DO UPDATE SET version=excluded.version''',(id,version+1))
    return version+1


def _put_copy(store,id,data,prior):
    """Keep a late, different edit out of selection, model inputs and active drafts."""
    if prior and isinstance(prior,dict):
        row=store.db.execute('SELECT version FROM draft_copies WHERE unit=? AND id=?',
                             (id,prior.get('id'))).fetchone()
        if row and row[0]==prior.get('version'):
            store.db.execute('UPDATE draft_copies SET data=?,version=version+1,updated=? WHERE id=?',
                             (dumps(data),time.time(),prior['id']))
            return dict(id=prior['id'],version=row[0]+1)
    row=store.db.execute("""SELECT id,version FROM draft_copies WHERE unit=?
                     AND json_extract(data,'$.text')=? AND json_extract(data,'$.version')=?""",
                     (id,data['text'],data['version'])).fetchone()
    if row:
        return dict(row)
    key=uid()
    store.db.execute('INSERT INTO draft_copies VALUES(?,?,?,?,?)',(key,id,1,dumps(data),time.time()))
    store.event('draft.copy_saved',{'unit':id,'copy':key,'base':data['version']})
    return dict(id=key,version=1)


def save(store,id,body):
    data=body.get('data')
    if not isinstance(data,dict) or set(data)-{'text','version','grouped','bookId','unitId','sourceHash','updatedAt'}:
        raise ValueError('草稿欄位無效')
    if (not isinstance(data.get('text'),str) or len(data['text'].encode())>1500000
            or type(data.get('version')) is not int or type(body.get('version')) is not int):
        raise ValueError('草稿內容或版本無效')
    with store.atomic_write():
        u=store.unit(id)
        if data.get('bookId',u['book'])!=u['book'] or data.get('unitId',id)!=id:
            raise ValueError('草稿不屬於此區塊')
        if data.get('sourceHash',u['source_sha256'])!=u['source_sha256']:
            raise Conflict('草稿來源版本不同，請保留副本後重新確認')
        old=get(store,id)
        if not 0<=body['version']<=old['version'] or not 0<=data['version']<=u['version']:
            raise Conflict('草稿版本無效，請重新比較')
        stale=(old['version']!=body['version'] or data['version']!=u['version'])
        prior=body.get('recovery')
        if stale or prior:
            selected=store.db.execute('SELECT text FROM revisions WHERE id=? AND unit=?',(u['selected'],id)).fetchone()
            if selected and selected[0]==data['text']:
                return dict(old,already_saved=True)
            if old['data'] and old['data']['text']==data['text']:
                raise Conflict('草稿已更新，未覆蓋新內容')
            return dict(old,recovery=_put_copy(store,id,data,prior))
        # An existing draft from an older selection stays recoverable even
        # when the new editor has already read the correct watermark.
        archived=None
        if old['data'] and old['data']['version']!=data['version'] and old['data']['text']!=data['text']:
            archived=_put_copy(store,id,old['data'],None)
        version=_step(store,id,old['version'])
        store.db.execute('''INSERT INTO workspace_drafts VALUES(?,?,?,?) ON CONFLICT(unit)
            DO UPDATE SET data=excluded.data,version=excluded.version,updated=excluded.updated''',
            (id,dumps(data),version,time.time()))
        result=get(store,id)
        if archived:
            result['archived_copy']=archived
        return result


def resolve_copy(store,id,recovery,text=None):
    if not isinstance(recovery,dict) or type(recovery.get('version')) is not int:
        raise Conflict('請先重新讀取副本')
    row=store.db.execute('SELECT data FROM draft_copies WHERE unit=? AND id=? AND version=?',
                         (id,recovery.get('id'),recovery['version'])).fetchone()
    if not row or (text is not None and json.loads(row[0])['text']!=text):
        raise Conflict('副本已變更，請重新比較')
    store.db.execute('DELETE FROM draft_copies WHERE id=?',(recovery['id'],))
    store.event('draft.copy_resolved',dict(unit=id,copy=recovery['id'],decision='save' if text is not None else 'discard'))


def discard(store,id,body):
    with store.atomic_write():
        if body.get('recovery'):
            resolve_copy(store,id,body['recovery'])
            return {'saved':True}
        old=get(store,id)
        if type(body.get('version')) is not int or body['version']!=old['version']:
            raise Conflict('草稿已更新，未移除新內容')
        store.db.execute('DELETE FROM workspace_drafts WHERE unit=?',(id,))
        return dict(saved=True,version=_step(store,id,old['version']))


def clear_saved(store,id,text,*,preserve=False):
    """Called only inside the revision/selection transaction. Never commit here."""
    old=get(store,id)
    version=_step(store,id,old['version'])
    if old['data']:
        if not preserve and old['data']['text']==text:
            store.db.execute('DELETE FROM workspace_drafts WHERE unit=?',(id,))
        else:
            store.db.execute('UPDATE workspace_drafts SET version=? WHERE unit=?',(version,id))


def list_book(store,bid):
    with store.lock:
        return [dict(id=r['unit'],chapter=r['chapter'],ordinal=r['ordinal'],version=r['version'],
                     data=json.loads(r['data']),matches=bool(r['matches']),stale=bool(r['stale']))
                for r in store.rows("""SELECT d.*,u.chapter,u.ordinal,
                    json_extract(d.data,'$.text')=r.text AS matches,
                    json_extract(d.data,'$.version')!=u.version AS stale
                    FROM workspace_drafts d JOIN units u ON u.id=d.unit LEFT JOIN revisions r ON r.id=u.selected
                    WHERE u.book=? ORDER BY u.ordinal""",(bid,))]


def copies(store,bid):
    with store.lock:
        return store.rows('''SELECT c.id,c.unit,c.version,c.updated,u.chapter,u.ordinal
             FROM draft_copies c JOIN units u ON u.id=c.unit WHERE u.book=?
             UNION ALL SELECT 'active',d.unit,d.version,d.updated,u.chapter,u.ordinal
             FROM workspace_drafts d JOIN units u ON u.id=d.unit LEFT JOIN revisions r ON r.id=u.selected
             WHERE u.book=? AND (json_extract(d.data,'$.version')!=u.version OR json_extract(d.data,'$.text')=r.text)
             ORDER BY updated DESC''',(bid,bid))


def chapter_items(store, bid, chapter):
    """Every recoverable item, including fresh active drafts. Never expose text here."""
    items = {}
    for row in store.db.execute("""SELECT d.unit,'active' AS id,d.version,d.updated,0 AS kind
            FROM workspace_drafts d JOIN units u ON d.unit=u.id WHERE u.book=? AND u.chapter=?
        UNION ALL SELECT c.unit,c.id,c.version,c.updated,1
            FROM draft_copies c JOIN units u ON c.unit=u.id WHERE u.book=? AND u.chapter=?
        ORDER BY kind,updated DESC,id""", (bid,chapter,bid,chapter)):
        items.setdefault(row['unit'],[]).append(dict(id=row['id'],version=row['version'],updated=row['updated']))
    return items


def comparison(store,id,key):
    with store.lock:
        current=get(store,id)
        if key=='active':
            if not current['data']:
                raise Conflict('暫存草稿已處理，請重新整理')
            return dict(current,recovery=None)
        row=store.db.execute('SELECT data,version FROM draft_copies WHERE id=? AND unit=?',(key,id)).fetchone()
        if not row:
            raise Conflict('副本已處理，請重新整理')
        return dict(current,copy=json.loads(row[0]),recovery=dict(id=key,version=row[1]))
