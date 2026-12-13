"""Reversible staged imports, per-volume layout revisions and source editions."""
from collections import Counter
from contextlib import closing
import base64
import json
from pathlib import Path
import re
import shutil
import sqlite3
import threading
import time

import manuscript
import formatter
import editions
import epub
import series_source
import standard_epub
import txt_source
from store import Conflict, dumps, uid


def setup(db):
    import volume_plan
    volume_plan.setup(db)
    db.executescript('''
    CREATE TABLE IF NOT EXISTS series(id TEXT PRIMARY KEY,title TEXT NOT NULL,created REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS series_books(
      series TEXT NOT NULL REFERENCES series(id),book TEXT NOT NULL UNIQUE REFERENCES books(id),
      volume_order INTEGER NOT NULL,kind TEXT NOT NULL CHECK(kind IN ('main','extra')),
      created REAL NOT NULL,PRIMARY KEY(series,book),UNIQUE(series,volume_order)
    );
    CREATE TABLE IF NOT EXISTS workshop_sources(
      book TEXT PRIMARY KEY REFERENCES books(id),sha256 TEXT NOT NULL,scan TEXT NOT NULL,
      filename TEXT NOT NULL,created REAL NOT NULL
    );
    CREATE INDEX IF NOT EXISTS workshop_sources_sha ON workshop_sources(sha256);
    CREATE TABLE IF NOT EXISTS workshop_layouts(
      book TEXT NOT NULL REFERENCES books(id),version INTEGER NOT NULL,settings TEXT NOT NULL,created REAL NOT NULL,
      PRIMARY KEY(book,version)
    );
    CREATE TABLE IF NOT EXISTS workshop_import_batches(id TEXT PRIMARY KEY,stage TEXT NOT NULL,created REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS workshop_import_entries(
      id TEXT PRIMARY KEY,batch TEXT NOT NULL REFERENCES workshop_import_batches(id),ordinal INTEGER NOT NULL,
      path TEXT NOT NULL,filename TEXT NOT NULL,stage TEXT NOT NULL,done INTEGER NOT NULL DEFAULT 0,
      total INTEGER NOT NULL DEFAULT 0,scan TEXT,error TEXT,book TEXT REFERENCES books(id),
      UNIQUE(batch,ordinal)
    );
    CREATE TABLE IF NOT EXISTS workshop_text_encodings(
      entry TEXT PRIMARY KEY REFERENCES workshop_import_entries(id),encoding TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS workshop_import_publications(
      batch TEXT NOT NULL REFERENCES workshop_import_batches(id),key TEXT NOT NULL,
      series TEXT NOT NULL REFERENCES series(id),intent TEXT NOT NULL,created REAL NOT NULL,
      PRIMARY KEY(batch,key)
    );
    CREATE TABLE IF NOT EXISTS workshop_import_results(
      batch TEXT NOT NULL,key TEXT NOT NULL,entry TEXT NOT NULL REFERENCES workshop_import_entries(id),
      status TEXT NOT NULL,book TEXT REFERENCES books(id),error TEXT,
      PRIMARY KEY(batch,key,entry),
      FOREIGN KEY(batch,key) REFERENCES workshop_import_publications(batch,key)
    );
    ''')
    import source_catalog
    source_catalog.setup(db)


def identifier(value, label):
    if not isinstance(value,str) or not re.fullmatch(r'[a-f0-9]{32}',value):
        raise ValueError(label+'識別碼無效')
    return value


def check_fields(value, allowed):
    if not isinstance(value,dict) or set(value)-set(allowed):
        raise ValueError('整理設定含有未知欄位')


def name(value, label, limit=300):
    if not isinstance(value,str) or not value.strip() or len(value.strip()) > limit or any(ord(c)<32 for c in value):
        raise ValueError(label+'必須為 1 至 '+str(limit)+' 個字元')
    return value.strip()


def request_key(body):
    return name(body.get('request_key'), '提交識別碼', 100)


def error_message(error):
    if isinstance(error,OSError):
        return ('無法讀取或保存書籍：'+(error.strerror or type(error).__name__))[:600]
    return str(error)[:600]


def placement(value):
    if isinstance(value,str):
        value = {'placement':value}
    check_fields(value, ('placement','document','node'))
    action = value.get('placement')
    if action in ('original','hidden','appendix') and set(value) == {'placement'}:
        return value
    if action in ('before','after') and set(value) == {'placement','document','node'}:
        if type(value['node']) is int and 0 < value['node'] <= 250000:
            identifier(value['document'],'文件')
            return value
    raise ValueError('插圖位置無效')


LAYOUT_FIELDS = ('language','chapters','images','toc','hidden_documents','hidden_paragraphs','collapse_spaces','standard_indent',*formatter.FIELDS)


