"""Versioned navigation and setup drafts, separate from translation revisions."""
import json,time
from store import Conflict,dumps

KINDS={'workspace','setup','reader'}

def setup(db):
    db.execute('''CREATE TABLE IF NOT EXISTS local_chapter_routes(
        book TEXT REFERENCES books(id) ON DELETE CASCADE, chapter INTEGER,
        PRIMARY KEY(book,chapter))''')
    db.execute('CREATE TABLE IF NOT EXISTS project_sessions(book TEXT REFERENCES books(id),kind TEXT,data TEXT NOT NULL,version INTEGER NOT NULL,updated REAL NOT NULL,PRIMARY KEY(book,kind))')

def validate(value,kind=None):
    if not isinstance(value,dict):raise ValueError('狀態必須是物件')
    def visit(node,depth=0):
        if depth>24:raise ValueError('工作狀態巢狀過深')
        if isinstance(node,dict):
            for k,v in node.items():
                if any(s in k.lower() for s in ('api_key','apikey','authorization','password','secret','access_token','refresh_token')):raise ValueError('不可保存連線憑證')
                visit(v,depth+1)
        elif isinstance(node,list):
            for item in node:visit(item,depth+1)
    visit(value)
    if kind:
        import session_schema
        session_schema.validate(kind,value)
    text=dumps(value)
    if len(text.encode('utf8'))>262144:raise ValueError('工作狀態過大')
    return text

def get(store,bid,kind):
    if kind not in KINDS:raise ValueError('不支援的工作狀態')
    with store.lock:
        if not store.db.execute('SELECT 1 FROM books WHERE id=?',(bid,)).fetchone():raise ValueError('工作專案不存在')
        row=store.db.execute('SELECT data,version,updated FROM project_sessions WHERE book=? AND kind=?',(bid,kind)).fetchone()
        return {'data':json.loads(row['data']),'version':row['version'],'updated':row['updated']} if row else {'data':{},'version':0,'updated':None}

def save(store,bid,kind,body):
    if kind not in KINDS:raise ValueError('不支援的工作狀態')
    text=validate(body.get('data'),kind);version=body.get('version')
    if type(version) is not int or version<0:raise ValueError('工作狀態版本無效')
    with store.lock,store.db:
        old=get(store,bid,kind)
        if old['version']!=version:raise Conflict('工作狀態已變更，請重新載入')
        store.db.execute('INSERT INTO project_sessions VALUES(?,?,?,?,?) ON CONFLICT(book,kind) DO UPDATE SET data=excluded.data,version=excluded.version,updated=excluded.updated',(bid,kind,text,version+1,time.time()))
        return get(store,bid,kind)
