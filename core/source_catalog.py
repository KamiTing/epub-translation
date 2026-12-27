"""Revisioned series sources. Only explicit body publication creates a book.

The original + TWBook live outside the job namespace. A source revision owns its
edition, section assignments and grants. Consumers must pin that exact revision.
"""
from collections import Counter
from contextlib import contextmanager, nullcontext
import json
import re
import shutil
import time
import unicodedata

import epub
import formatter
import manuscript
import series_source
import volume_plan
from store import Conflict, dumps, uid
from series_workshop import check_fields, identifier, name, layout_settings, default_group

ROLES = ('body', 'reference', 'original', 'images')
GRANTS = ('read', 'cite', 'send')
LANG = ('ja', 'zh-Hans', 'zh-Hant')
MAX_AREAS = 512


def setup(db):
    import parallel_text
    db.executescript("""
    CREATE TABLE IF NOT EXISTS series_assets(
      series TEXT NOT NULL REFERENCES series(id), asset TEXT NOT NULL UNIQUE REFERENCES workshop_import_entries(id),
      source TEXT NOT NULL, filename TEXT NOT NULL, scan TEXT NOT NULL, settings TEXT NOT NULL, sections TEXT NOT NULL,
      PRIMARY KEY(series,source,asset)
    );
    CREATE TABLE IF NOT EXISTS series_sources(
      series TEXT NOT NULL, source TEXT NOT NULL, revision INTEGER NOT NULL, asset TEXT NOT NULL,
      edition TEXT NOT NULL, enabled INTEGER NOT NULL, areas TEXT NOT NULL, created REAL NOT NULL,
      PRIMARY KEY(series,source,revision),
      FOREIGN KEY(series,source,asset) REFERENCES series_assets(series,source,asset)
    );
    CREATE VIEW IF NOT EXISTS current_series_sources AS
      SELECT s.* FROM series_sources s WHERE NOT EXISTS
        (SELECT 1 FROM series_sources n WHERE n.series=s.series AND n.source=s.source AND n.revision>s.revision);
    CREATE TABLE IF NOT EXISTS series_body_publications(
      series TEXT NOT NULL,source TEXT NOT NULL,revision INTEGER NOT NULL,area TEXT NOT NULL,book TEXT NOT NULL UNIQUE,
      PRIMARY KEY(series,source,revision,area),
      FOREIGN KEY(series,source,revision) REFERENCES series_sources(series,source,revision),
      FOREIGN KEY(series,book) REFERENCES series_books(series,book)
    );
    CREATE TABLE IF NOT EXISTS series_work_editions(
      series TEXT NOT NULL,book TEXT NOT NULL,revision INTEGER NOT NULL,
      edition TEXT NOT NULL,volume INTEGER NOT NULL,kind TEXT NOT NULL,created REAL NOT NULL,
      PRIMARY KEY(series,book,revision), FOREIGN KEY(series,book) REFERENCES series_books(series,book)
    );
    CREATE TABLE IF NOT EXISTS series_source_rules(
      series TEXT NOT NULL,id TEXT NOT NULL,revision INTEGER NOT NULL,source TEXT NOT NULL,
      source_revision INTEGER NOT NULL,kind TEXT NOT NULL,active INTEGER NOT NULL,
      book TEXT,other_source TEXT,other_revision INTEGER,data TEXT NOT NULL,created REAL NOT NULL,
      PRIMARY KEY(series,id,revision),
      FOREIGN KEY(series,source,source_revision) REFERENCES series_sources(series,source,revision),
      FOREIGN KEY(series,other_source,other_revision) REFERENCES series_sources(series,source,revision),
      FOREIGN KEY(series,book) REFERENCES series_books(series,book)
    );
    CREATE TABLE IF NOT EXISTS series_source_actions(
      id TEXT PRIMARY KEY, series TEXT NOT NULL REFERENCES series(id), intent TEXT NOT NULL, result TEXT NOT NULL
    );
    """)
    parallel_text.setup(db)
    import series_art
    series_art.setup(db)
    import series_memory
    series_memory.setup(db)
    import manual_reference
    manual_reference.setup(db)


def number(n, label, minimum=1, maximum=10000):
    if type(n) is not int or not minimum <= n <= maximum:
        raise ValueError(f'{label}須介於 {minimum} 與 {maximum} 之間')
    return n


def flag(value):
    if type(value) is not bool:
        raise ValueError('請明確指定是否允許')
    return value