def layout_settings(source, changes):
    check_fields(changes, LAYOUT_FIELDS)
    chapters = {c['id']:c for c in source['chapters']}
    docs = {d['id']:d for d in source['documents'] if d['role'] != 'navigation'}
    images = {o['id']:o for o in source['images']}
    toc = {entry['section_key']:entry for entry in source['toc']}
    result = {'chapters':{}, 'images':{}, 'toc':{}, 'hidden_documents':[], 'hidden_paragraphs':{},
              'language':source['language'], 'collapse_spaces':'formatter' not in source and source.get('source_format')!='txt', 'standard_indent':False}
    result.update(formatter.configure(source,changes))
    for field in ('language','collapse_spaces','standard_indent'):
        if field in changes:
            result[field] = changes[field]
    if result['language'] not in series_source.LANGUAGES or any(type(result[field]) is not bool for field in ('collapse_spaces','standard_indent')):
        raise ValueError('語言或排版選項無效')
    for field,items in (('chapters',chapters),('images',images),('toc',toc)):
        check_fields(changes.get(field,{}),items)
    hidden = changes.get('hidden_documents', [])
    if not isinstance(hidden,list) or any(not isinstance(id,str) or id not in docs for id in hidden) or len(set(hidden)) != len(hidden):
        raise ValueError('隱藏文件的識別碼無效')
    if len(hidden) == len(docs):
        raise ValueError('整理版至少需要保留一份正文或圖片文件')
    result['hidden_documents'] = sorted(hidden)
    hidden,auto_omit=formatter.effective(source,result)
    if len(hidden)==len(docs):
        raise ValueError('自動清理後沒有保留的文件，請先還原部分項目。')
    check_fields(changes.get('hidden_paragraphs',{}),docs)
    for doc,nodes in changes.get('hidden_paragraphs',{}).items():
        if not isinstance(nodes,list) or any(type(node) is not int or not 0 < node <= 250000 for node in nodes):
            raise ValueError('隱藏段落的位置無效')
        if nodes:
            result['hidden_paragraphs'][doc] = sorted(set(nodes))
    for ident,change in changes.get('chapters',{}).items():
        check_fields(change, ('title','language'))
        update = {}
        if 'title' in change:
            update['title'] = name(change['title'],'章名')
        if 'language' in change:
            if change['language'] not in series_source.LANGUAGES:
                raise ValueError('章節語言無效')
            update['language'] = change['language']
        if update:
            result['chapters'][ident] = update
    for ident,choice in changes.get('images',{}).items():
        operation = placement(choice)
        if operation['placement'] == 'original':
            continue
        if operation['placement'] in ('before','after') and (operation['document'] not in docs or operation['document'] in hidden):
            raise ValueError('插圖目標文件已隱藏或無法定位')
        if operation['placement'] in ('before','after') and (operation['node'] in result['hidden_paragraphs'].get(operation['document'],[]) or operation['node'] in auto_omit.get(operation['document'],())):
            raise ValueError('插圖目的段落已隱藏，請先改用其他位置')
        result['images'][ident] = operation
    for entry,target in changes.get('toc',{}).items():
        if not isinstance(target,str) or target not in chapters or chapters[target]['document'] in hidden:
            raise ValueError('目錄目標已隱藏或無法定位')
        result['toc'][entry] = target
    return result


def summarize(source, settings):
    changes = Counter()
    hidden,omitted=formatter.effective(source,settings)
    blockers = []
    for occurrence in source['images']:
        image = occurrence['id']
        selected = settings['images'].get(image,{'placement':'original'})
        action = 'hidden_document' if occurrence['document'] in hidden else selected['placement']
        changes[action] += 1
        if occurrence['missing'] and action not in ('hidden','hidden_document'):
            blockers.append({'id':image,'path':occurrence['path'],'text':'找不到圖片來源。請確認，或將此處設為隱藏。'})
    return {'images':dict(changes),'hidden_documents':len(hidden),'chapter_changes':len(settings['chapters']), 'standard_indent':settings['standard_indent'],
            'hidden_paragraphs':sum(len(nodes) for nodes in omitted.values()),
            'cleanup_groups':len(formatter.applied(source,settings)),
            'toc_repaired':sum(e['section_key'] in settings['toc'] or e['status']=='repaired' for e in source['toc']),
            'toc_unresolved':sum(e['status']=='unresolved' and e['section_key'] not in settings['toc'] for e in source['toc']),
            'empty_paragraphs':sum(d.get('empty_paragraphs',0) for d in source['documents'] if d['id'] not in hidden) if settings['collapse_spaces'] else 0,
            'blockers':blockers}


def public_scan(source):
    return dict(source, documents=[{k:v for k,v in d.items() if k != 'anchors'} for d in source['documents']])


def default_group(filename):
    stem = Path(filename).stem
    match = re.match(r'^(.*?)(?: +(?:短篇|番外))? *[-–—] *(\d{1,4})$',stem)
    if not match:
        return stem, 1, 'main'
    return match[1],int(match[2]),'extra' if re.search(r'(?:短篇|番外)\s*[-–—]',stem) else 'main'


