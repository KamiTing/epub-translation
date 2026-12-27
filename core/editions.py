"""Immutable reading editions. Rendering never queries live project revisions."""
import hashlib,json,os,time
import manuscript,publication_gate,volume_publication
import epub,reader
from store import uid,dumps,Conflict

def setup(db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS editions(id TEXT PRIMARY KEY,project TEXT,request_key TEXT NOT NULL,options TEXT NOT NULL,title TEXT NOT NULL,created REAL NOT NULL,state TEXT NOT NULL,sha256 TEXT,manifest TEXT NOT NULL,error TEXT,UNIQUE(project,request_key));
    CREATE TABLE IF NOT EXISTS edition_payloads(edition TEXT PRIMARY KEY REFERENCES editions(id),data BLOB NOT NULL);
    CREATE TABLE IF NOT EXISTS edition_units(edition TEXT REFERENCES editions(id),id TEXT,chapter INTEGER,ordinal INTEGER,data TEXT NOT NULL,PRIMARY KEY(edition,id));
    CREATE INDEX IF NOT EXISTS edition_chapters ON edition_units(edition,chapter,ordinal);
    CREATE TABLE IF NOT EXISTS edition_reading(edition TEXT PRIMARY KEY REFERENCES editions(id),data TEXT NOT NULL,version INTEGER NOT NULL DEFAULT 1);
    ''')

def path(store,id):
    # IDs come exclusively from the database, not client paths.
    if len(id)!=32 or any(c not in '0123456789abcdef' for c in id):raise ValueError('成品識別碼無效')
    return store.path/'editions'/(id+'.epub')

def row(store,id):
    r=store.db.execute('SELECT * FROM editions WHERE id=?',(id,)).fetchone()
    if not r:raise ValueError('閱讀成品不存在')
    return dict(r)

def finish(store,id):
    with store.lock:
        r=row(store,id)
        if r['state']=='ready':return
        payload=store.db.execute('SELECT data FROM edition_payloads WHERE edition=?',(id,)).fetchone()
        if not payload:raise ValueError('成品快照不存在，請建立新版本')
        data=bytes(payload['data'])
        if hashlib.sha256(data).hexdigest()!=r['sha256']:raise ValueError('成品快照校驗失敗')
        try:
            manifest=json.loads(r['manifest'])
            publication_gate.finish(manifest,data,r['sha256'])
            if manifest.get('layout_audit'):
                _finish_layout(store,id,data,manifest,r['sha256'])
                return
            parsed=epub.parse(data,'source',spine_only='manuscript_sha256' in manifest)
            manifest['chapters']=parsed['chapters']
            resources=epub.container(data,lazy=True);chapter_units={c['id']:[] for c in parsed['chapters']}
            joined=manifest.get('publication',{}).get('basis',{}).get('paragraph_joins') and not json.loads(r['options']).get('bilingual')
            for unit in parsed['units']:chapter_units[unit['chapter']].append(unit)
            manifest['illustrations']={str(c['id']):reader.standalone_images(data,c['path'],chapter_units[c['id']],resources) for c in parsed['chapters']}
            target=path(store,id);target.parent.mkdir(exist_ok=True);temporary=target.with_suffix('.pending')
            with temporary.open('wb') as f:f.write(data);f.flush();os.fsync(f.fileno())
            if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest()!=r['sha256']:raise Conflict('成品檔案已存在且內容不同，未覆寫')
            os.replace(temporary,target)
            with store.db:
                store.db.execute('DELETE FROM edition_units WHERE edition=?',(id,))
                for u in parsed['units']:
                    item={'id':u['id'],'chapter':u['chapter'],'ordinal':u['ordinal'],'tag':u.get('tag','p'),'source':reader.fragment(u,u['source_text']),'translation':None,'selected':None,'source_hash':u['source_sha256'],'version':0}
                    if joined:
                        import joined_publication
                        display=joined_publication.display(u)
                        if display is not None:
                            item['display']=display
                    store.db.execute('INSERT INTO edition_units VALUES(?,?,?,?,?)',(id,u['id'],u['chapter'],u['ordinal'],dumps(item)))
                store.db.execute("UPDATE editions SET state='ready',manifest=?,error=NULL WHERE id=?",(dumps(manifest),id))
                store.db.execute('DELETE FROM edition_payloads WHERE edition=?',(id,))
        except Exception as e:
            with store.db:store.db.execute("UPDATE editions SET state='failed',error=? WHERE id=?",(str(e)[:600],id))
            raise

def _finish_layout(store,ident,data,manifest,sha256):
    directory=path(store,ident).parent
    directory.mkdir(exist_ok=True)
    target=path(store,ident)
    temporary=target.with_suffix('.pending')
    audit=manifest['layout_audit']
    # The persisted paths follow the same order as the standard EPUB spine.
    # Some versions of JSON storage can reorder dictionary keys, so follow the actual spine.
    from series_source import package
    resources=epub.container(data,lazy=True)
    try:
        _opf,_metadata,_listing,spine=package(resources)
        chapter_map={item['path']:audit['chapters'][item['path']] for item in spine}
        chapter_paths=iter(chapter_map)
        image_paths={'EPUB/'+info['path'] for info in audit['illustrations'].values() if 'path' in info}
        images={}
        with store.db:
            store.db.execute('DELETE FROM edition_units WHERE edition=?',(ident,))
            chapter_index=0

            def write(units):
                nonlocal chapter_index
                chapter_path=next(chapter_paths)
                if chapter_path in image_paths:
                    images[str(chapter_index)]=reader.standalone_images(data,chapter_path,units,resources)
                chapter_index+=1
                for u in units:
                    item={'id':u['id'],'chapter':u['chapter'],'ordinal':u['ordinal'],'tag':u.get('tag','p'),
                          'source':reader.fragment(u,u['source_text']),'translation':None,'selected':None,
                          'source_hash':u['source_sha256'],'version':0}
                    if 'blank_lines_before' in u:
                        item['blank_lines_before']=u['blank_lines_before']
                    store.db.execute('INSERT INTO edition_units VALUES(?,?,?,?,?)',(ident,u['id'],u['chapter'],u['ordinal'],dumps(item)))

            parsed=epub.parse(data,'source',on_chapter=write,spine_only=True,chapter_map=chapter_map)
            parsed['resources'].close()
            manifest.update(chapters=parsed['chapters'],illustrations=images)
            with temporary.open('wb') as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest()!=sha256:
                raise Conflict('成品檔案已存在且內容不同，未覆寫')
            os.replace(temporary,target)
            store.db.execute("UPDATE editions SET state='ready',manifest=?,error=NULL WHERE id=?",(dumps(manifest),ident))
            store.db.execute('DELETE FROM edition_payloads WHERE edition=?',(ident,))
    finally:
        resources.close()
        temporary.unlink(missing_ok=True)

def preview(store,bid,volume=None):
    with store.lock:
        return _preview(store,bid,volume_publication.resolve(store,bid,volume))


def _preview(store,bid,scope):
    if (store.path / 'desktop-reading' / f'work-{bid}.reader-pending').is_file():
        raise Conflict('閱讀器還有未確認的修改，請先開啟試讀工作稿核對，再預覽匯出。')
    import review_state
    with store.lock:
        overview=review_state.projection(store,bid,recheck_links=True)
        draft_rows=store.rows('SELECT d.unit,d.version,u.chapter FROM workspace_drafts d JOIN units u ON u.id=d.unit WHERE u.book=? ORDER BY d.unit',(bid,))
        running=store.rows("SELECT id,state FROM book_pipelines WHERE book=? AND state IN ('running','pausing') ORDER BY id",(bid,))
        jobs=store.rows("SELECT id,state FROM jobs WHERE book=? AND state IN ('queued','running') ORDER BY id",(bid,))
        copies=store.rows('SELECT c.id,c.version,u.chapter FROM draft_copies c JOIN units u ON u.id=c.unit WHERE u.book=? ORDER BY c.id',(bid,))
        if scope:
            overview=scope.review(overview)
            draft_rows=[row for row in draft_rows if row['chapter'] in scope.chapters]
            copies=[row for row in copies if row['chapter'] in scope.chapters]
        for copy in copies:
            copy.pop('chapter')
        import source_coverage
        links={'unresolved_links':[],'preserved_notes':0}
        coverage=source_coverage.preview(store,bid,link_report=links,scope=scope)
        publication,fingerprint=publication_gate.plan(store,bid,overview,coverage,links,draft_rows,copies,running+jobs,scope)
        first_missing={}
        for row in store.db.execute('''SELECT chapter,id FROM units WHERE book=? AND selected IS NULL
                      AND id NOT IN (SELECT member FROM unit_groups) ORDER BY ordinal''',(bid,)):
            first_missing.setdefault(row[0],row[1])
        return {**links,'volumes':volume_publication.choices(store,bid),'volume':scope.selection['id'] if scope else None,'publication':publication,'revision':fingerprint,'coverage':coverage,'copies':len(copies),'missing':overview['missing'],'pending':overview['pending'],'drafts':draft_rows,'running':running+jobs,'chapters':[{'id':c['id'],'title':c['title'],'missing':c['missing'],'pending':c['pending'],'completeness':c.get('coverage'),'first_dependent':next(iter(c.get('dependent_units',[])),None),'first_missing':first_missing.get(c['id'])} for c in overview['chapters']]}


def verify_preview(current,body,draft):
    """Keep the legacy download route and the immutable edition gate in sync."""
    gate=current['publication']
    if body.get('preview_revision') is not None:
        if current['revision']!=body['preview_revision']:raise Conflict('稿件或品質狀態已變更，請重新檢查匯出摘要')
        if (gate['text_pending'] or current['drafts'] or current['copies'] or current['running']) and body.get('acknowledge_saved') is not True:raise ValueError('請確認以目前已保存版本匯出；草稿與待驗證項目會保留')
    checks=gate.get('completeness',{})
    if not draft and checks.get('blocked') and not gate['dependent']:
        raise ValueError('譯文有缺口、暫譯或必要判定未完成，請先查看缺譯或建立試閱草稿')
    if not draft and checks.get('unchecked') and not gate['dependent'] and (
            not body.get('preview_revision') or body.get('acknowledge_saved') is not True):
        warning='仍有語意未核對的選稿，請先檢視本次範圍並明確確認'
        if current.get('unresolved_links'):
            warning+='。另有連結無法保留，請先檢查匯出摘要'
        raise ValueError(warning)
    if gate['dependent']:
        if not draft:raise ValueError('仍有譯法等待身分或關係判定，請先確認受影響的段落或建立試閱草稿')
        if not body.get('preview_revision') or body.get('acknowledge_saved') is not True:
            raise ValueError('請確認試閱草稿將使用等待判定段落的目前選稿')


def create(store,bid,body):
    key=body.get('request_key')
    if not isinstance(key,str) or not 8<=len(key)<=100:raise ValueError('匯出請求識別碼無效')
    options={'bilingual':body.get('bilingual',False),'draft':body.get('draft',False)}
    if any(type(v) is not bool for v in options.values()):raise ValueError('匯出選項無效')
    title=body.get('title','').strip()
    if len(title)>300:raise ValueError('版本名稱過長')
    if body.get('volume') is not None:
        if not body.get('preview_revision'):
            raise ValueError('請先檢查本卷的匯出範圍')
        options['volume']=body['volume']
    intent=dumps(dict(options,title=title))
    with store.atomic_write():
        previous=store.db.execute('SELECT id,options FROM editions WHERE project=? AND request_key=?',(bid,key)).fetchone()
        if previous:
            if previous['options']!=intent:raise Conflict('相同匯出請求的設定不同，請重新確認')
            id=previous['id']
        else:
            book=store.db.execute('SELECT * FROM books WHERE id=?',(bid,)).fetchone()
            if not book:raise ValueError('工作專案不存在')
            scope=volume_publication.resolve(store,bid,options.get('volume'))
            current=_preview(store,bid,scope)
            verify_preview(current,body,options['draft'])
            # Freeze bytes and metadata under the same project lock. Retry uses these bytes.
            links={}
            data,missing=store.export(bid,options['bilingual'],options['draft'],link_report=links,scope=scope)
            if links.get('unresolved_links'):
                if body.get('acknowledge_saved') is not True or not body.get('preview_revision'):
                    raise ValueError('請先查看無法保留的連結，確認後才可建立試閱草稿')
                if current['unresolved_links']!=links['unresolved_links']:
                    raise Conflict('匯出連結與預覽不一致，請重新檢查')
            source_issues=sum(key.startswith('coverage:') for key in missing)
            if source_issues and body.get('acknowledge_saved') is not True:
                raise ValueError('請確認來源有待處理文字，試閱草稿可能保留原文')
            manifest={**links,'source_issues':source_issues,'source_sha256':manuscript.source_hash(store,bid),'terms':scope.terms(store,bid) if scope else store.terms(bid),'source_title':scope.info[0]['title'] if scope else book['title'],'language':book['language'],'missing':len(missing),'revisions':publication_gate.selected(store,bid,scope)}
            info=manuscript.current(store,bid)
            if info:
                manifest.update(manuscript_sha256=info[0]['manuscript']['sha256'],layout_version=info[2])
            import review_state
            overview=scope.review(review_state.projection(store,bid)) if scope else review_state.overview(store,bid)
            manifest['quality']={'pending':overview['pending'],'chapters':[{'id':c['id'],'missing':c['missing'],'workflow_complete':c['workflow_complete'],'human_verified':c['human_verified']} for c in overview['chapters']]}
            number=store.db.execute('SELECT COUNT(*) FROM editions WHERE project=?',(bid,)).fetchone()[0]+1
            manifest['edition_number']=number
            publication_gate.freeze(manifest,current,data,options['draft'])
            id=uid();title=title or manifest['source_title']+' · '+('試閱草稿' if options['draft'] else '閱讀版')+' '+str(number)
            store.db.execute('INSERT INTO editions VALUES(?,?,?,?,?,?,?,?,?,NULL)',(id,bid,key,intent,title,time.time(),'creating',hashlib.sha256(data).hexdigest(),dumps(manifest)))
            store.db.execute('INSERT INTO edition_payloads VALUES(?,?)',(id,data))
    finish(store,id)
    return get(store,id)

def get(store,id):
    with store.lock:
        r=row(store,id);manifest=json.loads(r.pop('manifest'));r['options']=json.loads(r['options'])
        r.update(chapters=manifest.get('chapters',[]),terms=manifest['terms'],missing=manifest['missing'],source_title=manifest['source_title'])
        r.update(unresolved_links=manifest.get('unresolved_links',[]),preserved_notes=manifest.get('preserved_notes',0),
                 preserved_toc_labels=manifest.get('preserved_toc_labels',[]))
        r.update(source_issues=manifest.get('source_issues',0),quality=manifest.get('quality'),edition_number=manifest.get('edition_number'),source_exists=bool(store.db.execute('SELECT 1 FROM books WHERE id=?',(r['project'],)).fetchone()))
        if manifest.get('publication'):
            r['publication']={k:v for k,v in manifest['publication'].items() if k not in ('asset_inventory','basis','coverage')}
        if 'layout_audit' in manifest:
            audit=manifest['layout_audit']
            r.update(layout_version=manifest['layout_version'],layout_summary=manifest['layout_summary'],
                     layout_diagnostics={key:audit.get(key,[]) for key in ('hidden_documents','hidden_paragraphs','unresolved_toc','unresolved_links')})
            if manifest.get('source_format')=='txt':
                r['source_format']='txt'
        return r

def list_editions(store):
    with store.lock:return store.rows('SELECT id,project,title,created,state,error,sha256 FROM editions ORDER BY created DESC')

def read(store,id,chapter=0,offset=0,anchor=None):
    if offset<0:raise ValueError('閱讀位置無效')
    with store.lock:
        r=row(store,id)
        if r['state']!='ready':raise ValueError('閱讀成品尚未建立完成')
        verify_file(store,id,r['sha256'])
        chapters=json.loads(r['manifest'])['chapters']
        if anchor:
            u=store.db.execute('SELECT chapter,ordinal FROM edition_units WHERE edition=? AND id=?',(id,anchor)).fetchone()
            if not u:raise ValueError('閱讀位置不屬於這份成品')
            chapter=u['chapter'];offset=store.db.execute('SELECT COUNT(*) FROM edition_units WHERE edition=? AND chapter=? AND ordinal<?',(id,chapter,u['ordinal'])).fetchone()[0]//40*40
        if chapter not in [c['id'] for c in chapters]:raise ValueError('章節不存在')
        total=store.db.execute('SELECT COUNT(*) FROM edition_units WHERE edition=? AND chapter=?',(id,chapter)).fetchone()[0]
        offset=min(offset,max(0,(total-1)//40*40))
        items=[json.loads(x['data']) for x in store.rows('SELECT data FROM edition_units WHERE edition=? AND chapter=? ORDER BY ordinal LIMIT 40 OFFSET ?',(id,chapter,offset))]
        manifest=json.loads(r['manifest'])
        if 'illustrations' in manifest:
            illustrations=manifest['illustrations'].get(str(chapter),[])
        else:
            # Older editions keep their bytes and stable reading IDs. Rebuild only
            # a bounded in-memory image index, mapping parsed units by ordinal.
            cache=getattr(store,'_legacy_edition_images',{});key=(id,r['sha256'])
            if key not in cache:
                data=file_bytes(store,id);parsed=epub.parse(data,'source',spine_only='manuscript_sha256' in manifest);resources=epub.container(data,lazy=True)
                ids={u['ordinal']:u['id'] for u in store.rows('SELECT ordinal,id FROM edition_units WHERE edition=?',(id,))}
                grouped={c['id']:[] for c in parsed['chapters']}
                for unit in parsed['units']:
                    if unit['ordinal'] in ids:unit['id']=ids[unit['ordinal']];grouped[unit['chapter']].append(unit)
                cache[key]={c['id']:reader.standalone_images(data,c['path'],grouped[c['id']],resources) for c in parsed['chapters']}
                if len(cache)>8:cache.pop(next(iter(cache)))
                store._legacy_edition_images=cache
            illustrations=cache[key].get(chapter,[])
        return {'chapter':chapter,'offset':offset,'total':total,'items':items,'illustrations':reader.image_window(illustrations,items,offset),'anchor':anchor}

def file_bytes(store,id):
    with store.lock:
        r=row(store,id)
        if r['state']!='ready':raise ValueError('閱讀成品尚未完成')
        try:data=path(store,id).read_bytes()
        except OSError:raise ValueError('成品檔案無法讀取；不會改讀工作稿') from None
        if hashlib.sha256(data).hexdigest()!=r['sha256']:raise ValueError('閱讀成品檔案已被修改，請重新確認')
        return data

def verify_file(store,id,expected):
    try:stat=path(store,id).stat()
    except OSError:raise ValueError('成品檔案遺失；不會改讀工作稿') from None
    signature=(stat.st_mtime_ns,stat.st_size,expected)
    cache=getattr(store,'_verified_editions',{})
    if cache.get(id)!=signature:
        file_bytes(store,id);cache[id]=signature;store._verified_editions=cache

def reading_state(store,id,body=None):
    from project_state import validate
    with store.lock,store.db:
        row(store,id)
        r=store.db.execute('SELECT data,version FROM edition_reading WHERE edition=?',(id,)).fetchone()
        old={'data':json.loads(r['data']),'version':r['version']} if r else {'data':{},'version':0}
        if old['data'] and not set(old['data'])-{'view','people','terms','size','vertical','bookmarks'}:old['data']={'prefs':old['data']}
        if body is None:return old
        if body.get('version')!=old['version']:raise Conflict('閱讀位置已更新')
        value=body.get('data')
        if isinstance(value,dict) and value and not set(value)-{'view','people','terms','size','vertical','bookmarks'}:value={'prefs':value}
        data=validate(value,'reader')
        store.db.execute('INSERT INTO edition_reading VALUES(?,?,?) ON CONFLICT(edition) DO UPDATE SET data=excluded.data,version=excluded.version',(id,data,old['version']+1))
        return {'data':json.loads(data),'version':old['version']+1}
