"""R06 單章及全書共用的可回查連結、註腳和點陣圖。"""
from collections import Counter
import json

from lxml import etree as ET

import epub
from reader_document import OBJECT
from reader_output import _fragment, _inline
import standard_epub as standard
from standard_epub import HTML

TYPE = '{'+standard.EPUB_NS+'}type'


def unique_rows(rows):
    """段落錨點僅可附在有一對一對應且沒有其他原段的現稿段落。"""
    unique = {}
    for j, row in enumerate(rows):
        for i in row:
            unique[i] = j if len(row) == 1 and i not in unique else None
    return unique


def note_attributes(node):
    attrs = {}
    if node.get(TYPE) in ('footnote', 'endnote'):
        attrs[TYPE] = node.get(TYPE)
    if node.get('role') in ('doc-footnote', 'doc-endnote'):
        attrs['role'] = node.get('role')
    return attrs


class Resources:
    def __init__(self, doc, rows, source, *, output='chapter.xhtml', shared=None):
        self.output = output
        self.assets, self.placements = {}, {}
        self.destinations, self.anchors, self.notes = {}, {}, {}
        self.languages, self.note_groups = {}, []
        self.origins = {o.source.block: json.loads(o.origin) for o in doc.originals}
        needed = any(m.kind in ('插圖', '連結', '註腳') for m in doc.protected)
        digest = shared.digest if shared else None
        if source is not None:
            digest = epub.digest(source)
        if needed and digest is None:
            raise ValueError('副本缺少原書，無法核對連結、註腳或插圖，請重新建立試讀副本。')
        if digest is not None and any(o.source.version != digest for o in doc.originals):
            raise ValueError('原書與原譯對照版本不符，請重新核對來源。')
        if shared:
            # 只開一次原書。各章的行內錨點、註文屬性仍使用各自的輸出檔命名空間。
            self.files, self.destinations = shared.files, shared.destinations
            self.assets, self.placements = shared.assets, shared.placements
            return
        self.files = epub.container(source) if needed else {}
        if any(m.kind in ('連結', '註腳') for m in doc.protected):
            self._destinations(doc, rows)

    def _destinations(self, doc, rows):
        unique = unique_rows(rows)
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
                attrs = note_attributes(node)
                owner = node
                if node.tag == HTML+'a':
                    owner = next((n for n in node.iterancestors() if tree.getpath(n) in positions), None)
                elif (node.tag == HTML+'aside' and attrs and len(node) == 1
                      and not (node.text or '').strip() and not (node[0].tail or '').strip()):
                    owner = node[0]
                i = positions.get(tree.getpath(owner)) if owner is not None else None
                if i is None or standard.text(owner) != doc.originals[i].text:
                    continue
                self.register(path, node, doc.originals[i], i, unique.get(i), attrs)

    def register(self, path, node, original, i, row, attrs):
        key = path, node.get('id')
        if node.tag == HTML+'a':
            # 受保護的行內錨點隨現稿移動，不能將它改指段首。
            names = (f's-a-{len(self.anchors)}', f't-a-{len(self.anchors)}')
            self.anchors[key] = (original.source.block, node.get('href'))
        elif row is not None:
            names = (f's-{i}', f't-{row}')
            if attrs:
                for name in names:
                    self.notes[name] = attrs
        else:
            return
        self.destinations[key] = self.output, names

    def wrap_notes(self, body, originals, targets):
        """一則註腳可有多段。目標連至整則註文，保留各段和末段的返回連結。"""
        for names, attrs, left, right in self.note_groups:
            before = [originals[i] for i in left] if originals else []
            after = [targets[i] for i in right]
            groups = [node.getparent() for node in after]
            if any(list(group) != (before[j:j+1] + [after[j]]) for j, group in enumerate(groups)):
                raise ValueError('註文含跨段改寫，無法核對每一段的歸屬。')
            for name, nodes in zip(names, (before, after), strict=True):
                if nodes:
                    note = ET.SubElement(groups[0], HTML+'aside', id=name, attrib=attrs)
                    note.extend(nodes)
            for group in groups[1:]:
                body.remove(group)

    def _image(self, node, resource, alt, placement, anchor):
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
        self.placements[key] = dict(path=self.output, fragment=key, asset=name, anchor=anchor,
                                    sha256=digest, placement=placement)

    def _resource(self, original, node, source=False):
        path = self.origins[original.source.block]['resource']
        if node.tag == HTML+'img':
            if set(node.attrib)-{'src', 'alt'} or not node.get('src') or len(node) or node.text:
                raise ValueError('無法核對行內插圖格式。')
            if not source:
                self._image(node, epub.resolve(path, node.get('src')), node.get('alt', ''),
                            'inline', original.source.block)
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
            node.set('id', self.destinations[key][1][side])
        target = self.destinations.get(standard.reference(path, node.get('href')))
        if target is None:
            raise ValueError('連結或註腳無法定位到唯一的原譯段落，已停止輸出。')
        output, names = target
        node.set('href', (output if output != self.output else '')+'#'+names[side])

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
            self._image(node, info['resource'], info.get('alt', ''), info['placement'], info['anchor'])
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
            language = self.languages.get(original.source.block, 'und')
            node.attrib.update({'id': f's-{i}', 'class': 'source', 'lang': language,
                                standard.XML_LANG: language})
            node.attrib.update(self.notes.get(node.get('id'), {}))
            result.append(node)
        return result
