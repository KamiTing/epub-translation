"""Publish a selected body range through the normal TWBook working-copy path."""
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import time
import zlib

import manuscript
import series_source
import source_catalog as catalog
import source_coverage
from series_workshop import check_fields, layout_settings
from store import Conflict, dumps, uid


def _clip(db,doc,sections,chosen):
    """Preserve node ordinals in a shared XHTML, even when a boundary is inside a wrapper."""
    key = doc['id']
    body = manuscript.body_for(db,doc['path'])
    nodes = list(body.iter())
    starts = [sections[s]['node'] for s in doc['sections']]+[len(nodes)]
    kept = [i for i,sid in enumerate(doc['sections']) if sid in chosen]
    if not kept or kept!=list(range(kept[0],kept[-1]+1)):
        raise Conflict('同一頁的章節不連續，請分別建立正文工作')
    low,high = starts[kept[0]],starts[kept[-1]+1]
    visible = range(low,high)
    ancestors = set(nodes[low].iterancestors())
    old = dict(db.execute("SELECT node,text FROM blocks WHERE document=?",(key,)))
    for i,node in enumerate(nodes):
        if i in visible:
            continue
        # Keep structural ancestors, never their unselected text, attributes or URLs.
        node.text = node.tail = None
        node.attrib.clear()
        if i and node not in ancestors and isinstance(node.tag,str):
            node.tag = 'span'
    for i,value in old.items():
        if i in visible and series_source.text(nodes[i])!=value:
            raise Conflict('章節邊界落在同一段內，請重新選擇完整段落')
    doc['sha256'] = series_source.body_hash(body)
    doc['anchors'] = {k:v for k,v in doc['anchors'].items() if v in visible}
    doc['heading_nodes'] = [i for i in doc['heading_nodes'] if i in visible]
    doc['sections'] = [s for s in doc['sections'] if s in chosen]
    db.execute('UPDATE documents SET tree=? WHERE id=?',(manuscript._pack(body),key))
    row = db.execute('SELECT ranges FROM source_ranges WHERE document=?',(key,)).fetchone()
    ranges = json.loads(zlib.decompress(row[0]))
    if any(r[4]<0 and r[5] not in source_coverage.KEEP for r in ranges):
        raise Conflict('這頁有未定位的原文，請先核對來源再拆分')
    ranges = [r for r in ranges if r[4] in visible or r[5] in source_coverage.KEEP]
    db.execute('UPDATE source_ranges SET ranges=? WHERE document=?',
               (zlib.compress(dumps(ranges).encode()),key))
    return visible