def _volume(text):
    text = unicodedata.normalize('NFKC', text).replace('兩','二').replace('两','二')
    match = re.match(r'^(?:第\s*)?([0-9零〇一二三四五六七八九十百]+)\s*[巻卷捲]',text)
    if not match:
        return None
    value = match[1]
    if value.isascii():
        return int(value) if len(value)<=4 and int(value) else None
    digits = '零一二三四五六七八九'
    n = part = 0
    for c in value.replace('〇','零'):
        if c in digits:
            part = part*10+digits.index(c)
        elif c in '十百':
            n += (part or 1)*(10 if c=='十' else 100)
            part = 0
        else:
            return None
    return n+part if 0<n+part<=10000 else None


def _placeholder(ch):
    return bool(re.search(r'(?:插圖|插图|挿絵|イラスト)\s*$',ch['title']))


def section_index(path, scan, settings):
    """A small local directory. No body, samples, machine output or file paths."""
    hidden, omitted = formatter.effective(scan,settings)
    counts = Counter()
    with manuscript.open_book(path,scan) as db:
        for doc, section, node in db.execute("SELECT document,section,node FROM blocks WHERE kind!='blank'"):
            if doc not in hidden and node not in omitted.get(doc,()):
                counts[section] += 1
    images = Counter(i['section'] for i in scan['images'] if not i['missing'] and
                     i['document'] not in hidden and settings['images'].get(i['id'],{}).get('placement')!='hidden')
    items = []
    for ch in scan['chapters']:
        key = ch['id']
        if ch['document'] in hidden:
            continue
        label = next((v.strip() for v in ch.get('parents',()) if volume_plan.VOLUME.match(
            unicodedata.normalize('NFKC',v.strip()))),'')
        empty_image = _placeholder(ch) and not images[key] and counts[key]<=1
        edit = settings['chapters'].get(key,{})
        items.append(dict(id=key,title=edit.get('title',ch['title']),role=ch['role'],group=label,
                          language=edit.get('language',ch['language']),images=images[key],blocks=counts[key],
                          placeholder=empty_image))
    return items


def proposals(sections, filename, language):
    """Retain explicit volume labels and separate side-story groups, never infer a pairing."""
    _,order,kind = default_group(filename)
    groups = []
    labelled = any(s['group'] for s in sections)
    for s in sections:
        label = s['group']
        if labelled and not label and not groups and s['title']=='未分章':
            continue
        if not groups or groups[-1][0]!=label:
            groups.append([label,[]])
        groups[-1][1].append(s)
    areas = []
    counts = Counter()
    for label,rows in groups:
        side = bool(re.match(r'^(短篇|短編|外傳|外传|番外)',label))
        k = ('extra' if side else 'main') if label else kind
        counts[k] += 1
        n = _volume(label) or (counts[k] if label else max(1,order))
        lang = language if language in LANG else 'und'
        role = 'original' if lang=='ja' else 'reference'
        if not any(r['blocks'] and r['role']!='illustration' for r in rows) and any(r['images'] for r in rows):
            role = 'images'
        areas.append(dict(kind=k,volume=n,first=rows[0]['id'],last=rows[-1]['id'],role=role,
                          language=lang,trusted=False,read=False,cite=False,send=False))
    return areas


def interval(sections, first, last):
    index = {s['id']:i for i,s in enumerate(sections)}
    i,j = index.get(identifier(first,'起始章節')),index.get(identifier(last,'結束章節'))
    if i is None or j is None or i>j:
        raise ValueError('來源章節範圍不存在或順序相反')
    return sections[i:j+1]


