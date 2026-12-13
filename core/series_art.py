"""Cross-edition illustrations. Each occurrence has a reversible, versioned placement."""
import json
from pathlib import Path
import shutil
import tempfile
import time

import editions
import epub
import manuscript
import parallel_text as parallel
import series_source
import source_catalog as catalog
import source_projects
import source_visibility as visibility
from series_workshop import check_fields, identifier, layout_settings, name, summarize
from store import Conflict, dumps, uid


def setup(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS series_art(
        series TEXT NOT NULL REFERENCES series(id), id TEXT NOT NULL, revision INTEGER NOT NULL,
        destination TEXT NOT NULL, source TEXT NOT NULL, source_revision INTEGER NOT NULL,
        occurrence TEXT NOT NULL, data TEXT NOT NULL, created REAL NOT NULL,
        PRIMARY KEY(series,id,revision),
        FOREIGN KEY(series,source,source_revision) REFERENCES series_sources(series,source,revision)
    );
    CREATE INDEX IF NOT EXISTS artwork_lookup ON series_art(series,destination);
    CREATE VIEW IF NOT EXISTS current_series_art AS SELECT p.* FROM series_art p
        WHERE NOT EXISTS(SELECT 1 FROM series_art n WHERE n.series=p.series AND n.id=p.id
                         AND n.revision>p.revision);
    """)


def dest_id(target):
    return series_source.stable('destination',*parallel.anchor(target).values())


def _target(store,series,target):
    check_fields(target,visibility.WORK if isinstance(target,dict) and 'book' in target else visibility.REF)
    rows=parallel.readable(store,series,target)
    if 'book' in target:
        if not manuscript.current(store,target['book']):
            raise Conflict('請選擇具有結構稿的工作')
    else:
        _,area=catalog.pinned(store,series,target)
        if area['role']!='reference':
            raise Conflict('只能補圖至中文對照本或已建立的工作')
    return [row for row in rows if parallel.allowed(row)]


def _origin(store,series,origin):
    check_fields(origin,visibility.REF)
    r,a=catalog.pinned(store,series,origin)
    if a['role']!='images':
        raise Conflict('請指定圖片來源')
    path,scan,settings=catalog.files(store,r)
    if not path.is_file() or manuscript.checksum(path)!=scan['original_sha256']:
        raise Conflict('圖片來源檔案已變更')
    allowed={ch['id'] for ch in catalog.scope(r,a)}
    images=[i for i in scan['images'] if not i['missing'] and i['section'] in allowed
            and settings['images'].get(i['id'],{}).get('placement')!='hidden']
    return r,path,scan,images


def _context(store,series,record,path,scan,image):
    section=image['section']
    area=next((a for a in record['areas'] if a['role'] in visibility.TEXT_ROLES and a['read']
               and any(x['id']==section and parallel.allowed(x) for x in catalog.scope(record,a))),None)
    if not area:
        return None,[],[]
    ref=dict(source=record['source'],revision=record['revision'],area=area['id'],section=section)
    text=parallel.blocks(store,series,ref)
    with manuscript.open_book(path,scan) as db:
        indices=dict(db.execute('SELECT id,node FROM blocks WHERE section=?',(section,)))
        # A lone image wrapped in <p> is marked inline too. Only an ancestor
        # containing actual prose makes the boundary ambiguous.
        if image['inline']:
            for origin, in db.execute("SELECT origin FROM blocks WHERE section=? AND node<? AND text!=''",
                                      (section,image['node'])):
                parent=json.loads(origin).get('working_xpath')
                if parent and image.get('xpath','').startswith(parent+'/'):
                    ref=None
                    break
    before=[b for b in text if indices[b.block]<image['node']][-2:]
    after=[b for b in text if indices[b.block]>image['node']][:2]
    if (before and indices[before[-1].block]!=image.get('before_node') or
            after and indices[after[0].block]!=image.get('after_node')):
        ref=None
    return ref,before,after


def _suggest(store,series,source,target,before,after):
    if not source or not before or not after:
        return None
    clues=[]
    rows=store.rows('''SELECT c.*,r.data AS rule_data FROM current_parallel_chapters c
        JOIN series_source_rules r ON r.series=c.series AND r.id=c.pair AND r.revision=c.pair_revision
        WHERE c.series=? AND r.active=1 AND (c.first_section=? OR c.second_section=?)
        AND NOT EXISTS(SELECT 1 FROM series_source_rules n WHERE n.series=r.series AND n.id=r.id
                       AND n.revision>r.revision)''',(series,source['section'],source['section']))
    for row in rows:
        info=json.loads(row['rule_data'])
        refs=[dict(parallel.anchor(info[k]),section=row[col]) for k,col in
              (('origin','first_section'),('target','second_section'))]
        if source not in refs:
            continue
        i=refs.index(source)
        if parallel.anchor(refs[1-i])!=target:
            continue
        pin=dict(id=row['id'],revision=row['revision'])
        try:
            doc=parallel.live(store,series,pin)
        except (ValueError,OSError):
            continue
        a,b=('left','right') if i==0 else ('right','left')
        pairs={g[a][0]:g[b][0] for g in doc['groups'] if len(g[a])==len(g[b])==1}
        neighbors=[before[-1].block,after[0].block]
        if any(key not in pairs for key in neighbors):
            continue
        other=doc['sides'][1-i]
        indexes={block.block:j for j,block in enumerate(other)}
        first,last=[indexes[pairs[key]] for key in neighbors]
        if first+1!=last:
            continue
        # Repeated sentences in either edition are never unique anchors.
        if any(sum(row.text.strip()==item.text.strip() for row in side)!=1
               for item,side in ((before[-1],doc['sides'][i]),(after[0],doc['sides'][i]),
                                 (other[first],other),(other[last],other))):
            continue
        clues.append(dict(placement='before',section=refs[1-i]['section'],block=other[last].block,
                          number=other[last].ordinal+1,alignment=pin))
    return clues[0] if len(clues)==1 else None


def _current(store,series,target,origin,occurrence):
    ident=series_source.stable(dest_id(target),*parallel.anchor(origin).values(),occurrence)
    row=store.db.execute('SELECT revision,data FROM current_series_art WHERE series=? AND id=?',
                         (series,ident)).fetchone()
    return ident,row['revision'] if row else 0,json.loads(row['data']) if row else {}


def _same_asset(store,series,record,target):
    if 'book' not in target:
        return catalog.pinned(store,series,target)[0]['asset']==record['asset']
    scan=manuscript.current(store,target['book'])[0]
    return scan['original_sha256']==catalog.files(store,record)[1]['original_sha256']


def preview(workshop,series,body):
    check_fields(body,('origin','target','index'))
    store=workshop.store
    with store.lock:
        origin,target=body.get('origin'),body.get('target')
        r,path,scan,images=_origin(store,series,origin)
        sections=_target(store,series,target)
        if _same_asset(store,series,r,target):
            raise Conflict('同一本書的原圖請在整理版移動，這裡只補入其他版本的圖片')
        index=catalog.number(body.get('index',0),'圖片序號',0,len(images)-1)
        image=images[index]
        ref,before,after=_context(store,series,r,path,scan,image)
        suggestion=_suggest(store,series,ref,target,before,after)
        pic=workshop.image_from(path,scan,image['id'])
        def summary(i):
            ident,version,current=_current(store,series,target,origin,i['id'])
            return dict(id=ident,occurrence=i['id'],section=i['section'],revision=version,
                        placement=current.get('placement','none'),anchor=dict(current['anchor'],number=current['operation'].get('number',1)) if current.get('anchor') else None,
                        previous=current.get('previous'),inline=i['inline'],cover=i.get('cover',False),
                        alt=i['alt'][:200],repeated=i.get('duplicates',1))
        placed=active(store,series,target)
        return dict(**pic,index=index,items=[summary(i) for i in images],sections=sections,
                    before=[b.text for b in before],after=[b.text for b in after],
                    suggestion=suggestion,visible_text=bool(before or after),
                    active=len(placed),placements=fingerprint(placed))


def _operation(store,series,target,placement,anchor):
    if placement in ('front','appendix','none','hidden'):
        if anchor is not None:
            raise ValueError('此位置無需段落')
        return dict(placement=placement)
    if placement not in ('before','after'):
        raise ValueError('請指定補圖位置')
    check_fields(anchor,('section','block'))
    rows=parallel.blocks(store,series,dict(target,section=anchor.get('section')))
    block=next((b for b in rows if b.block==anchor.get('block')),None)
    if not block:
        raise Conflict('找不到此版本的插圖位置')
    if 'book' in target:
        scan=manuscript.current(store,target['book'])[0]
        path=manuscript.original_path(store,target['book'],scan)
    else:
        path,scan,_=catalog.files(store,catalog.pinned(store,series,target)[0])
    with manuscript.open_book(path,scan) as db:
        pos=db.execute('SELECT document,node FROM blocks WHERE id=?',(block.block,)).fetchone()
    if not pos:
        raise Conflict('無法對回原書段落')
    return dict(placement=placement,document=pos[0],node=pos[1],number=block.ordinal+1)


def place(store,series,body):
    check_fields(body,('origin','target','occurrence','revision','placement','anchor'))
    origin,target=body.get('origin'),body.get('target')
    r,path,scan,images=_origin(store,series,origin)
    _target(store,series,target)
    if _same_asset(store,series,r,target):
        raise Conflict('請改用原書的整理版移動圖片')
    occurrence=identifier(body.get('occurrence'),'插圖位置')
    index=next((j for j,i in enumerate(images) if i['id']==occurrence),None)
    if index is None:
        raise Conflict('原圖不在指定範圍')
    ident,rev,old=_current(store,series,target,origin,occurrence)
    if rev!=catalog.number(body.get('revision'),'補圖版本',0,10**9):
        raise Conflict('該圖已被移動，請重新整理')
    placement,anchor=body.get('placement'),body.get('anchor')
    if placement=='restore':
        if old.get('placement')!='hidden' or not old.get('previous'):
            raise Conflict('沒有可還原的位置')
        placement,anchor=old['previous']['placement'],old['previous'].get('anchor')
    previous=None
    if placement=='hidden' and old.get('placement') not in ('none','hidden',None):
        previous=dict(placement=old['placement'],anchor=old.get('anchor'))
    if placement=='hidden' and old.get('placement')=='hidden':
        raise Conflict('此圖已暫藏')
    operation=_operation(store,series,target,placement,anchor)
    info=dict(origin=origin,target=target,placement=placement,anchor=anchor,previous=previous,
              operation=operation,order=index,sha256=images[index]['sha256'])
    store.db.execute('INSERT INTO series_art VALUES(?,?,?,?,?,?,?,?,?)',
                     (series,ident,rev+1,dest_id(target),r['source'],r['revision'],occurrence,dumps(info),time.time()))
    return dict(id=ident,revision=rev+1,placement=placement)


def active(store,series,target):
    result=[]
    for row in store.rows('''SELECT a.* FROM current_series_art a JOIN current_series_sources s
        ON a.series=s.series AND a.source=s.source AND a.source_revision=s.revision
        WHERE a.series=? AND a.destination=? AND s.enabled=1''',(series,dest_id(target))):
        data=json.loads(row['data'])
        if data['placement'] not in ('hidden','none') and data['target']==target:
            result.append(dict(data,id=row['id'],revision=row['revision'],occurrence=row['occurrence']))
    return sorted(result,key=lambda r:(r['origin']['source'],r['order'],r['id']))


def working(store,book):
    row=store.db.execute('SELECT series FROM series_books WHERE book=?',(book,)).fetchone()
    if not row or not store.db.execute('SELECT 1 FROM series_art WHERE series=? LIMIT 1',(row[0],)).fetchone():
        return None,[]
    return row[0],active(store,row[0],parallel.anchor(catalog.work(store,row[0],book)))


def supplement(store,series,rows):
    """Resolve from immutable snapshots, never paths or image bytes supplied by the UI."""
    result=[]
    total=0
    for key in dict.fromkeys(r['origin']['source'] for r in rows):
        subset=[r for r in rows if r['origin']['source']==key]
        record,_=catalog.pinned(store,series,subset[0]['origin'])
        path,scan,settings=catalog.files(store,record)
        raw=series_source.load_path(path)
        if epub.digest(raw)!=scan['original_sha256']:
            raise Conflict('補圖來源已變更，未建立成品')
        resources=epub.container(raw,lazy=True)
        try:
            index={i['id']:i for i in scan['images'] if not i['missing']}
            for row in subset:
                area=catalog.area_of(record,row['origin']['area'])
                img=index.get(row['occurrence'])
                if (not img or area['role']!='images' or img['sha256']!=row['sha256'] or
                        img['section'] not in {x['id'] for x in catalog.scope(record,area)} or
                        settings['images'].get(img['id'],{}).get('placement')=='hidden'):
                    raise Conflict('找不到已確認的來源插圖')
                blob=resources[img['resource']]
                total+=len(blob)
                if (not series_source.image_type(blob) or len(blob)>8*1024**2 or
                        total>128*1024**2 or epub.digest(blob)!=img['sha256']):
                    raise Conflict('補圖格式、容量或內容檢查未通過')
                result.append(dict(id=row['id'],document=None,alt=img['alt'],sha256=img['sha256'],
                                   resource=('supplement',row['id']),raw=blob,operation=row['operation']))
        finally:
            resources.close()
    return result


def for_work(store,book):
    series,rows=working(store,book)
    return supplement(store,series,rows)


def publish(workshop,series,body,key,intent):
    """An illustrated reference is a new immutable edition, not a translation job."""
    check_fields(body,('target','title','acknowledge_links','placements'))
    store=workshop.store
    target=body.get('target')
    _target(store,series,target)
    if 'book' in target:
        raise ValueError('請從工作區匯出這份工作')
    record,area=catalog.pinned(store,series,target)
    rows=active(store,series,target)
    if body.get('placements')!=fingerprint(rows):
        raise Conflict('補圖設定已變更，請核對後再建立成品')
    project=dest_id(target)
    previous=store.db.execute('SELECT id,options FROM editions WHERE project=? AND request_key=?',
                              (project,key)).fetchone()
    if previous:
        if json.loads(previous['options']).get('intent')!=intent:
            raise Conflict('同一建立請求不能改變成品設定')
        ident=previous['id']
    else:
        path,scan,settings=catalog.files(store,record)
        title=name(body.get('title'),'成品名稱')
        ident=uid()
        with tempfile.TemporaryDirectory(dir=workshop.directory,prefix='illustrated-') as folder:
            selected=Path(folder)/path.name
            shutil.copyfile(path,selected)
            shutil.copyfile(manuscript.filename(path),manuscript.filename(selected))
            with manuscript.open_book(selected,scan):
                pass
            source_projects._restrict(selected,record,area,scan,settings)
            settings=layout_settings(scan,settings)
            data,audit=manuscript.render(selected,scan,settings,title,ident,
                                        supplements=supplement(store,series,rows))
        lost=audit['unresolved_links']
        if lost and body.get('acknowledge_links') is not True:
            raise Conflict(f'有 {len(lost)} 個連結無法保留，請核對後明確同意再建立')
        options=dumps(dict(kind='source_layout',intent=intent))
        manifest=dict(source_sha256=scan['original_sha256'],terms=[],source_title=scan['title'],
                      language=area['language'],missing=len(lost),unresolved_links=lost,
                      preserved_notes=audit['preserved_notes'],layout_version=record['revision'],
                      layout_audit=audit,layout_summary=summarize(scan,settings),artwork=rows,
                      provenance=target,manuscript_sha256=scan['manuscript']['sha256'])
        with store.db:
            store.db.execute('INSERT INTO editions VALUES(?,?,?,?,?,?,?,?,?,NULL)',
                (ident,project,key,options,title,time.time(),'creating',epub.digest(data),dumps(manifest)))
            store.db.execute('INSERT INTO edition_payloads VALUES(?,?)',(ident,data))
    editions.finish(store,ident)
    result=dict(series=series,edition=ident,illustrations=len(rows))
    with store.db:
        catalog.remember(store,key,intent,result)
    return result


def fingerprint(rows):
    return series_source.stable(*(f"{r['id']}:{r['revision']}" for r in rows))
