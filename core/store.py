import sqlite3,pathlib,threading,json,uuid,time,hashlib
from contextlib import contextmanager
import epub
from catalog_discovery import CATEGORIES
from segmentation import group_units
import term_forms
def uid():return uuid.uuid4().hex
def dumps(x):return json.dumps(x,ensure_ascii=False)
class Conflict(ValueError):pass
class Store:
    def __init__(self,path):
        self.path=pathlib.Path(path);self.path.mkdir(parents=True,exist_ok=True);self.lock=threading.RLock()
        self.db=sqlite3.connect(self.path/'library.sqlite',check_same_thread=False);self.db.row_factory=sqlite3.Row
        from migrations import prepare as prepare_migration,complete as complete_migration
        migration_backup=prepare_migration(self.db,self.path)
        self.db.executescript('''PRAGMA foreign_keys=ON; PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS books(id TEXT PRIMARY KEY,title TEXT,language TEXT,opf TEXT,chapters TEXT,created REAL);
        CREATE TABLE IF NOT EXISTS units(id TEXT PRIMARY KEY,book TEXT REFERENCES books,chapter INTEGER,ordinal INTEGER,data TEXT,selected TEXT,version INTEGER DEFAULT 0,locked INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS revisions(id TEXT PRIMARY KEY,unit TEXT REFERENCES units,text TEXT,author TEXT,created REAL,request TEXT);
        CREATE TRIGGER IF NOT EXISTS immutable_revision BEFORE UPDATE ON revisions BEGIN SELECT RAISE(ABORT,'immutable');END;
        CREATE TABLE IF NOT EXISTS terms(id TEXT PRIMARY KEY,book TEXT REFERENCES books,source TEXT,target TEXT,kind TEXT,aliases TEXT,note TEXT,version INTEGER DEFAULT 1);
        CREATE TABLE IF NOT EXISTS term_history(id TEXT,version INTEGER,data TEXT,PRIMARY KEY(id,version));
        CREATE TABLE IF NOT EXISTS review_adoptions(
            review TEXT, unit TEXT, original TEXT, selected TEXT, run TEXT,
            PRIMARY KEY(review,unit,original,selected));
        CREATE TABLE IF NOT EXISTS changes(id TEXT PRIMARY KEY,book TEXT,plan TEXT,result TEXT,state TEXT);
        CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,book TEXT,config TEXT,state TEXT,epoch INTEGER DEFAULT 0,done INTEGER DEFAULT 0,total INTEGER,error TEXT,created REAL);
        CREATE TABLE IF NOT EXISTS requests(id TEXT PRIMARY KEY,job TEXT,epoch INTEGER,unit TEXT,snapshot TEXT,receipt TEXT);
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT,type TEXT,data TEXT,created REAL);
        CREATE TABLE IF NOT EXISTS catalog_proposals(id TEXT PRIMARY KEY,book TEXT REFERENCES books,unit TEXT REFERENCES units,request TEXT REFERENCES requests,source TEXT,category TEXT,target TEXT,aliases TEXT,evidence TEXT,reason TEXT,state TEXT DEFAULT 'pending',created REAL,UNIQUE(request,source));
        CREATE INDEX IF NOT EXISTS catalog_proposals_book_state ON catalog_proposals(book,state);
        CREATE TABLE IF NOT EXISTS catalog_proposal_edits(proposal TEXT PRIMARY KEY REFERENCES catalog_proposals(id),data TEXT NOT NULL,version INTEGER NOT NULL,updated REAL NOT NULL);
        CREATE INDEX IF NOT EXISTS units_book_chapter_ordinal ON units(book,chapter,ordinal);
        CREATE INDEX IF NOT EXISTS units_book_ordinal ON units(book,ordinal);
        CREATE TABLE IF NOT EXISTS book_segmentation(book TEXT PRIMARY KEY REFERENCES books,mode TEXT,version INTEGER);
        CREATE TABLE IF NOT EXISTS unit_groups(member TEXT PRIMARY KEY REFERENCES units,head TEXT REFERENCES units);
        ''')
        from understanding import setup
        setup(self.db)
        from project_state import setup as setup_sessions
        setup_sessions(self.db)
        from drafts import setup as setup_drafts
        setup_drafts(self.db)
        from editions import setup as setup_editions
        setup_editions(self.db)
        from chapter_review import setup as setup_review
        setup_review(self.db)
        from book_pipeline import setup as setup_pipeline
        setup_pipeline(self.db)
        from machine_resolution import setup as setup_resolution
        setup_resolution(self.db)
        from review_state import setup as setup_review_state
        setup_review_state(self.db)
        from term_impacts import setup as setup_impacts
        setup_impacts(self.db)
        from series_workshop import setup as setup_series
        setup_series(self.db)
        import paragraph_drafts
        paragraph_drafts.setup(self.db)
        import hierarchy_context
        hierarchy_context.setup(self.db)
        self.db.execute('CREATE TABLE IF NOT EXISTS term_name_forms(term TEXT PRIMARY KEY REFERENCES terms,data TEXT NOT NULL)')
        self.db.execute("UPDATE review_findings SET state='accepted' WHERE state='repairing'")
        self.db.execute("UPDATE jobs SET state='interrupted',error='上次程序已結束，可建立續翻工作' WHERE state IN ('running','queued','paused')");self.db.commit()
        import dispatch_state
        dispatch_state.startup(self)
        self.upgrade_segmentation()
        import progress_cache
        progress_cache.setup(self)
        complete_migration(self.db,migration_backup)
    def visible_unit_id(self,id):
        with self.lock:
            row=self.db.execute('SELECT head FROM unit_groups WHERE member=?',(id,)).fetchone()
            return row['head'] if row else id
    def upgrade_segmentation(self):
        books=self.rows('SELECT id FROM books WHERE id NOT IN (SELECT book FROM book_segmentation)')
        backed_up=False
        for b in books:
            bid=b['id']
            # Never rewrite selected or historical translations to a new boundary scheme.
            if self.db.execute('SELECT 1 FROM revisions r JOIN units u ON r.unit=u.id WHERE u.book=? LIMIT 1',(bid,)).fetchone():
                with self.db:self.db.execute('INSERT INTO book_segmentation VALUES(?,?,1)',(bid,'source'))
                continue
            raw=(self.path/(bid+'.epub')).read_bytes();parsed=epub.parse(raw)
            old={ (u['resource'],u['xpath']):u for u in [self.unit(r['id']) for r in self.rows('SELECT id FROM units WHERE book=? ORDER BY ordinal',(bid,))] }
            parts=[]
            for u in parsed['units']:
                previous=old.get((u['resource'],u['xpath']))
                if not previous:raise ValueError('來源定位不一致，未變更既有分段')
                for key in ('id','source_text','mapping','source_sha256'):u[key]=previous[key]
                u['legacy_version']=previous['version'];parts.append(u)
            groups=group_units(parts)
            if not backed_up:
                backup=self.path/'backups'/('before-segmentation-'+str(time.time_ns())+'.sqlite');backup.parent.mkdir(exist_ok=True)
                dest=sqlite3.connect(backup)
                try:self.db.backup(dest)
                finally:dest.close()
                backed_up=True
            with self.db:
                for u in groups:
                    self.db.execute('UPDATE units SET data=?,ordinal=?,version=version+1 WHERE id=?',(dumps(u),u['ordinal'],u['id']))
                    for part in u.get('parts',[])[1:]:self.db.execute('INSERT INTO unit_groups VALUES(?,?)',(part['id'],u['id']))
                self.db.execute('INSERT INTO book_segmentation VALUES(?,?,1)',(bid,'context'))
                self.event('book.regrouped',{'book':bid,'before':len(parts),'after':len(groups)})
    def event(self,typ,data):self.db.execute('INSERT INTO events(type,data,created) VALUES(?,?,?)',(typ,dumps(data),time.time()))
    def rows(self,sql,args=()):return [dict(r) for r in self.db.execute(sql,args)]
    def import_book(self,data,language,grouping='context'):
        if language not in ('ja','zh-Hans'):raise ValueError('請選擇來源語言')
        import manuscript
        bid=uid()
        path=self.path/(bid+'.epub')
        units=[]
        try:
            parsed,scan,settings=manuscript.single_book(path,data,bid,language,grouping,units.extend)
            path.write_bytes(data)
            with self.lock,self.db:
                self.db.execute('INSERT INTO books VALUES(?,?,?,?,?,?)',(bid,parsed['title'],language,parsed['opf'],dumps(parsed['chapters']),time.time()))
                self.db.executemany('INSERT INTO units(id,book,chapter,ordinal,data) VALUES(?,?,?,?,?)',
                    ((u['id'],bid,u['chapter'],u['ordinal'],dumps(u)) for u in units))
                self.db.execute('INSERT INTO book_segmentation VALUES(?,?,1)',(bid,grouping))
                manuscript.register_single(self,bid,scan,settings,parsed['title']+'.epub')
                self.event('book.imported',{'book':bid,'source_sha256':scan['sha256']})
        except Exception:
            path.unlink(missing_ok=True)
            manuscript.filename(path).unlink(missing_ok=True)
            raise
        return bid
    def books(self):
        with self.lock:return self.rows('SELECT b.*,sb.series AS series_id,COUNT(u.id) AS total,SUM(CASE WHEN u.selected IS NOT NULL THEN 1 ELSE 0 END) AS done FROM books b LEFT JOIN series_books sb ON sb.book=b.id LEFT JOIN units u ON u.book=b.id AND u.id NOT IN (SELECT member FROM unit_groups) GROUP BY b.id ORDER BY b.created DESC')
    def units(self,bid,chapter=None,query='',offset=0,limit=100,anchor=None):
        offset=max(0,int(offset));limit=max(1,min(200,int(limit)))
        clause='u.book=? AND u.id NOT IN (SELECT member FROM unit_groups)';args=[bid]
        if chapter is not None:clause+=' AND u.chapter=?';args.append(int(chapter))
        if query:clause+=' AND (instr(json_extract(u.data,\'$.source_text\'),?)>0 OR instr(COALESCE(r.text,\'\'),?)>0)';args.extend([query,query])
        with self.lock:
            if anchor:
                target=self.db.execute('SELECT u.ordinal FROM units u LEFT JOIN revisions r ON r.id=u.selected WHERE '+clause+' AND u.id=?',args+[anchor]).fetchone()
                if not target:raise ValueError('定位段落不在目前書籍、章節或搜尋範圍')
                index=self.db.execute('SELECT COUNT(*) FROM units u LEFT JOIN revisions r ON r.id=u.selected WHERE '+clause+' AND u.ordinal<?',args+[target[0]]).fetchone()[0]
                offset=(index//limit)*limit
            total=self.db.execute('SELECT COUNT(*) FROM units u LEFT JOIN revisions r ON r.id=u.selected WHERE '+clause,args).fetchone()[0]
            rows=self.rows('SELECT u.*,r.text AS translation,r.author FROM units u LEFT JOIN revisions r ON r.id=u.selected WHERE '+clause+' ORDER BY u.ordinal LIMIT ? OFFSET ?',args+[min(200,int(limit)),int(offset)])
            return {'total':total,'offset':offset,'items':[dict(r,**json.loads(r.pop('data'))) for r in rows]}
    def unit(self,id):
        with self.lock:
            r=self.db.execute('SELECT * FROM units WHERE id=?',(id,)).fetchone()
            if not r:raise ValueError('段落不存在')
            d=dict(r);d.update(json.loads(d.pop('data')));return d
    @contextmanager
    def atomic_write(self):
        """Acquire the SQLite writer before checking versions, including across windows."""
        with self.lock:
            if not self.db.in_transaction:
                with self.db:
                    self.db.execute('BEGIN IMMEDIATE')
                    yield
                return
            self.db.execute('SAVEPOINT workshop_write')
            try:
                yield
            except BaseException:
                self.db.execute('ROLLBACK TO workshop_write')
                raise
            finally:
                self.db.execute('RELEASE workshop_write')

    def select_machine_revision(self, unit, candidate):
        # The caller owns the writer transaction from validation to receipt.
        if not self.db.in_transaction:
            raise RuntimeError('自動選稿必須在寫入交易內進行')
        import finalization
        finalization.guard_model_edit(self, self.unit(unit['id']))
        changed = self.db.execute('''UPDATE units SET selected=?,version=version+1
            WHERE id=? AND version=? AND selected IS ? AND locked=0
            AND EXISTS(SELECT 1 FROM revisions WHERE id=? AND unit=units.id)
            AND NOT EXISTS(SELECT 1 FROM workspace_drafts WHERE unit=units.id)''',
            (candidate, unit['id'], unit['version'], unit['selected'], candidate))
        if changed.rowcount != 1:
            raise Conflict('選稿已變更、鎖定或仍有暫存，未採用模型候選')

    def _revision(self,u,text,author,request=None,select=False,expected=None):
        epub.validate_text(u,text)
        now=self.unit(u['id'])
        if expected is not None and now['version']!=expected:raise Conflict('譯稿已變更，請重新載入後比較')
        rid=uid()
        self.db.execute('INSERT INTO revisions VALUES(?,?,?,?,?,?)',(rid,u['id'],text,author,time.time(),request))
        if select:
            self.db.execute('UPDATE units SET selected=?,version=version+1,locked=? WHERE id=?',
                            (rid,1 if author=='人工' else now['locked'],u['id']))
        self.event('candidate.saved',{'unit':u['id'],'candidate':rid})
        return rid

    def revision(self,u,text,author,request=None,select=False,expected=None):
        with self.atomic_write():
            return self._revision(u,text,author,request,select,expected)

    def edit(self,id,text,expected,*,draft_version=None,recovery=None):
        import drafts
        if type(expected) is not int:raise Conflict('缺少選稿版本，請重新比較')
        with self.atomic_write():
            if draft_version is not None and (type(draft_version) is not int or drafts.get(self,id)['version']!=draft_version):
                raise Conflict('另一個視窗已修改草稿，請重新比較')
            rid=self._revision(self.unit(id),text,'人工',select=True,expected=expected)
            drafts.clear_saved(self,id,text)
            if recovery:
                drafts.resolve_copy(self,id,recovery,text)
            return rid
    def revisions(self,id):
        with self.lock:return self.rows('SELECT * FROM revisions WHERE unit=? ORDER BY created DESC',(id,))
    def select(self,id,rid,expected,locked):
        with self.atomic_write():
            r=self.db.execute('SELECT * FROM revisions WHERE id=? AND unit=?',(rid,id)).fetchone()
            if not r:raise ValueError('候選不屬於這個段落')
            if r['request'] and self.unit(id)['selected']!=rid:
                from reference_delivery import guard_candidate
                guard_candidate(self,r['request'],id)
            from drafts import get as get_draft,clear_saved
            draft=get_draft(self,id)['data']
            if draft and draft.get('text')!=r['text']:raise Conflict('此區塊有未保存的人工草稿，請先保存再選用候選')
            c=self.db.execute('UPDATE units SET selected=?,version=version+1,locked=? WHERE id=? AND version=?',(rid,int(locked),id,expected))
            if c.rowcount!=1:raise Conflict('選稿衝突，請重新載入')
            clear_saved(self,id,r['text'])
    def terms(self,bid):
        with self.lock:
            rows=self.rows("""SELECT t.*, f.data AS forms FROM terms t
                LEFT JOIN term_name_forms f ON f.term=t.id WHERE t.book=?
                ORDER BY t.kind,t.source,t.rowid""",(bid,))
            for t in rows:
                t['aliases']=json.loads(t['aliases'])
                t['name_forms']=json.loads(t.pop('forms') or '[]')
            return rows
    def save_term(self,bid,t):
        if not t.get('source','').strip() or not t.get('target','').strip():raise ValueError('請填入表記與譯名')
        if t.get('kind') not in ('人物','術語','記憶'):raise ValueError('不支援的詞條類型')
        with self.lock,self.db:
            tid=t.get('id') or uid();old=self.db.execute('SELECT * FROM terms WHERE id=? AND book=?',(tid,bid)).fetchone()
            if t.get('id') and not old:raise ValueError('詞條不存在或不屬於這本書')
            if old and old['version']!=t.get('version'):raise Conflict('詞條已被修改')
            version=old['version']+1 if old else 1
            previous=self.db.execute('SELECT data FROM term_name_forms WHERE term=?',(tid,)).fetchone()
            forms=term_forms.validate(t.get('name_forms',json.loads(previous[0]) if previous else []),t['source'].strip())
            if old:self.db.execute('INSERT INTO term_history VALUES(?,?,?)',(tid,old['version'],dumps(dict(old,name_forms=json.loads(previous[0]) if previous else []))))
            self.db.execute('INSERT OR REPLACE INTO terms VALUES(?,?,?,?,?,?,?,?)',(tid,bid,t['source'].strip(),t['target'].strip(),t['kind'],dumps(t.get('aliases',[])),t.get('note',''),version))
            self.db.execute('INSERT OR REPLACE INTO term_name_forms VALUES(?,?)',(tid,dumps(forms)))
            return tid
    def catalog_proposals(self,bid):
        with self.lock:
            rows=self.rows("SELECT p.*,u.chapter,u.ordinal FROM catalog_proposals p JOIN units u ON u.id=COALESCE((SELECT head FROM unit_groups WHERE member=p.unit),p.unit) WHERE p.book=? AND p.state='pending' ORDER BY p.created,p.source LIMIT 500",(bid,))
            return [self.catalog_proposal_value(row) for row in rows]
    def catalog_proposal_value(self,row):
        value=dict(row);value['aliases']=json.loads(value['aliases']);value['version']=0;value['edited']=False
        origin=self.db.execute('SELECT analysis,importance,occurrences FROM understanding_terms WHERE proposal=?',(value['id'],)).fetchone()
        if origin:value.update(dict(origin))
        edit=self.db.execute('SELECT data,version FROM catalog_proposal_edits WHERE proposal=?',(value['id'],)).fetchone()
        if edit:value.update(json.loads(edit['data']));value['version']=edit['version'];value['edited']=True
        return value
    def edit_catalog_proposal(self,bid,pid,body):
        if set(body)!={'category','target','reason','version'}:raise ValueError('僅能修改建議分類、譯名與說明；原文依據保持不變')
        if body['category'] not in CATEGORIES:raise ValueError('不支援的辨識類型')
        if not isinstance(body['target'],str) or not body['target'].strip() or len(body['target'])>100:raise ValueError('建議譯名須為 1 至 100 字')
        if not isinstance(body['reason'],str) or len(body['reason'])>500:raise ValueError('辨識說明最多 500 字，可留空')
        if type(body['version']) is not int or body['version']<0:raise ValueError('無效的候選版本')
        with self.lock,self.db:
            row=self.db.execute('SELECT * FROM catalog_proposals WHERE id=? AND book=?',(pid,bid)).fetchone()
            if not row:raise ValueError('辨識建議不屬於這本書')
            if row['state']!='pending':raise Conflict('這項建議已核對；已採用的詞條請至名詞對應表修改')
            before=self.catalog_proposal_value(row)
            if body['version']!=before['version']:raise Conflict('候選已被修改，請取消編輯後重新開啟')
            data={key:body[key].strip() for key in ('category','target','reason')}
            self.db.execute('INSERT OR REPLACE INTO catalog_proposal_edits VALUES(?,?,?,?)',(pid,dumps(data),before['version']+1,time.time()))
            self.event('catalog.proposal.edited',{'book':bid,'proposal':pid,'before':{key:before[key] for key in data},'after':data,'version':before['version']+1})
            return self.catalog_proposal_value(row)
    def review_catalog(self,bid,ids,action):
        if action not in ('accept','reject') or not isinstance(ids,list) or not 1<=len(ids)<=200 or any(not isinstance(i,str) for i in ids) or len(ids)!=len(set(ids)):raise ValueError('請選取 1 至 200 項建議')
        result={'accepted':0,'rejected':0,'existing':0,'already_reviewed':0}
        with self.lock,self.db:
            rows=[]
            for pid in ids:
                row=self.db.execute('SELECT * FROM catalog_proposals WHERE id=? AND book=?',(pid,bid)).fetchone()
                if not row:raise ValueError('辨識建議不屬於這本書')
                rows.append(row)
            for row in rows:
                if row['state']!='pending':result['already_reviewed']+=1;continue
                row=self.catalog_proposal_value(row)
                state='rejected'
                if action=='accept':
                    exists=self.db.execute('SELECT 1 FROM terms WHERE book=? AND source=?',(bid,row['source'])).fetchone()
                    if exists:state='existing';result['existing']+=1
                    else:
                        self.db.execute('INSERT INTO terms VALUES(?,?,?,?,?,?,?,1)',(uid(),bid,row['source'],row['target'],'人物' if row['category']=='人物' else '術語',dumps(row['aliases']),('['+row['category']+'] '+row['reason']).strip()))
                        state='accepted';result['accepted']+=1
                else:result['rejected']+=1
                self.db.execute('UPDATE catalog_proposals SET state=? WHERE id=?',(state,row['id']))
            self.event('catalog.reviewed',{'book':bid,**result})
        return result
    def preview_change(self,bid,old,new,chapter=None,include_locked=False):
        if not old or not new or old==new:raise ValueError('請提供不同的舊譯名與新譯名')
        items=[]
        with self.lock,self.db:
            rows=self.rows('''SELECT u.*,r.text FROM units u JOIN revisions r ON r.id=u.selected AND r.unit=u.id
                WHERE u.book=? AND u.id NOT IN (SELECT member FROM unit_groups) ORDER BY u.ordinal''',(bid,))
            for row in rows:
                if chapter is not None and row['chapter']!=chapter:continue
                if old not in row['text']:continue
                u=self.unit(row['id']);text=row['text']
                # Never replace protected marker contents or cross token boundaries.
                import re
                parts=re.split(r'(\[\[[a-f0-9]{8}:\d+\]\])',text)
                changed=''.join(p if i%2 else p.replace(old,new) for i,p in enumerate(parts))
                if changed==text:continue
                epub.validate_text(u,changed)
                items.append({'unit':u['id'],'chapter':u['chapter'],'source':u['source_text'],'base':row['selected'],'version':row['version'],'before':text,'after':changed,'mapping':u['mapping'],'boundaries':u.get('boundaries',[]),'locked':bool(row['locked']),'checked':not row['locked'] or include_locked})
            cid=uid();plan={'old':old,'new':new,'items':items}
            self.db.execute('INSERT INTO changes VALUES(?,?,?,?,?)',(cid,bid,dumps(plan),'[]','preview'))
            return {'id':cid,**plan}
    def _apply_rename(self,book,p):
        # A checked locked row is an explicit human override of that exact
        # selection, never of a later lock or an unsaved draft.
        with self.atomic_write():
            current=self.db.execute("""SELECT u.*,r.text FROM units u
                JOIN revisions r ON r.id=u.selected AND r.unit=u.id
                WHERE u.id=? AND u.book=? AND u.id NOT IN (SELECT member FROM unit_groups)""",
                (p['unit'],book)).fetchone()
            if (not current or current['version']!=p['version'] or current['selected']!=p['base']
                    or current['locked']!=int(p['locked']) or current['text']!=p['before']):
                raise Conflict('選稿或鎖定狀態已變更')
            if self.db.execute('SELECT 1 FROM workspace_drafts WHERE unit=?',(p['unit'],)).fetchone():
                raise Conflict('有尚未保存的草稿')
            epub.validate_text(self.unit(p['unit']),p['after'])
            rid=uid()
            self.db.execute('INSERT INTO revisions VALUES(?,?,?,?,?,NULL)',
                            (rid,p['unit'],p['after'],'人工批次修改',time.time()))
            changed=self.db.execute("""UPDATE units SET selected=?,version=version+1,locked=1
                WHERE id=? AND book=? AND version=? AND selected IS ? AND locked=?
                AND NOT EXISTS(SELECT 1 FROM workspace_drafts WHERE unit=units.id)""",
                (rid,p['unit'],book,p['version'],p['base'],int(p['locked'])))
            if changed.rowcount!=1:
                raise Conflict('選稿已變更，請重新預覽')
            return dict(p,status='applied',result=rid,result_version=p['version']+1)

    def apply_change(self,cid,ids):
        if not isinstance(ids,list) or not ids or not all(isinstance(k,str) for k in ids):
            raise ValueError('請勾選要修改的段落')
        if len(ids)>500:raise ValueError('每次最多修改 500 段，請縮小章節範圍')
        with self.atomic_write():
            row=self.db.execute('SELECT * FROM changes WHERE id=?',(cid,)).fetchone()
            if not row or row['state']!='preview':raise Conflict('預覽已套用或不存在')
            items=json.loads(row['plan'])['items'];results=[]
            chosen=set(ids)
            if len(chosen)!=len(ids) or chosen-{p['unit'] for p in items}:
                raise ValueError('勾選範圍與預覽不符')
            for p in items:
                if p['unit'] not in chosen:continue
                try:
                    results.append(self._apply_rename(row['book'],p))
                except Conflict as exc:
                    results.append(dict(p,status='conflict',reason=str(exc)))
            state='applied' if any(p['status']=='applied' for p in results) else 'conflict'
            changed=self.db.execute("UPDATE changes SET result=?,state=? WHERE id=? AND state='preview'",
                                    (dumps(results),state,cid))
            if changed.rowcount!=1:raise Conflict('預覽已失效，本批未套用')
            return results

    def undo_change(self,cid):
        with self.atomic_write():
            row=self.db.execute('SELECT * FROM changes WHERE id=?',(cid,)).fetchone()
            if not row or row['state']!='applied':raise Conflict('找不到可撤回的修改')
            results=json.loads(row['result'])
            for p in results:
                if p['status']!='applied':continue
                c=self.db.execute("""UPDATE units SET selected=?,version=version+1,locked=?
                    WHERE id=? AND book=? AND selected IS ? AND version=? AND locked=1
                    AND NOT EXISTS(SELECT 1 FROM workspace_drafts WHERE unit=units.id)
                    AND id NOT IN (SELECT member FROM unit_groups)""",
                    (p['base'],int(p['locked']),p['unit'],row['book'],p['result'],p['result_version']))
                p['status']='reverted' if c.rowcount==1 else 'conflict'
            changed=self.db.execute("UPDATE changes SET result=?,state='reverted' WHERE id=? AND state='applied'",
                                    (dumps(results),cid))
            if changed.rowcount!=1:raise Conflict('修改狀態已變更，本批未撤回')
            return results
    def export(self,bid,bilingual,draft,*,link_report=None,scope=None):
        with self.lock:
            b=dict(self.db.execute('SELECT * FROM books WHERE id=?',(bid,)).fetchone())
            sql='SELECT u.id,r.text FROM units u LEFT JOIN revisions r ON r.id=u.selected WHERE u.book=? AND u.id NOT IN (SELECT member FROM unit_groups)'
            params=(bid,)
            if scope:
                sql+=' AND u.chapter IN (SELECT value FROM json_each(?))'
                params+=(dumps(scope.selection['chapters']),)
            rows=self.rows(sql+' ORDER BY u.ordinal',params)
            us=[self.unit(x['id']) for x in rows]
            selected={x['id']:x['text'] for x in rows if x['text'] is not None}
            import manuscript
            info=scope.info if scope else manuscript.current(self,bid)
            if info:
                return manuscript.translated(self,bid,info,us,selected,bilingual,draft,link_report=link_report,scope=scope)
            import source_coverage
            layout=source_coverage.legacy_layout(self,bid)
        return epub.export((self.path/(bid+'.epub')).read_bytes(),us,selected,b['opf'],bilingual,draft,layout=layout)
