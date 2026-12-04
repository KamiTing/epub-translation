"""Insert a synthetic terminal job into an isolated GUI test database."""
import pathlib,sqlite3,sys,time,uuid

with sqlite3.connect(pathlib.Path(sys.argv[1])/'library.sqlite') as db:
    db.execute('INSERT INTO jobs(id,book,config,state,total,error,created) VALUES(?,?,?,?,?,?,?)',
               (uuid.uuid4().hex,sys.argv[2],'{}','failed',1,'合成測試：模型連線失敗，已保存稿件不受影響。',time.time()))
