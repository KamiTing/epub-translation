"""Back up an existing library before additive hierarchy schema migration."""
import sqlite3,time
SCHEMA=3

def prepare(db,root):
    exists=db.execute("SELECT 1 FROM sqlite_master WHERE name='library_migrations'").fetchone()
    current=db.execute('SELECT MAX(version) FROM library_migrations').fetchone()[0] if exists else 0
    if current and current>SCHEMA:raise ValueError('書庫由較新版程式建立，請使用新版程式開啟')
    if current==SCHEMA:return None
    backup=None
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='books'").fetchone():
        folder=root/'backups';folder.mkdir(exist_ok=True)
        prefix = 'before-hierarchy-' if not current else ('before-volumes-' if current==2 else 'before-series-')
        backup=folder/(prefix+str(time.time_ns())+'.sqlite')
        dest=sqlite3.connect(backup)
        try:db.backup(dest)
        finally:dest.close()
    return str(backup) if backup else ''

def complete(db,backup):
    if backup is None:return
    db.execute('CREATE TABLE IF NOT EXISTS library_migrations(version INTEGER PRIMARY KEY,applied REAL NOT NULL,backup TEXT)')
    db.execute('INSERT INTO library_migrations VALUES(?,?,?)',(SCHEMA,time.time(),backup or None));db.commit()