def _areas(raw, sections, asset):
    if not isinstance(raw,list) or not 1<=len(raw)<=MAX_AREAS:
        raise ValueError(f'請指定 1 至 {MAX_AREAS} 個來源範圍')
    assigned = set()
    result = []
    for row in raw:
        check_fields(row,('role','kind','volume','first','last','language','trusted',*GRANTS))
        role,kind,lang = row.get('role'),row.get('kind'),row.get('language')
        volume = number(row.get('volume'),'卷次')
        if kind not in ('main','extra') or role not in ROLES:
            raise ValueError('來源用途或卷別無效')
        if (role=='reference' and lang not in ('zh-Hans','zh-Hant') or
                role=='original' and lang!='ja' or lang not in LANG+('und','mixed') or
                role=='body' and lang=='und'):
            raise ValueError('請核對來源用途及語言，中文對照本和日文原稿須分開指定')
        rows = interval(sections,row.get('first'),row.get('last'))
        for s in rows:
            # A text section can additionally supply illustrations, never two text roles.
            key = (s['id'],role=='images')
            if key in assigned:
                raise ValueError('來源範圍重疊，請拆開文字用途或圖片範圍')
            assigned.add(key)
        blocks = sum(s['blocks'] for s in rows if not s['placeholder'] and s['role'] not in ('illustration','contents','publication'))
        images = sum(s['images'] for s in rows)
        if role=='images' and not images:
            raise ValueError('這個範圍沒有可使用的圖片，空白插圖頁不能當作圖源')
        if role!='images' and not blocks:
            raise ValueError('這個範圍沒有可使用的正文，請檢查章節或改選圖片來源')
        grants = {key:flag(row.get(key,False)) for key in ('trusted',*GRANTS)}
        if role in ('body','images') and any(grants.values()):
            raise ValueError('正文工作及圖源不能藉此開啟參考文字權限')
        key = series_source.stable(asset,role,kind,volume,lang,rows[0]['id'],rows[-1]['id'])
        result.append(dict(id=key,role=role,kind=kind,volume=volume,language=lang,
                           first=rows[0]['id'],last=rows[-1]['id'],**grants))
    return result


def area_of(record, area):
    for item in record['areas']:
        if item['id']==area:
            return item
    raise Conflict('來源範圍已變更，請重新核對')


def scope(record, area):
    return interval(record['sections'],area['first'],area['last'])


def describe(record):
    """Compute the extraction preview without returning text, samples or authorizations for model calls."""
    areas = []
    for row in record['areas']:
        rows = scope(record,row)
        readable = record['enabled'] and row['read'] and row['role'] in ('reference','original')
        usable = [s for s in rows if s['blocks'] and not s['placeholder'] and
                  s['role'] not in ('illustration','contents','publication')]
        areas.append(dict(row,chapters=len(rows),first_title=rows[0]['title'],last_title=rows[-1]['title'],
                          images=sum(s['images'] for s in rows),placeholders=sum(s['placeholder'] for s in rows),
                          available=len(usable) if readable else 0,
                          blocks=sum(s['blocks'] for s in usable) if readable else 0))
    return {**record,'areas':areas}

def revision(store,series,source,expected=None,*,active=False):
    row = store.db.execute('''SELECT s.*, a.filename,a.sections FROM current_series_sources s
           JOIN series_assets a USING(series,source,asset) WHERE s.series=? AND s.source=?''',
           (identifier(series,'系列'),identifier(source,'來源'))).fetchone()
    if not row:
        raise Conflict('此系列沒有指定來源')
    if expected is not None and row['revision']!=number(expected,'來源修訂',1,10**9):
        raise Conflict('來源或權限已變更，請重新整理後核對')
    if active and not row['enabled']:
        raise Conflict('來源已停用')
    return dict(dict(row),areas=json.loads(row['areas']),enabled=bool(row['enabled']),sections=json.loads(row['sections']))


def pinned(store,series,ref):
    if not isinstance(ref,dict):
        raise ValueError('缺少來源範圍')
    source = revision(store,series,ref.get('source'),number(ref.get('revision'),'來源修訂',1,10**9),active=True)
    return source, area_of(source,ref.get('area'))


def asset_path(store,asset,scan):
    return store.path/'.series-sources'/(identifier(asset,'來源檔')+'.'+scan['source_format'])


def files(store,record):
    row = store.db.execute('SELECT scan,settings FROM series_assets WHERE series=? AND source=? AND asset=?',
                           (record['series'],record['source'],record['asset'])).fetchone()
    if not row:
        raise Conflict('找不到來源修訂')
    scan = json.loads(row['scan'])
    return asset_path(store,record['asset'],scan),scan,json.loads(row['settings'])


