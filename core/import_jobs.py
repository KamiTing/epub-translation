"""Stage imports outside the live database, then publish in one transaction."""
import threading,sqlite3,time,pathlib,uuid,json,re
import manuscript
from store import dumps

class Imports:
    def __init__(self,store):
        self.store=store;self.jobs={};self.lock=threading.RLock()
        self.directory=store.path/'.imports';self.directory.mkdir(exist_ok=True)
        for file in self.directory.glob('*.json'):
            if not re.fullmatch(r'[a-f0-9]{32}',file.stem):continue
            try:state=json.loads(file.read_text(encoding='utf8'))
            except (ValueError,OSError):continue
            id=file.stem
            if state.get('id')!=id:continue
            exists=store.db.execute('SELECT 1 FROM books WHERE id=?',(id,)).fetchone()
            if exists:state.update(stage='completed',book=id)
            elif state.get('stage') not in ('failed','cancelled'):state.update(stage='failed',error='上次匯入中斷，請重新選擇原檔')
            state['cancel']=threading.Event();self.jobs[id]=state
            for name in (id+'.sqlite',id+'.epub'):(self.directory/name).unlink(missing_ok=True)
            (self.directory/(id+'.twbook')).unlink(missing_ok=True)
            if not exists:
                (store.path/(id+'.epub')).unlink(missing_ok=True)
                (store.path/(id+'.twbook')).unlink(missing_ok=True)
    def get(self,id):
        with self.lock:
            if id not in self.jobs:raise ValueError('匯入工作不存在；若程式曾重開，請重新選擇檔案')
            return {k:v for k,v in self.jobs[id].items() if k not in ('cancel','source_path')}
    def cancel(self,id):
        with self.lock:
            self.get(id)
            if self.jobs[id]['stage'] not in ('completed','failed','cancelled','committing'):self.jobs[id]['cancel'].set()
        return self.get(id)
    def start(self,path,language,grouping):
        if language not in ('ja','zh-Hans') or grouping not in ('source','context'):raise ValueError('不支援的匯入設定')
        path=pathlib.Path(path)
        if not path.is_file() or path.suffix.lower()!='.epub' or path.stat().st_size>128*1024*1024:raise ValueError('請選擇 128 MiB 以內的 EPUB')
        with self.lock:
            if any(j['stage'] not in ('completed','failed','cancelled') for j in self.jobs.values()):raise ValueError('請等待或取消目前匯入')
            id=uuid.uuid4().hex;self.jobs[id]={'id':id,'stage':'queued','filename':path.name,'source_path':str(path.resolve()),'done':0,'total':0,'raw_units':0,'cancel':threading.Event()}
        threading.Thread(target=self.run,args=(id,path,language,grouping),daemon=True).start();return self.get(id)
    def run(self,id,path,language,grouping):
        state=self.jobs[id];temp=self.directory/(id+'.sqlite');copy=self.directory/(id+'.epub');db=None;published=False;dest=self.store.path/(id+'.epub')
        def update(value):
            with self.lock:
                state.update(value);meta=self.directory/(id+'.json');tmp=self.directory/(id+'.json.tmp');tmp.write_text(dumps({k:v for k,v in state.items() if k!='cancel'}),encoding='utf8');tmp.replace(meta)
        try:
            update({'stage':'inspecting'});data=path.read_bytes();copy.write_bytes(data)
            db=sqlite3.connect(temp);db.execute('CREATE TABLE staged(id TEXT,chapter INTEGER,ordinal INTEGER,data TEXT)')
            def chunk(rows):
                db.executemany('INSERT INTO staged VALUES(?,?,?,?)',[(u['id'],u['chapter'],u['ordinal'],dumps(u)) for u in rows]);db.commit()
            parsed,scan,settings=manuscript.single_book(copy,data,id,language,grouping,chunk,update,state['cancel'].is_set)
            if state['cancel'].is_set():raise ValueError('匯入已取消')
            update({'stage':'committing','raw_units':parsed['raw_count'],'units':parsed['group_count']})
            # Existing readers keep their data until the atomic publish finishes.
            with self.store.lock,self.store.db:
                copy.replace(dest)
                manuscript.filename(copy).replace(manuscript.filename(dest))
                self.store.db.execute('INSERT INTO books VALUES(?,?,?,?,?,?)',(id,parsed['title'],language,parsed['opf'],dumps(parsed['chapters']),time.time()))
                cursor=db.execute('SELECT * FROM staged ORDER BY ordinal')
                while rows:=cursor.fetchmany(500):self.store.db.executemany('INSERT INTO units(id,book,chapter,ordinal,data) VALUES(?,?,?,?,?)',[(u[0],id,u[1],u[2],u[3]) for u in rows])
                manuscript.register_single(self.store,id,scan,settings,path.name)
                self.store.db.execute('INSERT INTO book_segmentation VALUES(?,?,1)',(id,grouping));self.store.event('book.imported',{'book':id,'source_sha256':scan['sha256']})
            published=True;update({'stage':'completed','book':id,'done':len(parsed['chapters']),'total':len(parsed['chapters'])})
        except Exception as e:update({'stage':'cancelled' if state['cancel'].is_set() else 'failed','error':str(e)})
        finally:
            if db:db.close()
            for file in (temp,copy,manuscript.filename(copy)):file.unlink(missing_ok=True)
            if not published:
                dest.unlink(missing_ok=True)
                manuscript.filename(dest).unlink(missing_ok=True)
