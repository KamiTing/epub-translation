"""從隔離副本的全章快照生成 EPUB 3。此層不簽發定案、不落檔或登錄成品。"""
from contextlib import closing, nullcontext
from dataclasses import asdict
from datetime import datetime, timezone
from io import BytesIO
import json
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED, ZIP_STORED

from lxml import etree as ET

import chapter_labels
import epub
from reader_history import HistoryConflict, _json, _snapshot
import reader_impact
from reader_publication import _alignment, _render_chapter, _resources
from reader_whole_resources import BookResources, verify_backlinks
import standard_epub as standard
from standard_epub import HTML


_CONTAINER = (b'<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
              b'<rootfiles><rootfile full-path="EPUB/package.opf" media-type="application/oebps-package+xml"/>'
              b'</rootfiles></container>')
_STYLE = (standard.LAYOUT_CSS + '''
p { white-space: pre-wrap; min-height: 1.75em; }
p.source { font-size: .93em; border-left: .12em solid; padding-left: .8em; }
img.standalone { display: block; margin: 1em auto; }
''').encode()


def _digest(value):
    return epub.digest(_json(value).encode())


def _check(h, book, chapters):
    """在呼叫端的同一筆交易內核對全章，不能只驗目前開啟的章節。"""
    if not chapters or any(not isinstance(c, dict) or type(c.get('index')) is not int
                           or not isinstance(c.get('title'), str) or not c['title'].strip()
                           or 'version' in c and type(c['version']) is not int for c in chapters):
        raise ValueError('請指定完整且有序的章節、章名及有效版次。')
    rows = h._db.execute('SELECT chapter,version FROM live WHERE book=? ORDER BY chapter',
                         (book,)).fetchall()
    if [c['index'] for c in chapters] != [r['chapter'] for r in rows]:
        raise HistoryConflict('整書章節缺漏、重複或順序已改變，請重新核對完整副本。')
    result = []
    labels = chapter_labels.captions((c['index'], c['title']) for c in chapters)
    for c, row in zip(chapters, rows, strict=True):
        index, version = row['chapter'], row['version']
        if c.get('version', version) != version:
            raise HistoryConflict(f'「{labels[index]}」已有新版，請重新預覽整書。')
        if h.recover(book, index):
            raise HistoryConflict(f'「{labels[index]}」仍有暫存，請先處理再預覽整書。')
        result.append(dict(index=index, title=c['title'], version=version))
    return result


def recheck(h, book, summary, resources=None):
    """正式登錄時，在 h._transaction(True) 內、公開成品前再核對。"""
    if summary['book'] != book:
        raise HistoryConflict('整書預覽所屬書籍不符。')
    _check(h, book, summary['chapters'])
    if _resources(resources)[1] != summary['source']:
        raise HistoryConflict('原書資源已變更，請重新預覽整書。')


def _freeze(h, book, chapters):
    docs, warnings, versions = [], [], []
    modified = 0
    with h._transaction():
        rows = _check(h, book, chapters)
        labels = chapter_labels.captions((c['index'], c['title']) for c in rows)
        for number, row in enumerate(rows, 1):
            index, version = row['index'], row['version']
            doc = h._load(book, index, version)
            if not doc.originals:
                raise ValueError(f'「{labels[index]}」沒有可核對的原段，已停止整書輸出。')
            receipt = json.loads(h._event(book, index, version)['receipt'])
            modified = max(modified, receipt['created'])
            state = h._impact(doc)
            plan = reader_impact.plan(doc, state)
            if any(item['status'] == 'missing' for item in plan['gaps']):
                warnings.append(f'「{labels[index]}」有刪除可能缺譯，請核對原文。')
            if plan['groups']:
                warnings.append(f'「{labels[index]}」有跨段改寫，請整組核對。')
            if any(item['status'] != 'reuse' for item in plan['checks']):
                warnings.append(f'「{labels[index]}」有舊判定待核對。')
            row.update(originals=len(doc.originals), paragraphs=len(doc.paragraphs),
                       textVersion=doc.text_version, layoutVersion=doc.layout_version,
                       output=f'chapter-{number:04}.xhtml')
            versions.append(_digest([[asdict(o) for o in doc.originals], _snapshot(doc), state]))
            docs.append(doc)
    return rows, docs, warnings, versions, datetime.fromtimestamp(modified, timezone.utc)