def _restrict(path,record,area,scan,settings):
    selected = catalog.scope(record,area)
    chosen = {s['id'] for s in selected if not s['placeholder']}
    sections = {c['id']:c for c in scan['chapters']}
    partial = chosen!=set(sections)
    scan['language'] = area['language']
    if len(record['areas'])>1 or partial:
        label = '第 '+str(area['volume'])+' 卷' if area['kind']=='main' else '短篇 '+str(area['volume'])
        scan['title'] = scan['title'][:240]+' · '+label
    settings['language'] = area['language']
    if not partial:
        return
    docs = [d for d in scan['documents'] if chosen.intersection(d['sections'])]
    ids = {d['id'] for d in docs}
    scan['outside_project'] = [d['path'] for d in scan['documents'] if d['id'] not in ids]
    scan['chapters'] = [c for c in scan['chapters'] if c['id'] in chosen]
    scan['documents'] = docs
    scan['images'] = [i for i in scan['images'] if i['section'] in chosen]
    scan['notes'] = []
    visible = {}
    native = manuscript.filename(path)
    with closing(sqlite3.connect(native)) as db:
        db.row_factory=sqlite3.Row
        for doc in docs:
            if any(s not in chosen for s in doc['sections']):
                visible[doc['id']] = _clip(db,doc,sections,chosen)
        def included(doc,node):
            return doc in ids and (doc not in visible or node in visible[doc])
        scan['toc'] = [t for t in scan['toc'] if t.get('section') in chosen
                       and included(sections[t['section']]['document'],t.get('node'))]
        for ch in scan['chapters']:
            ch.update(samples=[],sample=[])
        for img in scan['images']:
            img.update(before='',after='')
        info = scan['formatter']
        info['samples'] = []
        groups = []
        for group in info['groups']:
            doc = group['document']
            if doc not in ids:
                continue
            if doc in visible:
                group['items'] = [i for i in group['items'] if included(doc,i['node'])]
                if not group['items']:
                    continue
            groups.append(group)
        info['groups'] = groups
        settings['keep_groups'] = [g for g in settings.get('keep_groups',[]) if g in {x['id'] for x in groups}]
        settings['chapters'] = {k:v for k,v in settings['chapters'].items() if k in chosen}
        settings['toc'] = {k:v for k,v in settings['toc'].items() if v in chosen and
                           k in {t['section_key'] for t in scan['toc']}}
        settings['images'] = {k:v for k,v in settings['images'].items() if k in {i['id'] for i in scan['images']}}
        if any('node' in op and not included(op['document'],op['node']) for op in settings['images'].values()):
            raise Conflict('插圖位置不在選取的正文內，請調整範圍')
        settings['hidden_documents'] = []
        settings['hidden_paragraphs'] = {k:[n for n in ns if included(k,n)]
                                          for k,ns in settings['hidden_paragraphs'].items() if k in ids}
        db.execute('CREATE TEMP TABLE selected(id TEXT PRIMARY KEY)')
        db.executemany('INSERT INTO selected VALUES(?)',((i,) for i in chosen))
        db.execute('DELETE FROM sections WHERE id NOT IN (SELECT id FROM selected)')
        db.execute('DELETE FROM blocks WHERE section NOT IN (SELECT id FROM selected)')
        db.execute('DELETE FROM block_languages WHERE block NOT IN (SELECT id FROM blocks)')
        db.execute('DELETE FROM documents WHERE id NOT IN (SELECT document FROM sections)')
        db.execute('DELETE FROM source_ranges WHERE document NOT IN (SELECT id FROM documents)')
        db.execute('DELETE FROM illustrations')
        db.executemany('INSERT INTO illustrations VALUES(?,?,?,?,?)',(
            (i['id'],i['document'],i['node'],i['resource'],i.get('sha256')) for i in scan['images']))
        scan['stats'].update(documents=len(docs),chapters=len(chosen),images=len(scan['images']))
        scan['manuscript']['blocks']=db.execute('SELECT COUNT(*) FROM blocks').fetchone()[0]
        copy=deepcopy(scan)
        copy['manuscript'].pop('sha256',None)
        db.execute("UPDATE metadata SET value=? WHERE key='scan'",(dumps(copy),))
        db.commit()
        db.execute('VACUUM')
    scan['manuscript']['sha256'] = manuscript.checksum(native)


def publish(workshop, series, data, key, intent):
    check_fields(data,('source','area','revision'))
    store = workshop.store
    record,area = catalog.pinned(store,series,data)
    if area['role']!='body':
        raise ValueError('只有翻譯正文可建立工作，對照本、原稿和圖源不列入翻譯進度')
    # Unrelated permission edits on a different range must not duplicate a work.
    previous = store.db.execute('''SELECT book FROM series_body_publications
           WHERE series=? AND source=? AND area=? LIMIT 1''',(series,record['source'],area['id'])).fetchone()
    if previous:
        return dict(series=series,book=previous[0],existing=True)
    path,scan,settings = catalog.files(store,record)
    if not path.is_file() or manuscript.checksum(path)!=scan['original_sha256']:
        raise Conflict('原檔快照已變更，請重新掃描')
    with manuscript.open_book(path,scan):
        pass
    book=uid()
    result=dict(series=series,book=book,existing=False)
    used = {r[0] for r in store.db.execute('SELECT volume_order FROM series_books WHERE series=?',(series,))}
    order=area['volume']
    if order in used:
        order=next((i for i in range(max(used)+1,10001) if i not in used),None)
        if order is None:
            order=next((i for i in range(1,10001) if i not in used),None)
    if not order:
        raise ValueError('此系列已無額外工作位置')
    def saved():
        if not store.db.execute('SELECT 1 FROM units WHERE book=? LIMIT 1',(book,)).fetchone():
            raise ValueError('所選範圍沒有可翻譯的正文')
        store.db.execute('INSERT INTO series_body_publications VALUES(?,?,?,?,?)',
                         (series,record['source'],record['revision'],area['id'],book))
        store.db.execute('INSERT INTO series_work_editions VALUES(?,?,?,?,?,?,?)',
                         (series,book,1,record['edition'],area['volume'],area['kind'],time.time()))
        catalog.remember(store,key,intent,result)
    # A work is an independent snapshot; later reference edits never rewrite it.
    with tempfile.TemporaryDirectory(dir=workshop.directory,prefix='body-') as folder:
        selected=Path(folder)/path.name
        shutil.copyfile(path,selected)
        shutil.copyfile(manuscript.filename(path),manuscript.filename(selected))
        _restrict(selected,record,area,scan,settings)
        settings=layout_settings(scan,settings)
        workshop.install_project(series,book,selected,record['filename'],scan,settings,
                                 dict(order=order,kind=area['kind']),saved)
    return result
