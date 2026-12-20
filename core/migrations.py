"""Back up the library before introducing a new set of write guarantees."""
import sqlite3,time
SCHEMA=9

class UnsupportedSchema(ValueError):
    """A newer writer is required. Do not attempt migrations or recovery."""

def prepare(db,root):
    exists=db.execute("SELECT 1 FROM sqlite_master WHERE name='library_migrations'").fetchone()
    current=db.execute('SELECT MAX(version) FROM library_migrations').fetchone()[0] if exists else 0
    if current and current>SCHEMA:raise UnsupportedSchema('書庫由較新版程式建立，請使用新版程式開啟')
    if current==SCHEMA:return None
    backup=None
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='books'").fetchone():
        folder=root/'backups';folder.mkdir(exist_ok=True)
        prefix={0:'before-hierarchy-',1:'before-series-',2:'before-volumes-',3:'before-reliability-',4:'before-model-roles-',5:'before-series-sources-',6:'before-parallel-knowledge-',7:'before-scene-context-',8:'before-volume-edit-'}.get(current,'before-update-')
        backup=folder/(prefix+str(time.time_ns())+'.sqlite')
        dest=sqlite3.connect(backup)
        try:db.backup(dest)
        finally:dest.close()
    return str(backup) if backup else ''

def complete(db,backup):
    if backup is None:return
    db.execute('CREATE TABLE IF NOT EXISTS library_migrations(version INTEGER PRIMARY KEY,applied REAL NOT NULL,backup TEXT)')
    db.execute('INSERT INTO library_migrations VALUES(?,?,?)',(SCHEMA,time.time(),backup or None));db.commit()
