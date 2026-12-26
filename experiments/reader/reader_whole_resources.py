"""整書的來源核對及跨章定位。來源識別碼只在所屬 XHTML 內唯一。"""
from collections import Counter
import json

import epub
from reader_publication_resources import Resources, TYPE, note_attributes, unique_rows
import source_coverage
import standard_epub as standard
from standard_epub import HTML


def _inline_signature(node):
    """略去匯入時改寫的 XML 前綴，比對標籤、屬性、階層及注音。"""
    return [(n.tag, dict(n.attrib), len(n), n.text if epub.local(n) in ('rt', 'rp') else None)
            for n in node.iterdescendants()]


def _verify_original(node, original, origin):
    text = standard.text(node)
    a = origin.get('origin_start', 0)
    b = a + len(original.text)
    if (text[a:b] != original.text or text[:a].strip() or text[b:].strip()
            or not 0 <= a < b <= len(text)):
        raise ValueError('原段與原書正文位置不符，請重新核對來源。')
    mapping = json.loads(original.mapping)
    if mapping or len(node):
        raw = epub.fragment_tree(dict(mapping=mapping, source_text=original.raw_source),
                                 original.raw_source, False)
        if standard.text(raw) != original.text or _inline_signature(raw) != _inline_signature(node):
            raise ValueError('原段的行內格式、注音或連結與原書不符。')


