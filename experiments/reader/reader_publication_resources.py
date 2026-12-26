"""R06 僅保留可回查的章內連結、註腳及點陣圖。"""
from collections import Counter
import json

from lxml import etree as ET

import epub
from reader_document import OBJECT
from reader_output import _fragment, _inline
import standard_epub as standard
from standard_epub import HTML

TYPE = '{'+standard.EPUB_NS+'}type'


class Resources:
    def __init__(self, doc, rows, source):
        self.assets, self.placements = {}, {}
        self.destinations, self.anchors, self.notes = {}, {}, {}
        self.origins = {o.source.block: json.loads(o.origin) for o in doc.originals}
        needed = any(m.kind in ('插圖', '連結', '註腳') for m in doc.protected)
        if needed and source is None:
            raise ValueError('副本缺少原書，無法核對連結、註腳或插圖，請重新建立試讀副本。')
        if source is not None:
            digest = epub.digest(source)
            if any(o.source.version != digest for o in doc.originals):
                raise ValueError('原書與原譯對照版本不符，請重新核對來源。')
        self.files = epub.container(source) if needed else {}
        if any(m.kind in ('連結', '註腳') for m in doc.protected):
            self._destinations(doc, rows)

    def _destinations(self, doc, rows):
        # 僅當原段與現稿段落可一對一核對時，才將該段設為連結目的地。
        unique = {}
        for j, row in enumerate(rows):
            for i in row:
                unique[i] = j if len(row) == 1 and i not in unique else None
        for path in sorted({o['resource'] for o in self.origins.values()}):
            root = epub.xml(self.files[path])
            tree = root.getroottree()
            counts = Counter(n.get('id') for n in root.iter() if n.get('id'))
            positions = {origin['xpath']: i for i, original in enumerate(doc.originals)
                         if (origin := self.origins[original.source.block])['resource'] == path}
            for node in root.iter():
                ident = node.get('id')
                if not ident or counts[ident] != 1:
                    continue
                # 註號常把回鏈錨點放在行內 a，註文則由 aside 包住唯一一段。
                attrs = {}
                if node.get(TYPE) in ('footnote', 'endnote'):
                    attrs[TYPE] = node.get(TYPE)
                if node.get('role') in ('doc-footnote', 'doc-endnote'):
                    attrs['role'] = node.get('role')
                owner = node
                if node.tag == HTML+'a':
                    owner = next((n for n in node.iterancestors() if tree.getpath(n) in positions), None)
                elif (node.tag == HTML+'aside' and attrs and len(node) == 1
                      and not (node.text or '').strip() and not (node[0].tail or '').strip()):
                    owner = node[0]
                i = positions.get(tree.getpath(owner)) if owner is not None else None
                if i is None or standard.text(owner) != doc.originals[i].text:
                    continue
                if node.tag == HTML+'a':
                    # 受保護的行內錨點隨現稿移動，不能將它改指段首。
                    names = (f's-a-{len(self.anchors)}', f't-a-{len(self.anchors)}')
                    self.anchors[path, ident] = (doc.originals[i].source.block, node.get('href'))
                elif unique.get(i) is not None:
                    names = (f's-{i}', f't-{unique[i]}')
                    if attrs:
                        for name in names:
                            self.notes[name] = attrs
                else:
                    continue
                self.destinations[path, ident] = names

    def _image(self, node, resource, alt, placement):
        if resource not in self.files:
            raise ValueError('缺少原書插圖資源，已停止輸出。')
        raw = self.files[resource]
        mime = standard.image_type(raw)
        ext = {'image/png': 'png', 'image/jpeg': 'jpg', 'image/gif': 'gif'}.get(mime)
        if not ext:
            raise ValueError('試閱無法安全保留此圖檔格式。')
        digest = epub.digest(raw)
        name = f'images/{digest}.{ext}'
        self.assets[name] = mime, raw
        key = f'figure-{len(self.placements)}'
        node.attrib.update(dict(id=key, src=name, alt=alt))
        if placement != 'inline':
            node.set('class', 'standalone')
        self.placements[key] = dict(path='chapter.xhtml', fragment=key, asset=name,
                                    sha256=digest, placement=placement)

    def _resource(self, original, node, source=False):
        path = self.origins[original.source.block]['resource']
        if node.tag == HTML+'img':
            if set(node.attrib)-{'src', 'alt'} or not node.get('src') or len(node) or node.text:
                raise ValueError('無法核對行內插圖格式。')
            if not source:
                self._image(node, epub.resolve(path, node.get('src')), node.get('alt', ''), 'inline')
            return
        if (set(node.attrib)-{'id', 'href', 'role', TYPE} or not node.get('href')
                or node.get(TYPE) not in (None, 'noteref', 'backlink')
                or node.get('role') not in (None, 'doc-noteref', 'doc-backlink')):
            raise ValueError('無法核對連結或註腳屬性。')
        side = 0 if source else 1
        if 'id' in node.attrib:
            key = path, node.get('id')
            if self.anchors.get(key) != (original.source.block, node.get('href')):
                raise ValueError('無法核對行內連結的原始錨點。')
            node.set('id', self.destinations[key][side])
        target = self.destinations.get(standard.reference(path, node.get('href')))
        if target is None:
            raise ValueError('連結或註腳無法定位到本章唯一的原譯段落，已停止輸出。')
        node.set('href', '#'+target[side])

    def inline(self, doc):
        items = list(_inline(doc, self._resource))
        for mark in doc.protected:
            if not mark.detail.startswith('{'):
                continue
            info = json.loads(mark.detail)
            if (mark.kind != '插圖' or info.get('placement') not in ('before', 'after')
                    or info.get('anchor') not in self.origins or doc.text[mark.start:mark.end] != OBJECT):
                raise ValueError('無法核對獨立插圖位置。')
            node = ET.Element(HTML+'img')
            self._image(node, info['resource'], info.get('alt', ''), info['placement'])
            items.append((mark.start, mark.end, node))
        return sorted(items, key=lambda item: item[0])

    def originals(self, doc):
        result = []
        for i, original in enumerate(doc.originals):
            mapping = json.loads(original.mapping)
            if mapping:
                node = _fragment(original, mapping, original.raw_source,
                                 lambda o, n: self._resource(o, n, source=True))
                # 圖片只在現稿保留一次，原文對照不重複刊圖。
                for img in list(node.iter(HTML+'img')):
                    standard.attach_tail(img)
                node.tag = HTML+'p'
                if standard.text(node) != original.text:
                    raise ValueError('原文標記與底字不一致，已停止輸出。')
            else:
                node = ET.Element(HTML+'p')
                node.text = original.text
            node.attrib.update({'id': f's-{i}', 'class': 'source', 'lang': 'und',
                                standard.XML_LANG: 'und'})
            node.attrib.update(self.notes.get(node.get('id'), {}))
            result.append(node)
        return result
