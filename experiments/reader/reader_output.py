"""單章唯讀投影。呼叫端傳入同一筆已提交的 ReaderDocument。"""
from copy import deepcopy
from datetime import datetime, timezone
from io import BytesIO
import json
import re
from zipfile import ZipFile

from lxml import etree as ET

from context_positions import SearchView, search_view
import epub
from reader_document import LINE, OBJECT, normalize
import standard_epub as standard
from standard_epub import HTML, OPF, DC


def workspace(doc):
    """譯文為全章 UTF-16，原文為原段碼點。空段不以相鄰段界推定譯文。"""
    originals = {o.source.block: o for o in doc.originals}
    marks = iter(sorted(doc.protected, key=lambda m: m.start))
    mark = next(marks, None)
    active, guards = [], {}
    rows = []
    start = pos = 0
    sources = {}

    def finish():
        # 缺稿佔位可查回原段，但沒有可供比對的譯文。
        count = sum(s['status'] != 'missing' for s in sources.values())
        rows.append(dict(start=doc.to_utf16(start), end=doc.to_utf16(pos),
                         text=doc.text[start:pos], sources=list(sources.values()),
                         precision='group' if count > 1 else 'exact' if count else 'none',
                         protected=list(guards)))
        sources.clear()
        guards.clear()

    for piece in doc.pieces:
        if piece.kind == 'paragraph':
            finish()
            pos += 1
            start = pos
            continue
        # 一個定案範圍可橫跨新段落。從現稿讀取保護，不把舊定案投影到已採用的新稿。
        while mark and mark.start < pos + len(piece.text):
            active.append(mark)
            mark = next(marks, None)
        active = [m for m in active if m.end > pos]
        guards.update((m.kind, None) for m in active)
        if piece.kind in ('text', 'object'):
            for ref in piece.sources:
                if ref in sources:
                    continue
                original = originals[ref.block]
                sources[ref] = dict(block=ref.block, start=ref.start, end=ref.end,
                                    version=ref.version, text=original.text[ref.start:ref.end],
                                    status=original.status, protection=next(
                                        (m.kind for m in active if m.whole and m.kind == original.protection), ''))
        pos += len(piece.text)
    finish()
    return rows


def _view(text):
    # 和 ReaderDocument 一樣，段界、軟換行及 Tab 強制分開兩側字素。
    chunks, owners = [], []
    for run in re.finditer(r'[^\n\u2028\t]+', text):
        part = search_view(run[0])
        chunks.append(part.text)
        offset = run.start()
        owners.extend((a+offset, b+offset) for a, b in part.owners)
    return SearchView(''.join(chunks), tuple(owners), len(text))


def search(doc, query):
    """搜尋工作稿。允許重疊，不拆開正規化後展開的單一字素。"""
    key = _view(normalize(query)).text
    if not key:
        return []
    view = _view(doc.text)
    hits = []
    offset = 0
    while (index := view.text.find(key, offset)) >= 0:
        offset = index + 1
        try:
            a, b = view.source(index, index+len(key))
        except ValueError:
            continue
        hits.append(dict(start=doc.to_utf16(a), end=doc.to_utf16(b), text=doc.text[a:b]))
    return hits


def _visible(node):
    chunks = [node.text or '']
    for child in node:
        tag = epub.local(child)
        if tag == 'br':
            chunks.append(LINE)
        elif tag == 'img':
            chunks.append(OBJECT)
        elif tag not in ('rt', 'rp'):
            chunks.append(_visible(child))
        chunks.append(child.tail or '')
    return ''.join(chunks)


def _fragment(original, mapping, raw, resource=None):
    root = epub.fragment_tree(dict(mapping=mapping, source_text=original.raw_source), raw, False)
    epub.check_content(root)
    allowed = {'ruby', 'rb', 'rt', 'rp', 'b', 'i', 'em', 'strong', 'u', 's', 'sup', 'sub', 'br'}
    for node in root.iterdescendants():
        tag = epub.local(node)
        if not tag or node.tag != HTML+tag:
            raise ValueError('單章試閱無法安全保留特殊標記')
        if tag in ('a', 'img') and resource:
            resource(original, node)
        elif (tag == 'span' and dict(node.attrib) == {'class': 'tcy'} and not len(node)
              and re.fullmatch(r'[0-9]{1,4}', node.text or '')):
            # 只重建可確認的直排短數字。不要帶入原書 CSS、其他 class 或行內樣式。
            node.set('class', 'workshop-tcy')
        elif tag not in allowed or node.attrib:
            raise ValueError('單章試閱無法安全保留行內格式或屬性，已停止輸出')
        if tag in ('rt', 'rp', 'br'):
            if (len(node) or tag == 'br' and node.text
                    or tag != 'br' and node.getparent().tag != HTML+'ruby'):
                raise ValueError('單章試閱無法保留複雜注音或換行標記')
    return root


def _inline(doc, resource=None):
    """只搬移可逐項核對的行內元素，不從舊選稿補入相鄰正文。"""
    if any(o.status != 'selected' for o in doc.originals):
        raise ValueError('本章含缺稿或局部稿，請先核對選稿再試閱')
    blocked = list(dict.fromkeys(m.kind for m in doc.protected if m.kind in ('插圖', '連結', '註腳')))
    if blocked and not resource:
        raise ValueError('單章試閱無法核對' + '、'.join(blocked) + '的資源或目的地，已停止輸出')
    if OBJECT in doc.text and not resource:
        raise ValueError('單章試閱無法保留書內物件，已停止輸出')

    # R02 由內而外記錄受保護區間。使用同樣順序核對，重複底字也不以尋字定位。
    marks = iter(m for m in doc.protected if m.detail and not m.detail.startswith('{'))
    for original in doc.originals:
        mapping = json.loads(original.mapping)
        if not mapping:
            continue
        root = _fragment(original, mapping, original.raw_target, resource)
        for _, node in ET.iterwalk(root, events=('end',)):
            if node is root or epub.local(node) in ('rt', 'rp', 'br'):
                continue
            tag = epub.local(node)
            mark = next(marks, None)
            visible = OBJECT if tag == 'img' else _visible(node)
            if not mark or mark.detail != tag or visible != doc.text[mark.start:mark.end]:
                raise ValueError('行內格式與現稿位置不符，已停止試閱輸出')
            if node.getparent() is root:
                inline = deepcopy(node)
                inline.tail = None
                yield mark.start, mark.end, inline
    if next(marks, None) is not None:
        raise ValueError('現稿有無法核對的受保護標記，已停止試閱輸出')