def work(store,series,book):
    row = store.db.execute('''SELECT sb.kind,sb.volume_order,b.title,b.language,b.chapters,
        (SELECT MAX(version) FROM workshop_layouts WHERE book=b.id) AS layout
        FROM books b JOIN series_books sb ON sb.book=b.id WHERE sb.series=? AND sb.book=?''',
        (identifier(series,'系列'),identifier(book,'作品'))).fetchone()
    if not row:
        raise Conflict('目標工作不屬於此系列')
    data = store.db.execute('SELECT * FROM series_work_editions WHERE series=? AND book=? ORDER BY revision DESC LIMIT 1',
                            (series,book)).fetchone()
    chapters = json.loads(row['chapters'])
    plan = volume_plan.view(store,book,chapters=chapters,include_signals=False)
    volumes = {i:(v['id'],v['title']) for v in plan for i in v['chapters']}
    positions = {n: pos for pos,n in enumerate(volumes, 1)}
    version = volume_plan.binding_version(store,book)
    layout = store.db.execute('SELECT content_version FROM layout_bindings WHERE book=? AND version=?',
                              (book,row['layout'])).fetchone()
    rev = data['revision'] if data else 0
    return dict(book=book,title=row['title'],language=row['language'],revision=rev,
                edition=data['edition'] if data else '未指定版本',
                volume=data['volume'] if data else row['volume_order'],kind=data['kind'] if data else row['kind'],
                version=series_source.stable(book,rev,layout[0] if layout else row['layout'],version),
                sections=[dict(id=volume_plan.anchor(c),number=c['id'],title=c['title'],contents_position=positions[c['id']],
                    volume_id=volumes[c['id']][0],volume_title=volumes[c['id']][1],
                    language=c.get('language') or row['language']) for c in chapters])


def edition(store,series,body):
    check_fields(body,('book','version','edition','volume','kind'))
    target = work(store,series,body.get('book'))
    if target['version']!=body.get('version'):
        raise Conflict('工作版本已變更，請重新整理')
    label = name(body.get('edition'),'版本名稱',80)
    volume = number(body.get('volume'),'卷次')
    kind = body.get('kind')
    if kind not in ('main','extra'):
        raise ValueError('卷別無效')
    if (label,volume,kind)!=(target['edition'],target['volume'],target['kind']):
        store.db.execute('INSERT INTO series_work_editions VALUES(?,?,?,?,?,?,?)',
            (series,target['book'],target['revision']+1,label,volume,kind,time.time()))
    return {'book':target['book']}


def _save(store,series,source,rev,asset,label,enabled,areas):
    store.db.execute('INSERT INTO series_sources VALUES(?,?,?,?,?,?,?,?)',
                     (series,source,rev,asset,label,int(enabled),dumps(areas),time.time()))
    store.event('source.revised',dict(series=series,source=source,revision=rev,enabled=enabled))
    return dict(series=series,source=source,revision=rev)


def _current(store,series,body):
    return revision(store,series,body.get('source'),number(body.get('revision'),'來源修訂',1,10**9))


def edit(store,series,body):
    check_fields(body,('source','revision','edition','areas'))
    old = _current(store,series,body)
    if not old['enabled']:
        raise Conflict('請先啟用來源')
    areas = _areas(body.get('areas'),old['sections'],old['asset'])
    label = name(body.get('edition'),'版本名稱',80)
    if label==old['edition'] and areas==old['areas']:
        return dict(series=series,source=old['source'],revision=old['revision'])
    prior = {a['id'] for a in old['areas']} if label==old['edition'] else set()
    if any(a['id'] not in prior and any(a[g] for g in ('trusted',*GRANTS)) for a in areas):
        raise ValueError('版本、用途或範圍已變動，請先保存新範圍再重新授權')
    return _save(store,series,old['source'],old['revision']+1,old['asset'],label,True,areas)


def toggle(store,series,body):
    check_fields(body,('source','revision','enabled'))
    old = _current(store,series,body)
    enabled = flag(body.get('enabled'))
    if old['enabled']==enabled:
        raise Conflict('來源狀態已更新，請重新整理')
    areas = [dict(a,read=False,cite=False,send=False,trusted=False) for a in old['areas']]
    return _save(store,series,old['source'],old['revision']+1,old['asset'],old['edition'],enabled,areas)


def stage(workshop,batch,entry,body):
    check_fields(body,('settings',))
    with workshop.operations, workshop.store.lock:
        path,scan = workshop._entry_source(batch,entry)
        filename = workshop._entry(batch,entry)['filename']
        if not scan.get('manuscript'):
            raise ValueError('舊掃描缺少 TWBook，請重新選檔')
        settings = layout_settings(scan,body.get('settings',{}))
        sections = section_index(path,scan,settings)
        return dict(filename=filename,asset=entry,sections=sections,language=settings['language'],
                    snapshot=scan['manuscript']['sha256'],source_format=scan['source_format'],
                    areas=proposals(sections,filename,settings['language']))