class BookResources:
    """先核對所有原段，後建立輸出。目的地所在章節本身可以完全沒有連結。"""
    def __init__(self, files, digest):
        self.files, self.digest = files, digest
        self.destinations, self.assets, self.placements = {}, {}, {}
        self.positions, self.images = {}, []
        self.creators, self.direction = [], None

    def chapter(self, doc, rows, output):
        res = Resources(doc, rows, None, output=output, shared=self)
        unique = unique_rows(rows)
        paths = set()
        for i, original in enumerate(doc.originals):
            origin = res.origins[original.source.block]
            path = origin.get('resource')
            if self.files is None:
                if path and not origin.get('xpath', '').startswith('line:'):
                    raise ValueError('缺少完整原書，無法核對整書順序。請重新建立完整副本。')
                continue
            key = path, origin.get('xpath')
            if not all(key) or key in self.positions:
                raise ValueError('原書段落位置缺漏或重複，已停止整書輸出。')
            paths.add(path)
            self.positions[key] = res, original, i, unique.get(i)
        if len(paths) > 1:
            raise ValueError('同一章節包含不同來源文件，無法核對章節順序。')
        return res

    def index(self):
        if self.files is None:
            return
        _, package, _, spine = standard.package(self.files)
        self.creators = [n.text.strip() for n in package.findall('.//{*}metadata/{*}creator')
                         if n.text and n.text.strip()]
        self.direction = package.find('{*}spine').get('page-progression-direction')
        ordered = iter(self.positions)
        for item in spine:
            path = item['path']
            root, body = standard.content(self.files, path)
            # 匯入時已對裸露在段外的文字建立工作段，依同一規則重建工作 XPath。
            leaves, _ = source_coverage._partition(body)
            owners = {node: i for i, node in enumerate(body.iter()) if node in leaves}
            if any(row[4] < 0 and row[5] not in source_coverage.KEEP
                   for row, _ in source_coverage.slots(body, owners)):
                raise ValueError('原書有無法對回原段的正文，已停止整書輸出。')
            tree = root.getroottree()
            blocks = {}
            previous, pending = None, []
            for node in body.iter():
                if node in leaves and standard.text(node).strip():
                    key = path, tree.getpath(node)
                    if key != next(ordered, None):
                        raise ValueError('原書章節或原段順序不完整，請重新核對整書來源。')
                    entry = self.positions[key]
                    res, original = entry[:2]
                    _verify_original(node, original, res.origins[original.source.block])
                    blocks[node] = entry
                    previous = original.source.block
                    for options in pending:
                        options['before'] = previous
                    pending.clear()
                    res.languages[previous] = next(
                        (lang for n in (node, *node.iterancestors())
                         if (lang := n.get(standard.XML_LANG) or n.get('lang'))), 'und')
                if epub.local(node) in ('img', 'image'):
                    href = node.get('src') if epub.local(node) == 'img' else (
                        node.get('href') or node.get(standard.XLINK_HREF))
                    if not href or (resource := epub.resolve(path, href)) not in self.files:
                        raise ValueError('缺少原書插圖資源，已停止整書輸出。')
                    owner = next((blocks[n] for n in node.iterancestors() if n in blocks), None)
                    if owner:
                        options = {'inline': owner[1].source.block}
                        alt = node.get('alt', '')
                    else:
                        options = {'after': previous} if previous is not None else {}
                        pending.append(options)
                        alt = node.get('alt') or '書內插圖'
                    self.images.append((path, resource, alt, options))
                if (epub.local(node) in ('a', 'area', 'ruby')
                        and not any(n in blocks or n.tag == HTML+'nav' for n in node.iterancestors())):
                    raise ValueError('無法核對段外連結或注音的位置，已停止整書輸出。')
            if not blocks:
                if ('nav' in item['properties'] or body.find('.//{*}nav') is not None):
                    continue
                raise ValueError('原書含無法核對的空章或獨立圖頁，已停止整書輸出。')
            self._destinations(path, root, body, blocks)
        if next(ordered, None) is not None:
            raise ValueError('有原段無法在原書中定位，請核對副本來源。')

    def _destinations(self, path, root, body, blocks):
        first = next(iter(blocks.values()))[0]
        self.destinations[path, ''] = first.output, ('s-0', 't-0')
        counts = Counter(n.get('id') for n in root.iter() if n.get('id'))
        for node in body.iter():
            ident = node.get('id')
            if not ident or counts[ident] != 1:
                continue
            owner = node
            attrs = note_attributes(node)
            if node is body:
                self.destinations[path, ident] = self.destinations[path, '']
                continue
            if node.tag == HTML+'a':
                owner = next((n for n in node.iterancestors() if n in blocks), None)
            elif node not in blocks and epub.local(node) in ('aside', 'section', 'div', 'article'):
                if attrs and len(node) > 1:
                    self._note_group(path, node, attrs, blocks)
                    continue
                if attrs and (not len(node) or node[0] not in blocks):
                    raise ValueError('無法核對註腳的段落範圍。')
                owner = next((n for n in node.iterdescendants() if n in blocks), None)
            if owner in blocks:
                resource, original, i, row = blocks[owner]
                resource.register(path, node, original, i, row, attrs)

    def _note_group(self, path, node, attrs, blocks):
        if any(p not in blocks for p in node):
            raise ValueError('註腳內有無法定位的物件或巢狀段落。')
        members = [blocks[p] for p in node]
        resource, _, a, b = members[0]
        if b is None or any(r is not resource or i != a+j or row != b+j
                            for j, (r, _, i, row) in enumerate(members)):
            raise ValueError('註腳跨越章節或對應不唯一，請核對註文範圍。')
        names = f's-note-{a}', f't-note-{b}'
        self.destinations[path, node.get('id')] = resource.output, names
        resource.note_groups.append((names, attrs, range(a, a+len(node)), range(b, b+len(node))))

    def verify_images(self, chapters):
        """回讀成品的實際圖序，涵蓋沒有進入工作稿的缺圖或獨立圖。"""
        if self.files is None:
            return
        source_paths = {res.output: path for (path, _), (res, _, _, _) in self.positions.items()}
        actual, hashes = [], {}
        for output, data in chapters.items():
            for node in epub.xml(data).iter(HTML+'img'):
                placement = self.placements[node.get('id')]
                actual.append((source_paths[output], node.get('alt'), placement))
        if len(actual) != len(self.images):
            raise ValueError('原書與整書輸出的圖數不一致，已停止輸出。')
        for source, saved in zip(self.images, actual, strict=True):
            path, resource, alt, options = source
            output, label, mark = saved
            if resource not in hashes:
                hashes[resource] = epub.digest(self.files[resource])
            if (path != output or alt != label or mark['sha256'] != hashes[resource]
                    or options.get(mark['placement']) != mark['anchor']):
                raise ValueError('原書與整書輸出的圖位、圖序或圖檔不一致，已停止輸出。')


def verify_backlinks(chapters):
    """已宣告的回鏈須回到指向此註文的註號或其所屬段落，不接受碰巧存在的同名 id。"""
    calls, returns = set(), []
    for output, data in chapters.items():
        for link in epub.xml(data).iter(HTML+'a'):
            kind, role = link.get(TYPE), link.get('role')
            parent = next(n for n in link.iterancestors() if n.tag == HTML+'p')
            paragraph = output, parent.get('id')
            target = standard.reference(output, link.get('href'))
            if kind == 'noteref' or role == 'doc-noteref':
                calls.add((target, paragraph))
                if link.get('id'):
                    calls.add((target, (output, link.get('id'))))
            elif kind == 'backlink' or role == 'doc-backlink':
                owners = [paragraph] + [(output, n.get('id')) for n in parent.iterancestors()
                                         if n.tag == HTML+'aside' and note_attributes(n)]
                returns.append((owners, target))
    if any(not any((owner, target) in calls for owner in owners) for owners, target in returns):
        raise ValueError('註腳返回連結與原註號不符，已停止整書輸出。')
