"""TWBook v1. Immutable SQLite manuscript, with publication overlays in workshop_layouts.

The source file is evidence (and, for EPUB, the asset vault). Text, section
boundaries, positions and inline marks are read from the manuscript after import.
"""
from collections import defaultdict
from contextlib import closing, contextmanager
import codecs
import hashlib
import json
import re
import sqlite3
import zlib

from lxml import etree as ET

import epub
import formatter
import language_signals
import segmentation
import source_coverage
import series_source as source
import txt_source
from series_source import stable
from store import Conflict, dumps

VERSION = 1
TAGS = source_coverage.TAGS
SCHEMA = """
PRAGMA user_version=1;
CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE documents(id TEXT PRIMARY KEY,path TEXT UNIQUE NOT NULL,tree BLOB NOT NULL);
CREATE TABLE source_ranges(document TEXT PRIMARY KEY,ranges BLOB NOT NULL);
CREATE TABLE sections(id TEXT PRIMARY KEY,document TEXT,ordinal INTEGER,title TEXT,role TEXT,volume TEXT);
CREATE TABLE blocks(id TEXT PRIMARY KEY,document TEXT,section TEXT,node INTEGER,kind TEXT,
                    text TEXT,text_hash TEXT,origin TEXT,UNIQUE(document,node));
CREATE INDEX blocks_section ON blocks(section,node);
CREATE TABLE block_languages(block TEXT PRIMARY KEY, signals TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE illustrations(id TEXT PRIMARY KEY,document TEXT,node INTEGER,resource TEXT,hash TEXT);
"""


def filename(path):
    return path.with_suffix('.twbook')