@contextmanager
def _install(path,original,scan):
    """Remove only the new, uncommitted copies on a failed registration."""
    original.parent.mkdir(exist_ok=True)
    installed = []
    try:
        for src,dest,expected in [(path,original,scan['original_sha256']),
                        (manuscript.filename(path),manuscript.filename(original),scan['manuscript']['sha256'])]:
            if dest.exists():
                # A process can stop after a copy and before the database commit.
                # Only a ready, unclaimed entry reaches here. Never overwrite
                # mismatched bytes or follow a link to another file.
                if not dest.is_symlink() and dest.is_file() and manuscript.checksum(dest)==expected:
                    continue
                raise Conflict('先前中斷的來源副本不完整，請重新選檔。原稿會保留。')
            with src.open('rb') as inp,dest.open('xb') as out:
                installed.append(dest)
                shutil.copyfileobj(inp,out)
            if manuscript.checksum(dest)!=expected:
                raise Conflict('來源快照已變更，請重新掃描')
        yield
    except BaseException:
        for dest in installed:
            dest.unlink(missing_ok=True)
        raise


def _add(workshop,series,body,key,intent):
    check_fields(body,('batch','entry','snapshot','edition','areas','title','source','revision','settings'))
    store = workshop.store
    batch,entry = body.get('batch'),body.get('entry')
    if workshop._batch(batch)['stage']!='ready':
        raise Conflict('來源尚未完成掃描')
    row = workshop._entry(batch,entry)
    path,scan = workshop._entry_source(batch,entry)
    if not scan.get('manuscript') or body.get('snapshot')!=scan['manuscript']['sha256']:
        raise Conflict('來源已重新掃描，請重新核對章節')
    settings = layout_settings(scan,body.get('settings',{}))
    workshop._verify_positions(path,scan,settings)
    sections = section_index(path,scan,settings)
    areas = _areas(body.get('areas'),sections,entry)
    label = name(body.get('edition'),'版本名稱',80)
    fresh = series=='new'
    if fresh:
        title = name(body.get('title'),'系列名稱')
        series = uid()
    old = _current(store,series,body) if 'source' in body or 'revision' in body else None
    if old and any(any(a[g] for g in ('trusted',*GRANTS)) for a in areas):
        raise ValueError('替換檔案須先保存，原有授權不會自動移轉')
    ident,rev = (old['source'],old['revision']+1) if old else (entry,1)
    duplicate = store.db.execute('''SELECT 1 FROM current_series_sources s JOIN series_assets a USING(series,source,asset)
        WHERE s.series=? AND s.source<>? AND s.edition=? AND json_extract(a.scan,'$.original_sha256')=?''',
        (series,ident,label,scan['original_sha256'])).fetchone()
    if duplicate:
        raise Conflict('同一版本已登錄此檔，請編輯原有範圍或另取版本名稱')
    if store.db.execute('SELECT 1 FROM series_assets WHERE asset=?',(entry,)).fetchone():
        raise Conflict('此掃描項目已登錄為來源，請重新整理')
    original = asset_path(store,entry,scan)
    with _install(path,original,scan),store.db:
        if fresh:
            store.db.execute('INSERT INTO series VALUES(?,?,?)',(series,title,time.time()))
        store.db.execute('INSERT INTO series_assets VALUES(?,?,?,?,?,?,?)',
                         (series,entry,ident,row['filename'],dumps(scan),dumps(settings),dumps(sections)))
        result = _save(store,series,ident,rev,entry,label,True,areas)
        store.db.execute("UPDATE workshop_import_entries SET stage='source',scan=NULL WHERE id=?",(entry,))
        remember(store,key,intent,result)
    # A committed action is safe to replay even if staging cleanup was interrupted.
    for f in (path,manuscript.filename(path)):
        try:
            f.unlink(missing_ok=True)
        except OSError:
            pass
    return result


def remember(store,key,intent,result):
    store.db.execute('INSERT INTO series_source_actions VALUES(?,?,?,?)',(key,result['series'],intent,dumps(result)))