def _paragraphs(doc, body, inline):
    paragraph = ET.SubElement(body, HTML+'p')

    def write(text):
        nonlocal paragraph
        for part in re.finditer(r'[^\n\u2028]+|[\n\u2028]', text):
            if part[0] == '\n':
                paragraph = ET.SubElement(body, HTML+'p')
            elif part[0] == LINE:
                ET.SubElement(paragraph, HTML+'br')
            elif len(paragraph):
                paragraph[-1].tail = part[0]
            else:
                paragraph.text = part[0]

    cursor = 0
    for start, end, node in inline:
        if start < cursor or OBJECT in doc.text[cursor:start]:
            raise ValueError('無法核對書內物件位置，已停止輸出')
        write(doc.text[cursor:start])
        paragraph.append(node)
        cursor = end
    if OBJECT in doc.text[cursor:]:
        raise ValueError('無法核對書內物件位置，已停止輸出')
    write(doc.text[cursor:])


def _chapter(doc, title):
    root, body = standard.xhtml(title, 'zh-Hant')
    _paragraphs(doc, body, _inline(doc))
    data = standard.xml_bytes(root)
    # 核心的全文雜湊不區分段界，也會包含注音。再逐段對一次底字與換行。
    if tuple(map(_visible, epub.xml(data).find(HTML+'body'))) != doc.paragraphs:
        raise ValueError('單章試閱與工作稿文字或分段不一致')
    return data, dict(output='chapter.xhtml', sha256=standard.body_hash(body),
                      text_sha256=standard.exact_text_hash(body))


def _package(title, identifier, assets):
    opf = '{'+OPF+'}'
    dc = '{'+DC+'}'
    root = ET.Element(opf+'package', nsmap={None: OPF, 'dc': DC},
                      attrib={'version': '3.0', 'unique-identifier': 'preview-id'})
    meta = ET.SubElement(root, opf+'metadata')
    ET.SubElement(meta, dc+'identifier', id='preview-id').text = identifier
    ET.SubElement(meta, dc+'title').text = title
    ET.SubElement(meta, dc+'language').text = 'zh-Hant'
    modified = ET.SubElement(meta, opf+'meta', property='dcterms:modified')
    modified.text = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    manifest = ET.SubElement(root, opf+'manifest')
    for name, path, mime in (('nav', 'nav.xhtml', 'application/xhtml+xml'),
                             ('chapter', 'chapter.xhtml', 'application/xhtml+xml'),
                             ('style', 'style.css', 'text/css')):
        item = ET.SubElement(manifest, opf+'item', id=name, href=path, attrib={'media-type': mime})
        if name == 'nav':
            item.set('properties', 'nav')
    for i, (path, (mime, _)) in enumerate(assets.items()):
        ET.SubElement(manifest, opf+'item', id=f'image-{i}', href=path, attrib={'media-type': mime})
    ET.SubElement(ET.SubElement(root, opf+'spine'), opf+'itemref', idref='chapter')
    return standard.xml_bytes(root)


def preview_epub(doc, title='工作稿'):
    """單章單語試閱。僅回傳已驗證的 EPUB 3 位元組，不建立成品或異動書庫。"""
    label = f'{title}（單章試閱・第 {doc.version} 版）'
    chapter, audit = _chapter(doc, label)
    return _archive(label, chapter, audit, {}, {})


def _archive(label, chapter, audit, assets, placements, identifier=None):
    """R03、R06 共用的試閱封裝與 EPUB 3 核對。"""
    root, body = standard.xhtml(label, 'zh-Hant')
    nav = ET.SubElement(body, HTML+'nav', attrib={'{'+standard.EPUB_NS+'}type': 'toc'})
    row = ET.SubElement(ET.SubElement(nav, HTML+'ol'), HTML+'li')
    ET.SubElement(row, HTML+'a', href='chapter.xhtml').text = label
    container = (b'<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                 b'<rootfiles><rootfile full-path="EPUB/package.opf" media-type="application/oebps-package+xml"/>'
                 b'</rootfiles></container>')
    css = standard.LAYOUT_CSS + '''
p { white-space: pre-wrap; min-height: 1.75em; }
p.source { font-size: .93em; border-left: .12em solid; padding-left: .8em; }
img.standalone { display: block; margin: 1em auto; }
'''
    output = BytesIO()
    with ZipFile(output, 'w') as archive:
        archive.writestr('mimetype', b'application/epub+zip')
        archive.writestr('META-INF/container.xml', container)
        archive.writestr('EPUB/package.opf', _package(label, 'reader-preview-'+(identifier or epub.digest(chapter)), assets))
        archive.writestr('EPUB/nav.xhtml', standard.xml_bytes(root))
        archive.writestr('EPUB/style.css', css.encode())
        archive.writestr('EPUB/chapter.xhtml', chapter)
        for path, (_, raw) in assets.items():
            archive.writestr('EPUB/'+path, raw)
    data = output.getvalue()
    standard.verify(data, [audit], placements)
    return data