def checksum(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def _lines(raw, meta):
    """The byte range includes the physical line ending, never the BOM."""
    codec = meta['encoding']
    if codec=='utf-16':
        codec = 'utf-16-le' if raw.startswith(codecs.BOM_UTF16_LE) else 'utf-16-be'
        pos = 2
    else:
        pos = 3 if meta['bom'] else 0
    original = raw[pos:].decode(codec)
    for number,match in enumerate(re.finditer(r'[^\r\n]*(?:\r\n|\r|\n|$)', original),1):
        line = match[0]
        if not line:
            break
        ending = '\r\n' if line.endswith('\r\n') else line[-1] if line[-1] in '\r\n' else ''
        value = line[:-len(ending)] if ending else line
        for start in range(0,max(len(value),1),txt_source.MAX_BLOCK):
            chunk = value[start:start+txt_source.MAX_BLOCK]
            last = start+len(chunk)==len(value)
            piece = chunk + (ending if last else '')
            end = pos+len(piece.encode(codec))
            if raw[pos:end].decode(codec)!=piece:
                raise ValueError('TXT 原文位元位置無法核對，請轉存 UTF-8 再匯入')
            yield number,start,chunk+('\n' if last and ending else ''),pos,end
            pos = end
    if pos!=len(raw):
        raise ValueError('TXT 行尾位置不完整')


def scan_text(raw, title, encoding, progress, cancelled, capture):
    value,meta = txt_source.decode(raw,encoding)
    fingerprint = epub.digest(value.encode())
    spine, toc = [], []
    active = None
    for number,start,line,begin,end in _lines(raw,meta):
        if cancelled and number%256==0 and cancelled():
            raise ValueError('掃描已取消')
        heading = txt_source.heading(line) if start==0 else None
        if heading or not spine:
            if len(spine)>=txt_source.MAX_DOCUMENTS:
                raise ValueError('TXT 章節過多，請分卷匯入')
            path = f'text/{len(spine)+1:05}'
            label = heading or '未分章'
            volume = txt_source.VOLUME.match(label)
            group = volume[1] if volume else None
            link = {'href':path,'path':path,'fragment':'','origin':'txt','depth':0}
            if group and active!=group:
                toc.append(dict(link,label=group))
            active = group
            toc.append(dict(link,label=label,depth=int(bool(group))))
            spine.append(dict(path=path,display=label,properties=[],linear=True,lines=[],volume=group))
        spine[-1]['lines'].append(('h1' if heading else 'p',line,
            {'line':number,'column_cp':start,'bytes':[begin,end]}))

    def load(item):
        # In-memory node builder only. No EPUB, OPF, temporary XML or ZIP round trip.
        root = ET.Element('document')
        body = ET.SubElement(root,'body')
        item['locations'] = {}
        index = 1
        for tag,line,loc in item.pop('lines'):
            node = ET.SubElement(body,tag,style='white-space: pre-wrap')
            txt_source._plain_node(node,line)
            item['locations'][index] = loc
            index += 1+len(node)
        return root,body

    scan = source.scan_content(fingerprint,title,spine,toc,load,progress,cancelled,capture,True)
    scan.update(meta,source_format='txt')
    return scan


def _pack(body):
    # Flat, ordered tree. Indexes survive comments, empty lines and repeated text.
    rows,indices = [],{}
    for node in body.iter():
        indices[node]=len(rows)
        rows.append([indices.get(node.getparent()),node.tag if isinstance(node.tag,str) else None,
                     dict(node.attrib),node.text,node.tail])
    return zlib.compress(dumps(rows).encode(),3)


def _unpack(data):
    nodes=[]
    for parent,tag,attrs,text,tail in json.loads(zlib.decompress(data)):
        if tag is None:
            node=ET.Comment('')   # inert placeholder keeps source indices stable
        else:
            node=ET.Element(tag,attrib=attrs)
            node.text=text
        node.tail=tail
        if parent is not None:
            nodes[parent].append(node)
        nodes.append(node)
    return nodes[0]


def _kind(tag,text,section):
    if tag in source.HEADINGS:
        return 'heading'
    if not text.strip():
        return 'blank'
    if segmentation.SCENE.fullmatch(text.strip()):
        return 'scene'
    if section['role'] in ('contents','publication'):
        return section['role']
    return 'caption' if tag=='figcaption' else 'paragraph'


def build(target, raw, *, title=None, encoding='auto', progress=None, cancelled=None):
    """Build once into a private pending file, then atomically install it."""
    temp=target.with_suffix('.twbook.pending')
    temp.unlink(missing_ok=True)
    original=epub.digest(raw)
    inspector=formatter.Inspector(title is not None)
    total=0
    try:
        with closing(sqlite3.connect(temp)) as db,db:
            db.executescript(SCHEMA)
            ledger=source_coverage.Ledger(db)

            def capture(doc,item,body,sections):
                nonlocal total
                path=item['path']
                if 'coverage_nodes' not in item:
                    # TXT retains the original byte / line anchors, including long lines.
                    ledger.prepare(doc,item,body,False)
                db.execute('INSERT INTO documents VALUES(?,?,?)',(doc,path,_pack(body)))
                tree=body.getroottree()
                anchors=item.pop('source_anchors',{})
                section_index=0
                records=[]
                for index,node in enumerate(body.iter()):
                    while section_index+1<len(sections) and sections[section_index+1]['node']<=index:
                        section_index+=1
                    section=sections[section_index]
                    tag=epub.local(node)
                    if index not in item['coverage_nodes']:
                        continue
                    text=source.text(node)
                    loc=item['locations'][index] if 'locations' in item else source_coverage.block_origin(
                        anchors,node,path,tree.getpath(node))
                    loc['cp']=[0,len(text)]
                    if index in item['coverage_origins']:
                        loc['source_start']=item['coverage_origins'][index]
                    records.append((stable(doc,index,'block'),doc,section['id'],index,
                                    _kind(tag,text,section),text,epub.digest(text.encode()),dumps(loc)))
                    if len(records)+total>250000:
                        raise ValueError('原文區塊超過 250,000 上限')
                inspector.observe(doc,path,body,records,sections)
                total+=len(records)
                db.executemany('INSERT INTO blocks VALUES(?,?,?,?,?,?,?,?)',records)
                db.executemany('INSERT INTO block_languages VALUES(?,?)',
                    ((r[0],dumps(language_signals.measure(r[5]))) for r in records if r[4]!='blank'))

            if title is not None:
                scan=scan_text(raw,title,encoding,progress,cancelled,capture)
            else:
                scan=source.scan(raw,progress,cancelled,capture=capture,prepare=ledger.prepare)
                scan.update(source_format='epub',original_sha256=original)
            groups=defaultdict(list)
            for entry in scan['toc']:
                if entry.get('section'):
                    groups[entry['section']].append(entry)
            parents=[]
            for i,section in enumerate(scan['chapters']):
                for item in groups[section['id']]:
                    parents=parents[:item['depth']]
                    parents.append(item['label'])
                parent=parents[:-1] if groups[section['id']] else []
                section['parents']=parent
                db.execute('INSERT INTO sections VALUES(?,?,?,?,?,?)',
                           (section['id'],section['document'],i,section['title'],section['role'],dumps(parent)))
            db.executemany('INSERT INTO illustrations VALUES(?,?,?,?,?)',
                ((o['id'],o['document'],o['node'],o['resource'],o.get('sha256')) for o in scan['images']))
            scan['coverage']=ledger.summary
            scan['formatter']=inspector.finish(scan)
            scan['manuscript']={'format':'TWBook','version':VERSION,'blocks':total,
                                'groups':len({tuple(s['parents']) for s in scan['chapters'] if s['parents']})}
            db.executemany('INSERT INTO metadata VALUES(?,?)',[('source',original),('scan',dumps(scan))])
        scan['manuscript']['sha256']=checksum(temp)
        temp.replace(target)
        return scan
    finally:
        temp.unlink(missing_ok=True)


@contextmanager
def open_book(path,scan):
    file=filename(path)
    if not file.is_file() or checksum(file)!=scan['manuscript']['sha256']:
        raise ValueError('結構稿遺失或校驗失敗，請重新匯入原檔')
    with closing(sqlite3.connect(file.as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row
        if db.execute('PRAGMA user_version').fetchone()[0]!=VERSION or db.execute(
                "SELECT value FROM metadata WHERE key='source'").fetchone()[0]!=scan['original_sha256']:
            raise ValueError('結構稿版本或原檔指紋不符')
        yield db


def body_for(db,path):
    row=db.execute('SELECT tree FROM documents WHERE path=?',(path,)).fetchone()
    if not row:
        raise ValueError('結構稿缺少原文文件')
    return _unpack(row[0])


def locations(db,doc):
    return {r['node']:{'block_id':r['id'],'kind':r['kind'],'origin':json.loads(r['origin'])}
            for r in db.execute('SELECT * FROM blocks WHERE document=?',(doc,))}


def scope(scan,settings):
    return formatter.effective(scan,settings)


def difference(db,scan,settings,previous=None):
    hidden,excluded=scope(scan,settings)
    old,old_excluded=scope(scan,previous) if previous else (set(),{})
    counts={'included':0,'excluded':0,'removed':0,'restored':0}
    for doc,node in db.execute("SELECT document,node FROM blocks WHERE kind!='blank'"):
        before=doc not in old and node not in old_excluded.get(doc,())
        after=doc not in hidden and node not in excluded.get(doc,())
        counts['included' if after else 'excluded']+=1
        if before!=after:
            counts['restored' if after else 'removed']+=1
    return counts


def compile_units(db,book,scan,settings,write,grouping='context',progress=None,cancel=None):
    """Only visible blocks form work units. Never group across section boundaries."""
    if grouping not in ('context','source'):
        raise ValueError('未知的翻譯分段方式')
    hidden,excluded=scope(scan,settings)
    # The optional table is absent in pre-0.24.1 immutable TWBooks.
    stored=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='block_languages'").fetchone()
    query=('''SELECT b.*,l.signals FROM blocks b LEFT JOIN block_languages l ON l.block=b.id
              WHERE b.section=? ORDER BY b.node''' if stored else
           'SELECT *,NULL AS signals FROM blocks WHERE section=? ORDER BY node')
    chapters=[]
    ordinal=raw=0
    by_id={c['id']:c for c in scan['chapters']}
    txt=scan['source_format']=='txt'
    for number,doc in enumerate(scan['documents']):
        if cancel and cancel():
            raise ValueError('匯入已取消')
        if progress:
            progress({'stage':'parsing','done':number,'total':len(scan['documents']),'raw_units':raw})
        if doc['id'] in hidden or not doc['sections']:
            continue
        body=body_for(db,doc['path'])
        nodes=list(body.iter())
        if source.body_hash(body)!=doc['sha256']:
            raise ValueError('結構稿正文驗證失敗')
        cuts,spacers=formatter.plan_document(scan,settings,body,doc['path'])
        for sid in doc['sections']:
            c=by_id[sid]
            edit=settings['chapters'].get(sid,{})
            chapter=len(chapters)
            chapters.append(dict(id=chapter,path=c['path'],title=edit.get('title',c['title']),
                language=edit.get('language',c['language']),source_section=sid,role=c['role'],
                parents=c['parents'],source_format=scan['source_format']))
            parts=[]
            previous=None
            blanks=0
            signals=[]
            for row in db.execute(query,(sid,)):
                index=row['node']
                if index in spacers or index in excluded.get(doc['id'],()):
                    continue
                if row['kind']=='blank':
                    blanks+=1
                    continue
                node=nodes[index]
                if source.text(node)!=row['text']:
                    raise ValueError('段落與來源定位不一致')
                formatter.apply_cut(node,cuts.get(index))
                key=stable(book,row['id'])
                text,mapping=epub.tokenize(node,key,protect_fallback='coverage' in scan)
                visible=segmentation.plain(text)
                if not visible.strip():
                    continue
                signal=json.loads(row['signals']) if row['signals'] and visible==row['text'] else None
                if not signal or signal.get('version')!=language_signals.VERSION:
                    signal=language_signals.measure(visible)
                signals.append(signal)
                loc=json.loads(row['origin'])
                parent=node.getparent()
                part={'id':key,'block_id':row['id'],'origin':loc,'node':index,'kind':row['kind'],
                      'chapter':chapter,'resource':doc['path'],'xpath':loc.get('working_xpath',loc.get('xpath',f'line:{index}')),
                      'tag':epub.local(node),'source_text':text,'source_sha256':epub.digest(text.encode()),
                      'mapping':mapping,'ordinal':raw,'parent_xpath':body.getroottree().getpath(parent),
                      'gap_before':bool(blanks),'hard_break_before':previous is not None and
                      previous.getparent() is parent and previous.getnext() is not node and not blanks}
                if index in cuts:
                    part['source_slice']=list(cuts[index])
                if txt:
                    # Only real remaining blank lines contribute a semantic gap.
                    if spacers:
                        part['hard_break_before']=False
                    part['blank_lines_before']=blanks
                parts.append(part)
                previous=node
                blanks=0
                raw+=1
            if parts:
                chapters[-1]['route_scan']=language_signals.combine(signals)
            groups=segmentation.group_units(parts) if grouping=='context' else parts
            for u in groups:
                if u.get('parts'):
                    u['id']=stable(book,'group',*[p['block_id'] for p in u['parts']])
                u['ordinal']=ordinal
                ordinal+=1
            write(groups)
    return dict(title=scan['title'],opf=scan['opf'],chapters=chapters,raw_count=raw,group_count=ordinal)


def current(store,book):
    row=store.db.execute('''SELECT s.scan,l.settings,l.version FROM workshop_sources s
        JOIN workshop_layouts l ON l.book=s.book WHERE s.book=? ORDER BY l.version DESC LIMIT 1''',(book,)).fetchone()
    if not row:
        return None
    scan=json.loads(row[0])
    if scan.get('manuscript'):
        return scan,json.loads(row[1]),row[2]


def original_path(store,book,scan):
    return store.path/(book+'.'+scan['source_format'])


def refresh(store,book,path,scan,before,settings):
    """Apply a new view atomically. Keep every unchanged unit and revision intact."""
    info=scan.get('formatter',{})
    spacing=(bool(before.get('clean_spacing'))!=bool(settings.get('clean_spacing'))
             and bool(info.get('padding') or info.get('spacers')))
    structural=spacing or scope(scan,before)!=scope(scan,settings)
    if not structural and before['chapters']==settings['chapters'] and before['language']==settings['language']:
        return
    db=store.db
    if structural:
        for table in ('jobs','book_pipelines','chapter_reviews'):
            if db.execute('SELECT 1 FROM sqlite_master WHERE type="table" AND name=?',(table,)).fetchone():
                if db.execute('SELECT 1 FROM '+table+' WHERE book=? LIMIT 1',(book,)).fetchone():
                    raise Conflict('此書已有翻譯或審核紀錄。變更正文或排版清理前，請建立獨立整理專案；原工作與紀錄已保留。')
    old={r[0]:(r[1],r[2]) for r in db.execute(
        "SELECT id,chapter,json_extract(data,'$.source_text') FROM units WHERE book=?",(book,))}
    edited=set()
    mode=db.execute('SELECT mode FROM book_segmentation WHERE book=?',(book,)).fetchone()[0]
    added=[]
    positions=[]
    def accept(groups):
        for u in groups:
            uid=u['id']
            if uid not in old:
                added.append((uid,book,u['chapter'],u['ordinal'],dumps(u)))
            else:
                _,previous=old.pop(uid)
                if previous!=u['source_text']:
                    if not structural:
                        raise Conflict('整理原文已變動，請重新預覽。')
                    edited.add(uid)
                if structural:
                    positions.append((u['chapter'],u['ordinal'],dumps(u),uid))
    with open_book(path,scan) as native:
        parsed=compile_units(native,book,scan,settings,accept,mode)
    if not structural and (old or added):
        raise Conflict('工作範圍與結構稿不一致，請重新載入')
    for uid in set(old)|edited:
        if db.execute('''SELECT 1 FROM units WHERE id=? AND (selected IS NOT NULL OR locked OR version>0
                   OR EXISTS(SELECT 1 FROM revisions WHERE unit=units.id)
                   OR EXISTS(SELECT 1 FROM workspace_drafts WHERE unit=units.id)
                   OR EXISTS(SELECT 1 FROM draft_copies WHERE unit=units.id))''',(uid,)).fetchone():
            raise Conflict('變更範圍會影響已編輯或鎖定的區塊，請建立獨立整理專案。原稿仍保留。')
    db.executemany('DELETE FROM units WHERE id=?',((uid,) for uid in old))
    db.executemany('UPDATE units SET chapter=?,ordinal=?,data=? WHERE id=?',positions)
    db.executemany('INSERT INTO units(id,book,chapter,ordinal,data) VALUES(?,?,?,?,?)',added)
    if structural:
        # Ordinal overrides cannot follow a removed or renumbered section.
        db.execute("""UPDATE project_sessions SET data=json_remove(data,'$.language_overrides'),
                   version=version+1 WHERE book=? AND kind='setup'
                   AND json_type(data,'$.language_overrides') IS NOT NULL""",(book,))
        db.execute('DELETE FROM local_chapter_routes WHERE book=?',(book,))
    db.execute('UPDATE books SET chapters=?,language=? WHERE id=?',(dumps(parsed['chapters']),settings['language'],book))


def render(path,scan,settings,title,ident,translations=None,*,verify=None,supplements=(),joins=None):
    import standard_epub
    if checksum(path)!=scan['original_sha256']:
        raise ValueError('原檔快照校驗失敗，未建立成品')
    with open_book(path,scan) as db:
        assets=epub.container(path.read_bytes(),lazy=True) if scan['source_format']=='epub' else None
        try:
            if verify:
                verify(db,assets)
            return standard_epub._export(assets or {},scan,settings,title,ident,
                read_body=lambda name:body_for(db,name),translations=translations,supplements=supplements,joins=joins)
        finally:
            if assets is not None:
                assets.close()


def translated(store,book,info,units,selected,bilingual,draft,*,link_report=None,scope=None,joins=()):
    from store import uid
    scan,settings,_=info
    missing=[]
    targets=defaultdict(dict)
    output=dict(settings,language='zh-Hant',_original_language=settings['language'])
    def verify(db,assets):
        check=source_coverage.native(db,scan,settings,units,assets)
        check.guard(draft)
        missing.extend(check.missing())
        for unit in units:
            if unit['id'] in check.bad:
                continue
            value=selected.get(unit['id'])
            if value is None:
                missing.append(unit['id'])
                continue
            epub.validate_text(unit,value)
            for part,text in zip(unit.get('parts',[unit]),segmentation.split_parts(unit,value)):
                targets[part['resource']][part['node']]=(part,text,bilingual)
        if missing and not draft:
            raise epub.EpubError(f'還有 {len(missing)} 段未選稿；請完成或使用草稿匯出')
        output['_translated_only']=not missing and not bilingual
    import joined_publication, series_art
    series,placed=series_art.working(store,book)
    if scope:
        placed=scope.artwork(placed)
    data,audit=render(original_path(store,book,scan),scan,output,
                      scan['title'],uid(),targets,verify=verify,
                      supplements=series_art.supplement(store,series,placed),
                      joins=joined_publication.plan(units,joins))
    if placed and link_report is not None:
        link_report['artwork_revision']=series_art.fingerprint(placed)
    lost=audit['unresolved_links']
    if link_report is not None:
        link_report.update(publication_audit=audit['publication'],
                           unresolved_links=lost,preserved_notes=audit['preserved_notes'],
                           preserved_toc_labels=audit.get('preserved_toc_labels',[]))
    if lost and not draft:
        raise epub.EpubError(f"有 {len(lost)} 個連結無法保留，請先檢查匯出摘要。{lost[0]['path']} → {lost[0]['href']}")
    missing.extend(f'link:{i}' for i in range(len(lost)))
    if any(targets.values()):
        raise ValueError('有譯稿未寫回結構稿，未建立成品')
    return data,missing


def source_hash(store,book):
    with store.lock:
        info=current(store,book)
        if info:
            return info[0]['original_sha256']
        return checksum(store.path/(book+'.epub'))


def _working_xpath(part):
    loc=part['origin']
    return loc.get('working_xpath',loc.get('xpath'))


def removed_images(part,scan,settings):
    """Map an edited inline occurrence to its exact token, even for repeated images."""
    if not settings['images'] or 'xpath' not in part.get('origin',{}):
        return set()
    tokens=[t for t,markup in part['mapping'].items() if re.match(r'<(?:\w+:)?img\b',markup)]
    if not tokens:
        return set()
    occurrences=[img for img in scan['images'] if img['format']=='img' and
        img['path']==part['resource'] and img['xpath'].startswith(_working_xpath(part)+'/')]
    if len(tokens)!=len(occurrences):
        raise ValueError('無法核對行內圖片與原文位置')
    return {t for t,img in zip(tokens,occurrences) if img['id'] in settings['images']}


def reading_unit(info,unit):
    if not info or not info[1]['images']:
        return unit
    if unit.get('parts'):
        return dict(unit,parts=[reading_unit(info,p) for p in unit['parts']])
    removed=removed_images(unit,info[0],info[1])
    return dict(unit,mapping={t:'' if t in removed else v for t,v in unit['mapping'].items()}) if removed else unit


def illustrations(info,chapter,units):
    scan,settings,_=info
    by_node={}
    for unit in units:
        for part in unit.get('parts',[unit]):
            by_node[part['node']]=unit['id']
    sid=chapter['source_section']
    sections=[s for s in scan['chapters'] if s['path']==chapter['path']]
    start=next(s['node'] for s in sections if s['id']==sid)
    end=min((s['node'] for s in sections if s['node']>start),default=float('inf'))
    result=[]
    for img in scan['images']:
        if img['missing'] or img['document'] in settings['hidden_documents']:
            continue
        choice=settings['images'].get(img['id'],{})
        action=choice.get('placement','original')
        if action in ('hidden','appendix'):
            continue
        if action=='original':
            if img['section']!=sid:
                continue
            if img['format']=='img' and any(img['xpath'].startswith(_working_xpath(part)+'/')
                    for unit in units for part in unit.get('parts',[unit])):
                continue
            index=img['node']
            anchor=next((by_node[n] for n in sorted(by_node) if n>index),None)
            placement='before' if anchor or not units else 'after'
            anchor=anchor or (units[-1]['id'] if units else None)
        else:
            if choice['document']!=sections[0]['document'] or not start<=choice['node']<end:
                continue
            placement=action
            anchor=by_node.get(choice['node'])
        result.append(dict(resource=img['resource'],alt=img['alt'],anchor=anchor,placement=placement))
    return result

def single_book(path,data,book,language,grouping,write,progress=None,cancel=None):
    from series_workshop import layout_settings
    scan=build(filename(path),data,cancelled=cancel)
    settings=layout_settings(scan,{'language':language})
    with open_book(path,scan) as db:
        parsed=compile_units(db,book,scan,settings,write,grouping,progress,cancel)
    if not parsed['raw_count']:
        raise ValueError('找不到可翻譯文字，純圖片請使用系列整理')
    return parsed,scan,settings


def register_single(store,book,scan,settings,name):
    import time
    store.db.execute('INSERT INTO workshop_sources VALUES(?,?,?,?,?)',
                     (book,scan['sha256'],dumps(scan),name,time.time()))
    store.db.execute('INSERT INTO workshop_layouts VALUES(?,?,?,?)',(book,1,dumps(settings),time.time()))