def catalog(store,series):
    import source_visibility
    with store.lock:
        header = store.db.execute('SELECT title FROM series WHERE id=?',(identifier(series,'系列'),)).fetchone()
        if not header:
            raise ValueError('找不到系列')
        records = []
        for r in store.rows('SELECT source FROM current_series_sources WHERE series=? ORDER BY created DESC',(series,)):
            row = describe(revision(store,series,r['source']))
            row['history'] = store.rows('''SELECT s.revision,s.created,s.edition,s.enabled,a.filename,
                json_array_length(s.areas) AS ranges FROM series_sources s JOIN series_assets a USING(series,source,asset)
                WHERE series=? AND source=? ORDER BY revision DESC''',(series,r['source']))
            records.append(row)
        works = [work(store,series,x['book']) for x in store.rows(
            'SELECT book FROM series_books WHERE series=? ORDER BY volume_order',(series,))]
        publications = store.rows('SELECT * FROM series_body_publications WHERE series=?',(series,))
        rules = source_visibility.list_rules(store,series,records,works)
        import parallel_text
        bound={r[0] for r in store.db.execute(
            'SELECT rule FROM current_series_bindings WHERE series=? AND active=1',(series,))}
        for rule in rules:
            if rule['kind']=='pair' and rule['valid']:
                docs=parallel_text.summary(store,series,rule)
                rule.update(documents=len(docs),confirmed=sum(c['confirmed'] for c in docs),
                            conflicts=sum(c['conflicts'] for c in docs),alignments=docs)
            if rule['id'] in bound:
                rule['bound']=True
        extracted=store.db.execute('SELECT COUNT(*) FROM current_series_claims WHERE series=?',(series,)).fetchone()[0]
        counts=store.db.execute('''SELECT count(*),coalesce(sum(json_extract(a.pins,'$[0].remote')),0)
           FROM reference_receipts a JOIN requests r ON r.id=a.request
           WHERE a.series=? AND r.receipt IS NOT NULL''',(series,)).fetchone()
        return dict(series=series,title=header[0],sources=records,works=works,publications=publications,
                    rules=rules,actual=dict(extracted=extracted,sent=counts[1],cited=counts[0]))


def execute(workshop,series,payload):
    """One optimistic edit, including synchronous publication, with an idempotent receipt."""
    import source_visibility
    check_fields(payload,('request_key','action','data'))
    key = name(payload.get('request_key'),'提交識別碼',100)
    action,body = payload.get('action'),payload.get('data')
    if not isinstance(body,dict) or not isinstance(action,str):
        raise ValueError('請指定操作及內容')
    intent = epub.digest(json.dumps([series,action,body],sort_keys=True,ensure_ascii=False).encode())
    store = workshop.store
    # For alignment the receipt lookup, mutable grants, version, both sets
    # of occupied blocks and the receipt must see a single writer transaction.
    atomic=action in ('align','decide')
    with workshop.operations, store.lock, (store.atomic_write() if atomic else nullcontext()):
        prev = store.db.execute('SELECT * FROM series_source_actions WHERE id=?',(key,)).fetchone()
        if prev:
            if prev['intent']!=intent:
                raise Conflict('相同提交識別碼的設定已改變')
            return json.loads(prev['result'])
        if not (action=='add' and series=='new'):
            if not store.db.execute('SELECT 1 FROM series WHERE id=?',(identifier(series,'系列'),)).fetchone():
                raise Conflict('找不到指定系列')
        if action=='add':
            return _add(workshop,series,body,key,intent)
        if action=='publish':
            from source_projects import publish
            return publish(workshop,series,body,key,intent)
        import parallel_text,series_art,series_memory,reference_delivery
        if action=='illustrated':
            return series_art.publish(workshop,series,body,key,intent)
        handlers = dict(bind=reference_delivery.bind,unbind=reference_delivery.withdraw,
                        decide=series_memory.decide,place=series_art.place,align=parallel_text.save,edit=edit,enabled=toggle,edition=edition,pair=source_visibility.pair,
                        disclosure=source_visibility.disclose,withdraw=source_visibility.withdraw)
        if action not in handlers:
            raise ValueError('未知來源操作')
        with (nullcontext() if atomic else store.db):
            result = dict(handlers[action](store,series,body),series=series)
            if action=='decide' and 'batch' in body:
                result['id']=key
            remember(store,key,intent,result)
            return result


def image(workshop,series,body):
    check_fields(body,('source','revision','area','index'))
    with workshop.store.lock:
        r,a=pinned(workshop.store,series,body)
        if a['role']!='images':
            raise ValueError('請先指定圖片來源')
        path,scan,settings=files(workshop.store,r)
        allowed={c['id'] for c in scope(r,a)}
        images=[i for i in scan['images'] if not i['missing'] and i['section'] in allowed and
                settings['images'].get(i['id'],{}).get('placement')!='hidden']
        index=number(body.get('index'),'圖片位置',0,len(images)-1)
        selected=images[index]
        picture=workshop.image_from(path,scan,selected['id'])
        ch=next(ch for ch in r['sections'] if ch['id']==selected['section'])
        return dict(picture,total=len(images),occurrence=selected['id'],section=ch['id'],
                    title=ch['title'],inline=bool(selected['inline']))