def _metadata(summary, book, modified):
    opf, dc = '{'+standard.OPF+'}', '{'+standard.DC+'}'
    package = ET.Element(opf+'package', nsmap={None: standard.OPF, 'dc': standard.DC},
                         attrib={'version': '3.0', 'unique-identifier': 'reader-id'})
    meta = ET.SubElement(package, opf+'metadata')
    ET.SubElement(meta, dc+'identifier', id='reader-id').text = 'urn:sha256:'+summary['token']
    mode = '雙語' if summary['bilingual'] else '單語'
    ET.SubElement(meta, dc+'title').text = f'{summary["title"]}（{mode}）'
    for creator in book.creators:
        ET.SubElement(meta, dc+'creator').text = creator
    ET.SubElement(meta, dc+'language').text = 'zh-Hant'
    stamp = ET.SubElement(meta, opf+'meta', property='dcterms:modified')
    stamp.text = modified.strftime('%Y-%m-%dT%H:%M:%SZ')
    manifest = ET.SubElement(package, opf+'manifest')
    spine = ET.SubElement(package, opf+'spine')
    if book.direction in ('rtl', 'ltr'):
        spine.set('page-progression-direction', book.direction)

    def item(ident, path, mime):
        return ET.SubElement(manifest, opf+'item', id=ident, href=path, attrib={'media-type': mime})

    item('nav', 'nav.xhtml', 'application/xhtml+xml').set('properties', 'nav')
    item('style', 'style.css', 'text/css')
    root, body = standard.xhtml('目錄', 'zh-Hant')
    nav = ET.SubElement(body, HTML+'nav', attrib={'{'+standard.EPUB_NS+'}type': 'toc'})
    ET.SubElement(nav, HTML+'h1').text = '目錄'
    listing = ET.SubElement(nav, HTML+'ol')
    for number, row in enumerate(summary['chapters'], 1):
        ident = 'chapter-'+str(number)
        item(ident, row['output'], 'application/xhtml+xml')
        ET.SubElement(spine, opf+'itemref', idref=ident)
        link = ET.SubElement(ET.SubElement(listing, HTML+'li'), HTML+'a', href=row['output'])
        link.text = row['title']
    for i, (path, (mime, _)) in enumerate(book.assets.items()):
        item(f'image-{i}', path, mime)
    return standard.xml_bytes(package), standard.xml_bytes(root)


def _archive(summary, contents, audit, book, modified):
    package, nav = _metadata(summary, book, modified)
    output = BytesIO()
    with ZipFile(output, 'w') as archive:
        # 使用現稿最後提交時間，重新預覽、重開程式均可重建相同的位元組。
        def write(path, data, compression=ZIP_DEFLATED):
            archive.writestr(ZipInfo(path, modified.timetuple()[:6]), data, compress_type=compression)

        write('mimetype', b'application/epub+zip', ZIP_STORED)
        write('META-INF/container.xml', _CONTAINER)
        write('EPUB/package.opf', package)
        write('EPUB/nav.xhtml', nav)
        write('EPUB/style.css', _STYLE)
        for path, data in contents.items():
            write('EPUB/'+path, data)
        for path, (_, raw) in book.assets.items():
            write('EPUB/'+path, raw, ZIP_STORED)
    data = output.getvalue()
    report = standard.verify(data, audit, book.placements)
    if report['documents'] != len(contents) or report['toc'] != len(summary['chapters']):
        raise ValueError('整書閱讀順序或目錄項目不完整。')
    summary.update(sha256=epub.digest(data), publication=report)
    return data


def render(h, book, chapters, title, bilingual=False, resources=None, *, token=None):
    """傳入有序的章節清單。正式輸出須帶預覽 token，另由呼叫端執行出版檢查。"""
    if type(bilingual) is not bool or not isinstance(title, str) or not title.strip():
        raise ValueError('請指定書名及單雙語模式。')
    rows, docs, warnings, versions, modified = _freeze(h, book, chapters)
    source, digest = _resources(resources)
    with (closing(epub.container(source, lazy=True)) if source is not None else nullcontext()) as files:
        shared = BookResources(files, digest)
        layouts = []
        for row, doc in zip(rows, docs, strict=True):
            refs, groups = _alignment(doc)
            layouts.append((groups, shared.chapter(doc, refs, row['output'])))
        shared.index()
        contents, audit = {}, []
        for row, doc, (groups, assets) in zip(rows, docs, layouts, strict=True):
            data, _, check = _render_chapter(doc, row['title'], bilingual, groups, assets)
            contents[row['output']] = data
            audit.append(check)
            row['sha256'] = epub.digest(data)
        verify_backlinks(contents)
        shared.verify_images(contents)
        summary = dict(book=book, title=title, bilingual=bilingual, chapters=rows, source=digest,
                       originals=sum(c['originals'] for c in rows), paragraphs=sum(c['paragraphs'] for c in rows),
                       warnings=warnings)
        summary['token'] = _digest(['reader-whole-v1', summary, versions, modified.isoformat(), epub.digest(_STYLE)])
        if token is not None and token != summary['token']:
            raise HistoryConflict('整書內容、版次或單雙語選項已變更，請重新預覽。')
        data = _archive(summary, contents, audit, shared, modified)
    return summary, data


def preview(h, book, chapters, title, bilingual=False, resources=None):
    return render(h, book, chapters, title, bilingual, resources)[0]