class Workshop:
    def __init__(self, store):
        self.store = store
        self.directory = store.path/'.series-imports'
        self.directory.mkdir(exist_ok=True)
        self.workers = {}
        self.operations = threading.RLock()
        with store.lock,store.db:
            store.db.execute("UPDATE workshop_import_entries SET stage='failed',error='上次掃描中斷，可重試此卷' WHERE stage IN ('queued','scanning')")
            store.db.execute("UPDATE workshop_import_batches SET stage='ready' WHERE stage IN ('scanning','publishing','cancelling')")
            entries = store.rows('SELECT e.id,e.stage,e.filename,b.id AS existing FROM workshop_import_entries e LEFT JOIN books b ON e.id=b.id')
            for entry in entries:
                if entry['stage'] in ('published','cancelled','failed','source'):
                    self._copy(entry['id']).unlink(missing_ok=True)
                    manuscript.filename(self._copy(entry['id'])).unlink(missing_ok=True)
                if not entry['existing']:
                    (store.path/(entry['id']+'.twbook')).unlink(missing_ok=True)
                    (store.path/(entry['id']+'.epub')).unlink(missing_ok=True)
                    if Path(entry['filename']).suffix.lower()=='.txt':
                        self._original_text(entry['id']).unlink(missing_ok=True)
                if entry['stage'] in ('published','cancelled','source'):
                    self._staged_text(entry['id']).unlink(missing_ok=True)
        for file in self.directory.glob('*.pending'):
            file.unlink(missing_ok=True)

    def _copy(self, entry):
        return self.directory/(identifier(entry,'掃描項目')+'.epub')

    def _staged_text(self, entry):
        return self.directory/(identifier(entry,'掃描項目')+'.txt')

    def _original_text(self, book):
        return self.store.path/(identifier(book,'工作專案')+'.txt')

    def _batch(self, batch):
        item = self.store.db.execute('SELECT * FROM workshop_import_batches WHERE id=?',(identifier(batch,'批次'),)).fetchone()
        if not item:
            raise ValueError('找不到此掃描批次')
        return dict(item)

    def _entry(self, batch, entry):
        self._batch(batch)
        row = self.store.db.execute('SELECT * FROM workshop_import_entries WHERE batch=? AND id=?',(batch,identifier(entry,'掃描項目'))).fetchone()
        if not row:
            raise ValueError('找不到此批次的掃描項目')
        return dict(row)

    def _duplicate(self, sha):
        existing = self.store.db.execute(
            '''SELECT b.id,b.title,sb.series FROM workshop_sources ws JOIN books b ON b.id=ws.book
               LEFT JOIN series_books sb ON sb.book=b.id WHERE ws.sha256=? ORDER BY b.created LIMIT 1''',(sha,)).fetchone()
        if existing is None:
            existing = self.store.db.execute(
                '''SELECT b.id,b.title,sb.series FROM events e JOIN books b ON b.id=json_extract(e.data,'$.book')
                   LEFT JOIN series_books sb ON sb.book=b.id
                   WHERE e.type='book.imported' AND json_extract(e.data,'$.source_sha256')=? ORDER BY b.created LIMIT 1''',(sha,)).fetchone()
        return dict(existing) if existing else None

    def get(self, batch):
        with self.store.lock:
            result = self._batch(batch)
            entries = self.store.rows('''SELECT e.id,e.filename,e.ordinal,e.stage,e.done,e.total,e.error,e.book,e.scan,c.encoding AS encoding_requested
               FROM workshop_import_entries e LEFT JOIN workshop_text_encodings c ON e.id=c.entry WHERE e.batch=? ORDER BY e.ordinal''',(batch,))
            for entry in entries:
                encoded = entry.pop('scan')
                group,order,kind = default_group(entry['filename'])
                entry.update(group=group,order=order,kind=kind,source_format=Path(entry['filename']).suffix.lower().lstrip('.'))
                if entry['stage']=='source':
                    info=self.store.db.execute('SELECT series,source FROM series_assets WHERE asset=?',(entry['id'],)).fetchone()
                    if info:
                        entry.update(series=info[0],source=info[1])
                if encoded:
                    scan = json.loads(encoded)
                    entry.update({key:scan[key] for key in ('sha256','title','language','declared_language','language_conflict','stats')})
                    if 'encoding' in scan:
                        entry.update(encoding=scan['encoding'],original_sha256=scan['original_sha256'])
                    entry['duplicate'] = self._duplicate(scan['sha256']) if not entry['book'] else None
            result['entries'] = entries
            return result

    def start(self, paths, encoding='auto'):
        encoding = txt_source.validate_encoding(encoding)
        if not isinstance(paths,list) or not 1 <= len(paths) <= 128 or any(not isinstance(p,str) for p in paths):
            raise ValueError('請一次選擇 1 至 128 份 EPUB 或 TXT')
        items = list(dict.fromkeys(Path(p).absolute() for p in paths))
        if any(p.suffix.lower() not in ('.epub','.txt') for p in items):
            raise ValueError('請選擇 EPUB 或 TXT 檔案')
        batch = uid()
        with self.operations,self.store.lock,self.store.db:
            if self.workers:
                raise ValueError('請等待目前掃描，或先取消該批次')
            self.store.db.execute("INSERT INTO workshop_import_batches VALUES(?,'scanning',?)",(batch,time.time()))
            entries = [(uid(),batch,i,str(path),path.name) for i,path in enumerate(items)]
            self.store.db.executemany(
                "INSERT INTO workshop_import_entries(id,batch,ordinal,path,filename,stage) VALUES(?,?,?,?,?,'queued')",
                entries)
            self.store.db.executemany(
                'INSERT INTO workshop_text_encodings VALUES(?,?)',
                ((row[0],encoding) for row in entries if Path(row[4]).suffix.lower()=='.txt'))
            self._begin(batch)
        return self.get(batch)

    def _begin(self, batch):
        cancel = threading.Event()
        self.workers[batch] = cancel
        threading.Thread(target=self._scan, args=(batch,cancel), daemon=True).start()

    def _scan(self, batch, cancel):
        try:
            with self.store.lock:
                entries = self.store.rows("""SELECT e.id,e.path,c.encoding FROM workshop_import_entries e
                    LEFT JOIN workshop_text_encodings c ON e.id=c.entry WHERE e.batch=? AND e.stage='queued' ORDER BY e.ordinal""",(batch,))
            for entry in entries:
                ident = entry['id']
                if cancel.is_set():
                    break
                path = Path(entry['path'])
                copy = self._copy(ident)
                temporary = copy.with_suffix('.epub.pending')
                original_text = self._staged_text(ident)
                raw_temporary = original_text.with_suffix('.txt.pending')

                def progress(done,total):
                    if done != total and done%8:
                        return
                    with self.store.lock,self.store.db:
                        self.store.db.execute("UPDATE workshop_import_entries SET stage='scanning',done=?,total=? WHERE id=?",(done,total,ident))

                try:
                    with self.store.lock,self.store.db:
                        self.store.db.execute("UPDATE workshop_import_entries SET stage='scanning',error=NULL WHERE id=?",(ident,))
                    if path.suffix.lower()=='.txt':
                        if not original_text.exists():
                            raw_temporary.write_bytes(txt_source.load_path(path))
                            raw_temporary.replace(original_text)
                        title = re.sub(r'[\x00-\x1f]+',' ',path.stem).strip()[:270] or '未命名純文字'
                        source=manuscript.build(manuscript.filename(copy),txt_source.load_path(original_text),
                            title=title,encoding=entry['encoding'] or 'auto',progress=progress,cancelled=cancel.is_set)
                    else:
                        data=series_source.load_path(path)
                        source=manuscript.build(manuscript.filename(copy),data,progress=progress,cancelled=cancel.is_set)
                        temporary.write_bytes(data)
                        temporary.replace(copy)
                    if cancel.is_set():
                        break
                    with self.store.lock,self.store.db:
                        self.store.db.execute("UPDATE workshop_import_entries SET stage='ready',scan=?,error=NULL WHERE id=?",(dumps(source),ident))
                except Exception as error:
                    copy.unlink(missing_ok=True)
                    manuscript.filename(copy).unlink(missing_ok=True)
                    message = error_message(error)
                    with self.store.lock,self.store.db:
                        self.store.db.execute("UPDATE workshop_import_entries SET stage='failed',error=? WHERE id=?",(message,ident))
                finally:
                    temporary.unlink(missing_ok=True)
                    raw_temporary.unlink(missing_ok=True)
        finally:
            with self.operations,self.store.lock,self.store.db:
                self.workers.pop(batch,None)
                if cancel.is_set():
                    self._cancel_batch(batch)
                else:
                    self.store.db.execute("UPDATE workshop_import_batches SET stage='ready' WHERE id=?",(batch,))

    def _cancel_batch(self, batch):
        for row in self.store.rows("SELECT id FROM workshop_import_entries WHERE batch=? AND stage NOT IN ('published','source')",(batch,)):
            self._copy(row['id']).unlink(missing_ok=True)
            manuscript.filename(self._copy(row['id'])).unlink(missing_ok=True)
            self._staged_text(row['id']).unlink(missing_ok=True)
        self.store.db.execute("UPDATE workshop_import_entries SET stage='cancelled',scan=NULL,error=NULL WHERE batch=? AND stage NOT IN ('published','source')",(batch,))
        self.store.db.execute("UPDATE workshop_import_batches SET stage='cancelled' WHERE id=?",(batch,))

    def cancel(self, batch):
        with self.operations,self.store.lock,self.store.db:
            value = self._batch(batch)
            if value['stage'] == 'publishing':
                raise Conflict('請等待已開始的發布完成')
            if batch in self.workers:
                self.workers[batch].set()
                self.store.db.execute("UPDATE workshop_import_batches SET stage='cancelling' WHERE id=?",(batch,))
            elif value['stage'] != 'cancelled':
                self._cancel_batch(batch)
        return self.get(batch)

    def retry(self, batch, entry=None, encoding=None):
        with self.operations,self.store.lock,self.store.db:
            if self._batch(batch)['stage'] != 'ready' or self.workers:
                raise Conflict('目前無法重試掃描')
            row = self._entry(batch,entry) if entry is not None else None
            if encoding is not None:
                txt_source.validate_encoding(encoding)
                if not row or Path(row['filename']).suffix.lower()!='.txt' or row['stage'] not in ('failed','ready'):
                    raise ValueError('請選擇已掃描或掃描失敗的 TXT 來重試編碼')
                self.store.db.execute('INSERT INTO workshop_text_encodings VALUES(?,?) ON CONFLICT(entry) DO UPDATE SET encoding=excluded.encoding',(entry,encoding))
                self.store.db.execute("UPDATE workshop_import_entries SET stage='failed' WHERE id=?",(entry,))
            result = self.store.db.execute(
                "UPDATE workshop_import_entries SET stage='queued',scan=NULL,error=NULL,done=0,total=0 WHERE batch=? AND stage='failed' AND (? IS NULL OR id=?)",
                (batch,entry,entry))
            if not result.rowcount:
                raise ValueError('沒有要重試的掃描項目')
            self.store.db.execute("UPDATE workshop_import_batches SET stage='scanning' WHERE id=?",(batch,))
            self._begin(batch)
        return self.get(batch)

    def entry(self, batch, entry):
        with self.store.lock:
            row = self._entry(batch,entry)
            if not row['scan']:
                raise ValueError('這一卷還沒有掃描結果')
            source = json.loads(row['scan'])
            return {'id':entry,'filename':row['filename'],'scan':public_scan(source),'settings':layout_settings(source,{})}

    def _entry_source(self, batch, entry):
        with self.store.lock:
            row = self._entry(batch,entry)
            if not row['scan'] or row['stage'] != 'ready':
                raise ValueError('這一卷尚無可整理的暫存來源')
            source=json.loads(row['scan'])
            return (self._staged_text(entry) if source.get('manuscript') and source['source_format']=='txt' else self._copy(entry)),source

    def _book_source(self, book):
        identifier(book,'工作專案')
        row = self.store.db.execute('SELECT scan,filename FROM workshop_sources WHERE book=?',(book,)).fetchone()
        if not row:
            raise ValueError('這個專案沒有整理資料')
        source=json.loads(row['scan'])
        path=manuscript.original_path(self.store,book,source) if source.get('manuscript') else self.store.path/(book+'.epub')
        return path,source,row['filename']

    def _current(self, book):
        row = self.store.db.execute('SELECT version,settings FROM workshop_layouts WHERE book=? ORDER BY version DESC LIMIT 1',(book,)).fetchone()
        return row['version'],{'hidden_paragraphs':{},**json.loads(row['settings'])}

    def _source_for(self, book=None, batch=None, entry=None):
        if book is not None:
            with self.store.lock:
                path,source,_ = self._book_source(book)
                return path,source
        return self._entry_source(batch,entry)

    def image(self, occurrence, *, book=None,batch=None,entry=None):
        path,source = self._source_for(book,batch,entry)
        return self.image_from(path,source,occurrence)

    def image_from(self,path,source,occurrence):
        image = next((row for row in source['images'] if row['id'] == occurrence and not row['missing']), None)
        if not image:
            raise ValueError('找不到掃描中的插圖位置')
        import raster_limits
        raw=epub.image_resource(series_source.load_path(path),image['resource'])
        mime,_=raster_limits.inspect(raw,display=True)
        if not mime or epub.digest(raw) != image['sha256']:
            raise ValueError('這個圖檔無法安全顯示，詳細格式可在掃描結果查看')
        return {'data_url':'data:'+mime+';base64,'+base64.b64encode(raw).decode()}

    def paragraphs(self, section, offset=0, *, book=None,batch=None,entry=None):
        if offset < 0:
            raise ValueError('段落分頁無效')
        path,source = self._source_for(book,batch,entry)
        chapter = next((c for c in source['chapters'] if c['id'] == section), None)
        if not chapter:
            raise ValueError('找不到指定章節')
        _,rows = self._paragraphs(path,source,chapter['document'])
        end = min([c['node'] for c in source['chapters'] if c['document'] == chapter['document'] and c['node'] > chapter['node']], default=250001)
        rows = [row for row in rows if chapter['node'] <= row['node'] < end]
        return {'items':rows[offset:offset+40],'total':len(rows),'offset':offset,'document':chapter['document']}

    def _paragraphs(self,path,source,document):
        doc = next((d for d in source['documents'] if d['id'] == document and d['role'] != 'navigation'),None)
        if not doc:
            raise ValueError('找不到原文位置')
        origins={}
        if source.get('manuscript'):
            with manuscript.open_book(path,source) as db:
                body=manuscript.body_for(db,doc['path'])
                origins=manuscript.locations(db,document)
        else:
            with closing(epub.container(series_source.load_path(path),lazy=True)) as resources:
                _,body=series_source.content(resources,doc['path'])
        if series_source.body_hash(body)!=doc['sha256']:
            raise ValueError('正文位置已改變，請重新掃描來源')
        protected=set(doc.get('heading_nodes',[]))|{c['node'] for c in source['chapters'] if c['document']==document}
        cuts,_=formatter.plan_document(source,{'clean_spacing':True},body,doc['path'])
        def item_text(n,item):
            raw=series_source.text(item)
            clean=raw[slice(*cuts[n])] if n in cuts else raw
            return dict(text=raw.strip()[:420],raw_text=raw[:540],clean_text=clean[:540])
        rows=[{'node':n,**item_text(n,item),**origins.get(n,{}),
               'protection':'章節標題或定位' if n in protected else series_source.paragraph_exclusion(item)}
              for n,item in enumerate(body.iter()) if n and (n in origins or (not origins and epub.local(item) in series_source.BLOCKS
              and not any(epub.local(c) in series_source.BLOCKS for c in item.iterdescendants())))]
        return doc,[row for row in rows if row['text']]

    def _verify_positions(self,path,source,settings):
        targets = {}
        movements = [step for step in settings['images'].values() if step['placement'] in ('before','after')]
        excludes = settings.get('hidden_paragraphs',{})
        docs = set(excludes)|{step['document'] for step in movements}
        for document in docs:
            _,rows = self._paragraphs(path,source,document)
            targets[document] = {r['node']:r['protection'] for r in rows}
        for doc,positions in excludes.items():
            for node in positions:
                if node not in targets[doc] or targets[doc][node]:
                    raise ValueError('無法隱藏此段落。它可能包含章節定位、圖片、註腳或連結。')
        for step in settings['images'].values():
            if step['placement'] not in ('before','after'):
                continue
            if step['node'] not in targets[step['document']]:
                raise ValueError('找不到指定插圖位置。請重新確認目的段落。')

    def preview_entry(self, batch, entry, changes):
        path,source = self._entry_source(batch,entry)
        settings = layout_settings(source,changes)
        self._verify_positions(path,source,settings)
        return {'settings':settings,'preview':self._summary(path,source,settings)}

    def publish(self, batch, body):
        check_fields(body,('title','request_key','entries','series'))
        title = name(body.get('title'),'系列名稱')
        key = request_key(body)
        choices = body.get('entries')
        if not isinstance(choices,list) or not 1 <= len(choices) <= 128:
            raise ValueError('請選擇要發布的卷冊')
        series_id = body.get('series')
        if series_id is not None:
            identifier(series_id,'系列')
        seen, orders = set(),set()
        intent = json.dumps(body,sort_keys=True,ensure_ascii=False)
        with self.operations,self.store.lock,self.store.db:
            prior = self.store.db.execute('SELECT * FROM workshop_import_publications WHERE batch=? AND key=?',(batch,key)).fetchone()
            if prior and prior['intent'] != intent:
                raise Conflict('相同提交識別碼的設定已改變')
            stage = self._batch(batch)['stage']
            if stage != 'ready':
                raise Conflict('掃描或發布仍在進行')
            for item in choices:
                check_fields(item,('id','order','kind','duplicate',*LAYOUT_FIELDS))
                entry = self._entry(batch,item.get('id'))
                order = item.get('order')
                if entry['id'] in seen or type(order) is not int or not 1 <= order <= 10000 or order in orders:
                    raise ValueError('同批卷冊與順序需要各自唯一')
                if item.get('kind','main') not in ('main','extra') or item.get('duplicate','skip') not in ('skip','independent'):
                    raise ValueError('卷冊類型或重複處理方式無效')
                if entry['stage'] not in ('ready','published'):
                    raise ValueError('請先完成每一卷的掃描')
                seen.add(entry['id'])
                orders.add(order)
            if prior:
                series_id = prior['series']
            else:
                if not series_id and all(
                    row['book'] or (item.get('duplicate','skip') == 'skip' and self._duplicate(json.loads(row['scan'])['sha256']))
                    for item in choices for row in (self._entry(batch,item['id']),)
                ):
                    skipped = []
                    for item in choices:
                        row = self._entry(batch,item['id'])
                        duplicate = row['book'] or self._duplicate(json.loads(row['scan'])['sha256'])['id']
                        skipped.append({'id':row['id'],'status':'skipped','book':duplicate,'error':None,'filename':row['filename']})
                    return {'series':None,'entries':skipped}
                if series_id:
                    parent = self.store.db.execute('SELECT title FROM series WHERE id=?',(series_id,)).fetchone()
                    if not parent or title != parent['title']:
                        raise Conflict('目標系列不存在或名稱已改變')
                else:
                    series_id = uid()
                    self.store.db.execute('INSERT INTO series VALUES(?,?,?)',(series_id,title,time.time()))
                self.store.db.execute('INSERT INTO workshop_import_publications VALUES(?,?,?,?,?)',(batch,key,series_id,intent,time.time()))
            self.store.db.execute("UPDATE workshop_import_batches SET stage='publishing' WHERE id=?",(batch,))
        try:
            for item in choices:
                entry_id = item['id']
                with self.store.lock:
                    result = self.store.db.execute('SELECT status FROM workshop_import_results WHERE batch=? AND key=? AND entry=?',(batch,key,entry_id)).fetchone()
                    if result and result['status'] in ('published','skipped'):
                        continue
                    row = self._entry(batch,entry_id)
                    source = json.loads(row['scan'])
                try:
                    settings = layout_settings(source,{k:v for k,v in item.items() if k in LAYOUT_FIELDS})
                    self._verify_positions(self._copy(entry_id),source,settings)
                    self._publish_one(series_id,batch,key,row,source,settings,item)
                except Exception as error:
                    with self.store.lock,self.store.db:
                        self._save_result(batch,key,entry_id,'failed',None,error_message(error))
        finally:
            with self.operations,self.store.lock,self.store.db:
                self.store.db.execute("UPDATE workshop_import_batches SET stage='ready' WHERE id=?",(batch,))
        with self.store.lock:
            results = self.store.rows(
                '''SELECT r.entry AS id,r.status,r.book,r.error,e.filename FROM workshop_import_results r
                   JOIN workshop_import_entries e ON e.id=r.entry WHERE r.batch=? AND r.key=? ORDER BY e.ordinal''',(batch,key))
        return {'series':series_id,'entries':results}

    def _save_result(self,batch,key,entry,state,book,error=None):
        self.store.db.execute(
            '''INSERT INTO workshop_import_results VALUES(?,?,?,?,?,?) ON CONFLICT(batch,key,entry)
               DO UPDATE SET status=excluded.status,book=excluded.book,error=excluded.error''',
            (batch,key,entry,state,book,error))

    def _publish_one(self,series_id,batch,key,row,source,settings,item):
        entry = row['id']
        if row['book']:
            with self.store.lock,self.store.db:
                self._save_result(batch,key,entry,'skipped',row['book'])
            return
        with self.store.lock,self.store.db:
            duplicate = self._duplicate(source['sha256'])
            if duplicate and item.get('duplicate','skip') == 'skip':
                self._save_result(batch,key,entry,'skipped',duplicate['id'])
                return
            self._check_order(series_id,item['order'])
        book = entry
        if not source.get('manuscript'):
            raise Conflict('此掃描來自舊版，請重新選檔建立結構稿')
        is_text=source['source_format']=='txt'
        source_file=self._staged_text(entry) if is_text else self._copy(entry)
        def saved():
            self.store.db.execute("UPDATE workshop_import_entries SET stage='published',book=? WHERE id=?",(book,entry))
            self._save_result(batch,key,entry,'published',book)
        self.install_project(series_id,book,source_file,row['filename'],source,settings,item,saved)
        source_file.unlink(missing_ok=True)
        manuscript.filename(source_file).unlink(missing_ok=True)

    def install_project(self,series_id,book,source_file,filename,source,settings,item,on_commit):
        """Install the working snapshot and its ownership receipt in one SQLite transaction."""
        is_text=source['source_format']=='txt'
        original=manuscript.original_path(self.store,book,source)
        native=manuscript.filename(original)
        temporary=self.directory/(book+'.sqlite.pending')
        copy=self.directory/(book+'.raw.pending')
        native_copy=self.directory/(book+'.native.pending')
        installed=False
        renamed=False
        native_renamed=False
        try:
            shutil.copyfile(source_file,copy)
            if manuscript.checksum(copy)!=source['original_sha256']:
                raise ValueError('原檔快照校驗失敗，請重新選檔')
            shutil.copyfile(manuscript.filename(source_file),native_copy)
            if manuscript.checksum(native_copy)!=source['manuscript']['sha256']:
                raise ValueError('結構稿快照已變動')
            with closing(sqlite3.connect(temporary)) as staging:
                try:
                    staging.execute('CREATE TABLE staged(id TEXT,chapter INTEGER,ordinal INTEGER,data TEXT)')
                    def write(units):
                        staging.executemany('INSERT INTO staged VALUES(?,?,?,?)',((u['id'],u['chapter'],u['ordinal'],dumps(u)) for u in units))
                    with manuscript.open_book(source_file,source) as db:
                        parsed=manuscript.compile_units(db,book,source,settings,write)
                    with self.store.lock,self.store.db:
                        self._check_order(series_id,item['order'])
                        if original.exists() or native.exists():
                            raise Conflict('來源快照已存在，未覆寫')
                        copy.rename(original)
                        renamed = True
                        native_copy.rename(native)
                        native_renamed=True
                        self.store.db.execute('INSERT INTO books VALUES(?,?,?,?,?,?)',
                                              (book,source['title'],settings['language'],parsed['opf'],dumps(parsed['chapters']),time.time()))
                        rows = staging.execute('SELECT id,chapter,ordinal,data FROM staged')
                        while block := rows.fetchmany(500):
                            self.store.db.executemany('INSERT INTO units(id,book,chapter,ordinal,data) VALUES(?,?,?,?,?)',
                                                      ((r[0],book,r[1],r[2],r[3]) for r in block))
                        self.store.db.execute('INSERT INTO book_segmentation VALUES(?,?,1)',(book,'context'))
                        self.store.db.execute('INSERT INTO workshop_sources VALUES(?,?,?,?,?)',(book,source['sha256'],dumps(source),filename,time.time()))
                        self.store.db.execute('INSERT INTO workshop_layouts VALUES(?,?,?,?)',(book,1,dumps(settings),time.time()))
                        self.store.db.execute('INSERT INTO series_books VALUES(?,?,?,?,?)',(series_id,book,item['order'],item.get('kind','main'),time.time()))
                        on_commit()
                        event = {'book':book,'source_sha256':source['sha256'],'series':series_id}
                        if is_text:
                            event.update(source_format='txt',original_sha256=source['original_sha256'])
                        self.store.event('book.imported',event)
                    installed = True
                finally:
                    # The connection context handles transactions; Windows also needs the handle closed before cleanup.
                    staging.close()
        finally:
            temporary.unlink(missing_ok=True)
            copy.unlink(missing_ok=True)
            native_copy.unlink(missing_ok=True)
            if renamed and not installed:
                original.unlink(missing_ok=True)
            if native_renamed and not installed:
                native.unlink(missing_ok=True)

    def _check_order(self, series_id, order):
        if self.store.db.execute('SELECT 1 FROM series_books WHERE series=? AND volume_order=?',(series_id,order)).fetchone():
            raise Conflict('系列已有相同卷序，請指定其他位置')

    def series(self, series_id=None):
        with self.store.lock:
            if series_id is None:
                return self.store.rows(
                    '''SELECT s.id,s.title,s.created,COUNT(sb.book) AS volumes,
                       (SELECT COUNT(*) FROM current_series_sources c WHERE c.series=s.id) AS sources FROM series s
                       LEFT JOIN series_books sb ON sb.series=s.id GROUP BY s.id HAVING volumes>0 OR sources>0 ORDER BY s.created DESC''')
            rows = self.store.rows('SELECT id,title,created FROM series WHERE id=?',(identifier(series_id,'系列'),))
            if not rows:
                raise ValueError('找不到系列')
            result = rows[0]
            result['sources'] = self.store.db.execute('SELECT count(*) FROM current_series_sources WHERE series=?',(series_id,)).fetchone()[0]
            result['books'] = self.store.rows(
                '''SELECT b.id,b.title,b.language,sb.volume_order AS "order",sb.kind,
                          COUNT(u.id) AS total,SUM(CASE WHEN u.selected IS NOT NULL THEN 1 ELSE 0 END) AS done,
                          (SELECT e.id FROM editions e WHERE e.project=b.id AND e.state='ready' AND
                           json_extract(e.options,'$.kind')='source_layout' ORDER BY e.created DESC LIMIT 1) AS edition
                   FROM series_books sb JOIN books b ON b.id=sb.book LEFT JOIN units u ON u.book=b.id AND
                   u.id NOT IN (SELECT member FROM unit_groups) WHERE sb.series=? GROUP BY b.id ORDER BY sb.volume_order''',(series_id,))
            import volume_plan
            labels={r['book']:r for r in self.store.rows(
                '''SELECT w.book,w.volume,w.kind,w.edition FROM series_work_editions w
                   WHERE w.series=? AND w.revision=(SELECT MAX(v.revision) FROM series_work_editions v
                          WHERE v.series=w.series AND v.book=w.book)''',(series_id,))}
            for book in result['books']:
                # Keep the shelving order and the exported edition id independent.
                if book['id'] in labels:
                    label=labels[book['id']]
                    book.update(source_volume=label['volume'],source_kind=label['kind'],edition_name=label['edition'])
                book['volumes']=volume_plan.view(self.store,book['id'],include_signals=False)
            return result

    def _summary(self,path,source,settings,previous=None):
        result=summarize(source,settings)
        if source.get('manuscript'):
            with manuscript.open_book(path,source) as db:
                result['scope']=manuscript.difference(db,source,settings,previous)
                import source_coverage
                if source.get('source_format')!='txt':
                    import publication_links
                    with closing(epub.container(path.read_bytes(),lazy=True)) as assets:
                        result['coverage']=source_coverage.native(db,source,settings,None,assets).stats
                        result.update(publication_links.preview(db,assets,source,settings))
                else:
                    result['coverage']=source_coverage.native(db,source,settings,None).stats
        elif source.get('source_format')!='txt':
            import publication_links
            with closing(epub.container(path.read_bytes(),lazy=True)) as assets:
                result.update(publication_links.preview(None,assets,source,settings))
        return result

    def layout(self, book):
        with self.store.lock:
            _path,source,filename = self._book_source(book)
            version,settings = self._current(book)
            owner = self.store.db.execute('SELECT series FROM series_books WHERE book=?',(book,)).fetchone()
            return {'book':book,'series':owner['series'] if owner else None,'version':version,'filename':filename,
                    'scan':public_scan(source),'settings':settings,'preview':self._summary(_path,source,settings,settings)}

    def preview(self, book, body):
        check_fields(body, ('version',*LAYOUT_FIELDS))
        with self.store.lock:
            path,source,_filename = self._book_source(book)
            current,prior_settings = self._current(book)
            if body.get('version') != current or type(body.get('version')) is not int:
                raise Conflict('整理版已更新，請重新載入後再預覽')
        settings = layout_settings(source,{k:v for k,v in body.items() if k in LAYOUT_FIELDS})
        self._verify_positions(path,source,settings)
        return {'version':current,'settings':settings,'preview':self._summary(path,source,settings,prior_settings)}

    def publish_layout(self, book, body):
        result = self.preview(book,body)
        with self.store.lock,self.store.db:
            current,previous = self._current(book)
            if current != result['version']:
                raise Conflict('整理版已更新，請重新載入')
            if previous == result['settings']:
                return result
            path,source,_=self._book_source(book)
            if source.get('manuscript'):
                manuscript.refresh(self.store,book,path,source,previous,result['settings'])
            self.store.db.execute('INSERT INTO workshop_layouts VALUES(?,?,?,?)',(book,current+1,dumps(result['settings']),time.time()))
            appearance={'standard_indent','collapse_spaces','toc'}
            if all(previous.get(k)==result['settings'].get(k) for k in (previous.keys() | result['settings'].keys())-appearance):
                self.store.db.execute("""INSERT INTO layout_bindings VALUES(?,?,COALESCE(
                    (SELECT content_version FROM layout_bindings WHERE book=? AND version=?),?))""",
                    (book,current+1,book,current,current))
            self.store.event('layout.published',{'book':book,'version':current+1})
        return dict(result,version=current+1)

    def export(self, book, body):
        check_fields(body, ('version','request_key','title','acknowledge_links'))
        key = request_key(body)
        with self.store.lock:
            path,source,_ = self._book_source(book)
            version,settings = self._current(book)
            chosen = body.get('version')
            if type(chosen) is not int or chosen < 1:
                raise ValueError('請先發布本次整理')
            title = name(body.get('title', source['title']+' · 原文整理版'),'成品名稱')
            intent = dumps({'kind':'source_layout','version':chosen,'title':title})
            prior = self.store.db.execute('SELECT id,options FROM editions WHERE project=? AND request_key=?',(book,key)).fetchone()
            if prior:
                if prior['options'] != intent:
                    raise Conflict('相同匯出請求的設定已改變')
                edition = prior['id']
            else:
                if chosen != version:
                    raise Conflict('整理版已更新，請重新檢查匯出摘要')
                edition = None
                import series_art
                art_series,art_rows=series_art.working(self.store,book)
                supplements=series_art.supplement(self.store,art_series,art_rows)
        if not edition:
            ident = uid()
            if source.get('source_format')=='txt':
                raw_data = txt_source.load_path(self._original_text(book))
                if epub.digest(raw_data)!=source['original_sha256']:
                    raise ValueError('TXT 原檔快照校驗失敗，未建立成品')
            if source.get('manuscript'):
                data,audit=manuscript.render(path,source,settings,title,ident,
                    supplements=supplements)
            else:
                data,audit = standard_epub.export(series_source.load_path(path),source,settings,title,ident)
            lost=audit['unresolved_links']
            if lost and body.get('acknowledge_links') is not True:
                raise ValueError(f"請檢查並確認 {len(lost)} 個無法保留的原書連結。{lost[0]['path']} → {lost[0]['href']}")
            manifest = {'source_sha256':source.get('original_sha256',source['sha256']),'terms':[],'source_title':source['title'],'language':settings['language'],'missing':len(lost),
                        'unresolved_links':lost,'preserved_notes':audit['preserved_notes'],
                        'layout_version':version,'layout_audit':audit,'layout_summary':summarize(source,settings)}
            if source.get('manuscript'):
                manifest.update(manuscript_sha256=source['manuscript']['sha256'])
            if source.get('source_format')=='txt':
                manifest.update(source_format='txt',original_sha256=source['original_sha256'])
            with self.store.lock,self.store.db:
                current,_ = self._current(book)
                prior = self.store.db.execute('SELECT id,options FROM editions WHERE project=? AND request_key=?',(book,key)).fetchone()
                if prior:
                    if prior['options'] != intent:
                        raise Conflict('相同匯出請求的設定已改變')
                    edition = prior['id']
                else:
                    if current != version or series_art.working(self.store,book)[1]!=art_rows:
                        raise Conflict('整理版在匯出時更新，請重新檢查匯出摘要')
                    manifest['artwork']=art_rows
                    edition = ident
                    self.store.db.execute('INSERT INTO editions VALUES(?,?,?,?,?,?,?,?,?,NULL)',
                                          (edition,book,key,intent,title,time.time(),'creating',epub.digest(data),dumps(manifest)))
                    self.store.db.execute('INSERT INTO edition_payloads VALUES(?,?)',(edition,data))
        editions.finish(self.store,edition)
        return editions.get(self.store,edition)

    def edition_text(self, ident):
        with self.store.lock:
            row = editions.row(self.store,ident)
            manifest = json.loads(row['manifest'])
            if manifest.get('source_format')!='txt':
                raise ValueError('這份閱讀成品沒有 TXT 整理副本')
            saved = editions.file_bytes(self.store,ident)
        raw = txt_source.extract(saved)
        return {'data':base64.b64encode(raw).decode('ascii'),'sha256':epub.digest(raw),
                'source_sha256':manifest['original_sha256'],'protected_root':str(self.store.path.resolve())}
