"""Inspect source EPUBs without changing their bytes or using their styles in the UI."""
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import PurePosixPath
import re
import raster_limits
import unicodedata
from urllib.parse import unquote

from opencc import OpenCC

import chapter_labels
import epub

SCAN_VERSION = 1
MAX_SOURCE = 128 * 1024 * 1024
LANGUAGES = ('ja', 'zh-Hans', 'zh-Hant', 'mixed', 'und')
XHTML = 'http://www.w3.org/1999/xhtml'
EPUB_NS = 'http://www.idpf.org/2007/ops'
XLINK_HREF = '{http://www.w3.org/1999/xlink}href'
XML_LANG = '{http://www.w3.org/XML/1998/namespace}lang'
HEADINGS = {'h1', 'h2', 'h3', 'h4', 'h5', 'h6'}
BLOCKS = {'p', 'div', 'blockquote', 'dd', 'li', 'figcaption', *HEADINGS}
SKIP_TEXT = {'script', 'style', 'rt', 'rp'}
CHAPTER = re.compile(r'^(?:第[\s\u3000]*[0-9０-９零〇一二三四五六七八九十百千壱弐参]+[\s\u3000]*[章話话幕節节巻卷]|序[章言]|終[章幕]|终[章幕]|番外|間章|间章|後[記记]$|后[记]$|後日談(?:$|[：:\s])|后日谈(?:$|[：:\s])|尾聲|尾声|プロローグ|エピローグ|chapter\s+\d+)', re.I)
SOURCE_BLOCK = re.compile(r'(?:colophon|credits?|copyright|版[權权]|版記|奥付|奧付|出版資訊|出版信息)', re.I)
EXTRAS = re.compile(r'(?:[後后]\s*[記记]|特典|店鋪|店铺|番外|短篇|書き下ろし|あとがき|おまけ|bonus|afterword)', re.I)
TITLE_CLASSES = re.compile(r'(?:^|[\s_-])(?:title|subtitle|chapter|heading|midashi|mokuji)(?:$|[\s_-])', re.I)
KANA = re.compile(r'[\u3041-\u3096\u30a1-\u30fa\uff66-\uff9f]')
HAN = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff]')
WHITESPACE = re.compile(r'\s+')
SIMPLE_STYLES = ('text-align', 'text-indent', 'writing-mode', 'text-combine-upright')
_simplify = OpenCC('t2s')
_traditionalize = OpenCC('s2t')


def stable(*values):
    return epub.digest('\0'.join(map(str, values)).encode())[:32]


def normalized(value):
    return WHITESPACE.sub('', unicodedata.normalize('NFKC', value)).casefold()


def load_path(path):
    with path.open('rb') as stream:
        data = stream.read(MAX_SOURCE + 1)
    if len(data) > MAX_SOURCE:
        raise epub.EpubError('原檔超過 128 MiB 上限')
    return data


def package(resources):
    root = epub.xml(resources['META-INF/container.xml'])
    files = root.xpath('//*[local-name()="rootfile"]')
    if not files:
        raise epub.EpubError('找不到 OPF')
    opf = epub.resolve('', files[0].get('full-path', ''))
    metadata = epub.xml(resources[opf])
    manifest = {}
    for item in metadata.xpath('//*[local-name()="manifest"]/*[local-name()="item"]'):
        key = item.get('id')
        if not key or key in manifest:
            raise epub.EpubError('OPF 資源識別碼重複或缺漏')
        path = epub.resolve(opf, item.get('href', ''))
        if not item.get('href') or path not in resources:
            raise epub.EpubError('OPF 缺少資源：'+path)
        manifest[key] = {'path': path, 'media': item.get('media-type', ''), 'properties': item.get('properties', '').split()}
    spine_nodes = metadata.xpath('//*[local-name()="spine"]')
    if not spine_nodes:
        raise epub.EpubError('找不到閱讀順序')
    spine = []
    for ref in spine_nodes[0]:
        if epub.local(ref) != 'itemref':
            continue
        item = manifest.get(ref.get('idref'))
        if not item or item['media'] not in ('application/xhtml+xml', 'text/html'):
            raise epub.EpubError('閱讀順序包含缺漏或不支援的文件')
        if item['path'] in [row['path'] for row in spine]:
            raise epub.EpubError('閱讀順序包含重複的文件識別碼')
        spine.append(dict(item, linear=ref.get('linear', 'yes') != 'no'))
    if not spine:
        raise epub.EpubError('找不到閱讀順序文件')
    return opf, metadata, manifest, spine


def content(resources, path):
    root = epub.xml(resources[path])
    epub.check_content(root)
    body = next((node for node in root if epub.local(node) == 'body'), None)
    if body is None:
        raise epub.EpubError('找不到 XHTML 正文：'+path)
    return root, body


def text(node):
    pieces = [node.text or '']
    for child in node:
        if epub.local(child) and epub.local(child) not in SKIP_TEXT:
            pieces.append(text(child))
        pieces.append(child.tail or '')
    return ''.join(pieces)


def body_hash(body):
    return epub.digest(WHITESPACE.sub('', ''.join(body.itertext())).encode())


def exact_text_hash(body):
    return epub.digest(''.join(body.itertext()).encode())


def paragraph_exclusion(node):
    if epub.local(node) != 'p':
        return '僅能隱藏獨立段落'
    inline = {'a','img','image','svg','math','object','iframe','audio','video','source','input','aside'}
    if any(epub.local(child) in inline or child.get('id') or child.get('name') or child.get('{'+EPUB_NS+'}type')
           for child in node.iter()):
        return '包含插圖、連結、註腳或錨點'
    if any(epub.local(parent) in ('aside','blockquote','pre','table','li','figure','figcaption') or
           parent.get('{'+EPUB_NS+'}type') in ('footnote','endnote','rearnote','noteref','annotation')
           for parent in node.iterancestors()):
        return '位於註腳、引用、圖表或其他受保護版面'
    return ''


@lru_cache(maxsize=30000)
def variant(char):
    traditional = _simplify.convert(char) != char
    simplified = _traditionalize.convert(char) != char
    return int(simplified and not traditional), int(traditional and not simplified)


def language(paragraphs):
    import language_signals
    verdict=language_signals.scan(paragraphs)
    samples=[hit['text'] for hit in language_signals.excerpts(paragraphs,verdict['hits'],180)]
    return verdict['detected'],verdict['confidence'],samples


def image_type(data):
    return raster_limits.inspect(data)[0]


def reference(path, href):
    base, _, fragment = (href or '').partition('#')
    return epub.resolve(path, base) if base else path, unquote(fragment)


def nav_entries(resources, manifest, preferred=''):
    navigation = [row for row in manifest.values() if 'nav' in row['properties']]
    if preferred:
        navigation += [manifest[preferred]] if preferred in manifest else []
    navigation += [row for row in manifest.values() if row['media'] == 'application/x-dtbncx+xml' and row not in navigation]
    result = []
    categories = {}
    for item in navigation:
        path = item['path']
        tree = epub.xml(resources[path])
        epub.check_content(tree)
        ncx = item['media'] == 'application/x-dtbncx+xml'
        if ncx:
            roots = tree.xpath('//*[local-name()="navMap"]')
        else:
            roots = [node for node in tree.iter() if epub.local(node) == 'nav' and 'toc' in node.get('{'+EPUB_NS+'}type', '').split()]
        for root in roots:
            for node in root.iter():
                if ncx and epub.local(node) == 'navPoint':
                    label = next((text(c).strip() for c in node if epub.local(c) == 'navLabel'), '')
                    href = next((c.get('src') for c in node if epub.local(c) == 'content'), '')
                    depth = sum(epub.local(p) == 'navPoint' for p in node.iterancestors())
                elif not ncx and epub.local(node) == 'a':
                    label, href = text(node).strip(), node.get('href')
                    depth = max(0, sum(epub.local(p) == 'ol' for p in node.iterancestors())-1)
                else:
                    continue
                if href:
                    try:
                        target, fragment = reference(path, href)
                    except ValueError:
                        target, fragment = None, ''
                    result.append({'label': label[:300], 'href': href[:1000], 'path': target, 'fragment': fragment, 'depth': min(12, depth), 'origin': path})
                    if not ncx:
                        # Keep unlinked EPUB 3 span groups on their descendants.
                        # This also preserves them when a project includes only
                        # part of the original contents, without inventing URLs.
                        levels = [li for li in node.iterancestors() if epub.local(li)=='li'][::-1]
                        groups = []
                        for level,li in enumerate(levels[:min(depth,12)]):
                            if li not in categories:
                                title_node=next((c for c in li if epub.local(c) in ('a','span')),None)
                                name=text(title_node).strip() if title_node is not None and epub.local(title_node)=='span' else ''
                                categories[li]=(len(categories),name[:300])
                            index,name=categories[li]
                            if name:
                                groups.append(dict(depth=level,id=index,label=name))
                        if groups:
                            result[-1]['categories']=groups
        if result and not ncx:
            # The EPUB 3 navigation document is authoritative when both forms exist.
            break
    return result


def scan(data, progress=None, cancelled=None, *, text_projection=False, capture=None, prepare=None):
    source = epub.digest(data)
    resources = epub.container(data, lazy=True)
    try:
        opf, metadata, manifest, spine = package(resources)
        title = next(iter(metadata.xpath('//*[local-name()="metadata"]/*[local-name()="title"]/text()')), '未命名書籍').strip()[:300]
        declared = next(iter(metadata.xpath('//*[local-name()="metadata"]/*[local-name()="language"]/text()')), '').strip()[:50]
        direction = next((n.get('page-progression-direction') for n in metadata.iter() if epub.local(n) == 'spine'), None)
        preferred = next((n.get('toc') for n in metadata.iter() if epub.local(n) == 'spine'), None)
        toc = nav_entries(resources, manifest, preferred)
        mimes = {row['path']: row['media'] for row in manifest.values()}
        cover_ids = [n.get('content') for n in metadata.iter() if epub.local(n) == 'meta' and n.get('name') == 'cover']
        cover = next((row['path'] for key,row in manifest.items() if 'cover-image' in row['properties'] or key in cover_ids), None)
        creators = [n.text.strip() for n in metadata.xpath('//*[local-name()="metadata"]/*[local-name()="creator"]') if n.text and n.text.strip()]
        return scan_content(source, title, spine, toc, lambda item: content(resources,item['path']),
                            progress, cancelled, capture, text_projection, opf, declared, direction, cover,
                            manifest, mimes, resources, creators, prepare)
    finally:
        resources.close()


def scan_content(source, title, spine, toc, load, progress, cancelled, capture, text_projection,
                 opf='', declared='', direction=None, cover=None, manifest=None, mimes=None,
                 resources=None, creators=None, prepare=None):
    manifest = manifest or {}
    nav_by_doc = defaultdict(list)
    for entry in toc:
        nav_by_doc[entry['path']].append(entry)
    documents, sections, images, notes = [], [], [], []
    assets, first_for_path, id_owners, language_votes = {}, {}, {}, Counter()
    total_pairs = Counter()
    unnamed_illustrations = 0
    for number, item in enumerate(spine):
        if cancelled and cancelled():
            raise epub.EpubError('掃描已取消')
        if progress:
            progress(number, len(spine))
        path = item['path']
        document_id = stable(source, path)
        root, body = load(item)
        nav_only = 'nav' in item['properties'] or any(epub.local(n) == 'nav' and 'toc' in n.get('{'+EPUB_NS+'}type', '').split() for n in body)
        if prepare:
            nav_only = prepare(document_id,item,body,nav_only)
        nodes = list(body.iter())
        tree = root.getroottree()
        ids = defaultdict(list)
        for index, node in enumerate(nodes):
            anchor = node.get('id') or (node.get('name') if epub.local(node) == 'a' else None)
            if anchor:
                ids[anchor].append(index)
        if nav_only:
            documents.append({'id': document_id, 'path': path, 'role': 'navigation', 'sections': [], 'ordinal': number})
            continue
        paragraphs = []
        headings = {}
        empty = 0
        for index, node in enumerate(nodes):
            tag = epub.local(node)
            if (index in item['coverage_nodes'] if 'coverage_nodes' in item else
                    tag in HEADINGS or (tag in BLOCKS and not any(epub.local(c) in BLOCKS for c in node.iterdescendants()))):
                line = text(node)
                value = line.strip()
                if value:
                    paragraphs.append((index, value))
                    candidate = tag in HEADINGS or (not text_projection and (
                        CHAPTER.match(value) or chapter_labels.heading(line)
                        or TITLE_CLASSES.search(node.get('class', '')) or EXTRAS.fullmatch(normalized(value))))
                    if len(value) <= 100 and normalized(value) != normalized(title) and candidate:
                        headings[index] = value[:160]
                elif tag == 'p' and all(epub.local(c) in ('br', 'span') for c in node.iterdescendants()):
                    empty += 1
        nav_labels = defaultdict(list)
        for entry in nav_by_doc[path]:
            positions = ids.get(entry['fragment'], [])
            if len(positions) == 1:
                nav_labels[positions[0]].append(entry['label'])
        starts = dict(headings)
        for index, labels in nav_labels.items():
            if index and index not in starts and labels and labels[0]:
                # An anchor immediately preceding a heading belongs to that heading.
                close = next((start for start in headings if index <= start <= index+3), None)
                if close is None:
                    starts[index] = labels[0]
        first_head = next(iter(sorted(starts)), None)
        initial_text = next((value for _, value in paragraphs[:3] if len(value) < 50 and normalized(value) != normalized(title)), '')
        nav_title = next((entry['label'] for entry in nav_by_doc[path] if entry['label'] and normalized(entry['label']) != normalized(title)), '')
        initial_title = item.get('display') or starts.get(first_head) or nav_title or initial_text or PurePosixPath(path).stem
        role = 'publication' if SOURCE_BLOCK.search(path+' '+initial_title) else 'contents' if re.search(r'(?:^|[-_/])(?:toc|contents?)(?:[-_.]|$)',path,re.I) else 'extra' if EXTRAS.search(initial_title) else ('illustration' if not paragraphs else 'body')
        if text_projection and re.search(r'(?:^|\s)(?:插[圖图]|イラスト)$',initial_title):
            role = 'illustration'
            notes.append({'kind':'txt_illustration','path':path,'text':'原文有插圖標題，TXT 內沒有圖檔'})
        if role == 'illustration' and initial_title == PurePosixPath(path).stem:
            if 'cover' in path.lower():
                initial_title = '封面'
            else:
                unnamed_illustrations += 1
                initial_title = ('卷首插圖 ' if not any(d['role']=='body' for d in documents) else '插圖 ')+str(unnamed_illustrations)
        if role in ('contents','publication'):
            starts.clear()
        if first_head is not None and (not paragraphs or paragraphs[0][0] >= first_head):
            starts.pop(first_head, None)
        starts[0] = initial_title
        boundaries = sorted(starts)
        document_sections = []
        for i, start in enumerate(boundaries):
            end = boundaries[i+1] if i+1 < len(boundaries) else len(nodes)
            values = [value for position,value in paragraphs if start <= position < end and position not in headings]
            heading = starts[start]
            section_role = 'extra' if EXTRAS.search(heading) and role != 'publication' else role
            lang, confidence, samples = language(values) if section_role not in ('publication', 'illustration', 'contents') else ('und', 'low', [])
            if lang != 'und':
                language_votes[lang] += 2 if confidence == 'high' else 1
            section = {'id': stable(document_id, start), 'document': document_id, 'path': path, 'node': start, 'title': heading,
                       'language': lang, 'confidence': confidence, 'samples': samples[::max(1, len(samples)//3)][:3],
                       'role': section_role, 'paragraphs': len(values), 'sample': [value[:300] for value in values[:3]],
                       'toc_titles': list(dict.fromkeys(entry['label'] for entry in nav_by_doc[path] if entry['label']))[:12]}
            sections.append(section)
            document_sections.append(section)
        if capture:
            capture(document_id, item, body, document_sections)
        first_for_path[path] = document_sections
        for fragment, positions in ids.items():
            if len(positions) == 1:
                id_owners[path,fragment] = (positions[0], next(s for s in reversed(document_sections) if s['node'] <= positions[0]))
        text_positions = dict(paragraphs)
        text_indices = sorted(text_positions)
        for index, node in enumerate(nodes):
            tag = epub.local(node)
            if tag not in ('img', 'image'):
                continue
            href = node.get('src') if tag == 'img' else node.get('href') or node.get(XLINK_HREF)
            try:
                target = epub.resolve(path, href) if href else None
            except ValueError:
                target = None
            if target in resources and target not in assets:
                raw = resources[target]
                asset=assets[target]=dict(sha256=epub.digest(raw),size=len(raw),mime=mimes.get(target),dimensions=None)
                try:
                    mime,geometry=raster_limits.inspect(raw)
                    if mime:
                        asset.update(mime=mime,dimensions=geometry)
                        if len(raw)>raster_limits.DISPLAY_BYTES:
                            asset['image_warning']='圖檔超過 8 MiB，無法在工房預覽'
                    elif target.lower().endswith('.svg') or asset['mime']=='image/svg+xml':
                        import svg_policy
                        svg_policy.validate(raw)
                except (epub.EpubError, SyntaxError) as error:
                    asset['image_warning']=str(error) if isinstance(error,epub.EpubError) else '無法解析 SVG'
            asset = assets.get(target)
            entry = next(s for s in reversed(document_sections) if s['node'] <= index)
            previous = bisect_left(text_indices, index)-1
            following = bisect_right(text_indices, index)
            svg = next((n for n in node.iterancestors() if epub.local(n) == 'svg'), None)
            complex_svg = svg is not None and any(epub.local(n) not in ('svg','image','title','desc') for n in svg.iter())
            occurrence = {'id': stable(document_id, index), 'document': document_id, 'section': entry['id'], 'path': path,
                          'xpath': tree.getpath(node), 'node': index, 'resource': target, 'alt': node.get('alt') or '書內插圖',
                          'before': text_positions[text_indices[previous]][-140:] if previous >= 0 else '',
                          'after': text_positions[text_indices[following]][:140] if following < len(text_indices) else '',
                          'before_node': text_indices[previous] if previous >= 0 else None,
                          'after_node': text_indices[following] if following < len(text_indices) else None,
                          'format': 'svg' if tag == 'image' else 'img', 'inline': bool(paragraphs),
                          'complex_svg': complex_svg, 'cover': target == cover, 'missing': asset is None}
            occurrence.update(asset or {})
            geometry = occurrence.get('dimensions') or (0,0)
            occurrence['banner'] = geometry[1] > 0 and geometry[0] / geometry[1] >= 1.8
            images.append(occurrence)
            if not asset:
                notes.append({'kind': 'missing_image', 'path': path, 'id': occurrence['id'], 'text': '圖片資源遺失或使用非本機參照'})
            elif asset.get('image_warning'):
                notes.append({'kind':'image_format','path':path,'id':occurrence['id'],'text':asset['image_warning']})
            elif complex_svg or asset['mime'] not in ('image/jpeg','image/png','image/gif','image/webp'):
                notes.append({'kind': 'image_format', 'path': path, 'id': occurrence['id'], 'text': '此圖使用複雜 SVG 或閱讀器可能不支援的格式'})
        if any(re.search(r'background[^;]*url\(', n.get('style') or '', re.I) for n in nodes):
            notes.append({'kind': 'css_image', 'path': path, 'text': '偵測到 CSS 背景圖，需要核對顯示效果'})
        pairs = Counter(char for _,value in paragraphs for char in re.findall('[“”「」『』]', value))
        total_pairs.update(pairs)
        documents.append({'id': document_id, 'path': path, 'role': role, 'sections': [s['id'] for s in document_sections],
                          'sha256': body_hash(body), 'ordinal': number, 'empty_paragraphs': empty, 'linear': item['linear'],
                          'heading_nodes':list(headings) if role not in ('contents','publication') else [],
                          'anchors': {key:positions[0] for key,positions in ids.items() if len(positions) == 1}})
        if text_projection:
            documents[-1]['text_sha256'] = exact_text_hash(body)
    if not sections:
        raise epub.EpubError('沒有可整理的正文或圖片頁')
    for index,entry in enumerate(toc):
        entry['section_key'] = stable(source,'toc',index)
        choices = first_for_path.get(entry['path'], [])
        owner = id_owners.get((entry['path'],entry['fragment']))
        if owner:
            entry.update(status='valid', section=owner[1]['id'], node=owner[0])
            continue
        if choices and not entry['fragment']:
            entry.update(status='valid', section=choices[0]['id'], node=0)
            continue
        label = normalized(entry['label'])
        matches = [section for section in choices if label and label == normalized(section['title'])]
        if len(matches) != 1 and not choices and label:
            matches = [section for section in sections if normalized(section['title']) == label]
        if len(matches) != 1 and len(choices) == 1:
            matches = choices
        if len(matches) == 1:
            entry.update(status='repaired', section=matches[0]['id'], node=matches[0]['node'])
        else:
            entry.update(status='unresolved', section=None, node=None,
                         candidates=[{'id': s['id'], 'title': s['title']} for s in choices[:30]])
    votes = language_votes.most_common()
    detected = votes[0][0] if votes else 'und'
    if len(votes) > 1 and votes[0][1] / sum(language_votes.values()) < .67:
        detected = 'mixed'
    declared_family = 'zh-Hant' if declared.lower() in ('zh-tw','zh-hk','zh-hant') else 'zh-Hans' if declared.lower() in ('zh-cn','zh-sg','zh-hans') else declared.lower()
    conflict = bool(not text_projection and declared and detected not in ('und', 'mixed') and declared_family != detected and not (declared_family in ('zh','chi','zho') and detected.startswith('zh-')))
    if total_pairs['“'] and total_pairs['「']:
        notes.append({'kind': 'quotes', 'text': '正文同時有彎引號和直角引號，原樣保留', 'counts': dict(total_pairs)})
    styles = [row['path'] for row in manifest.values() if row['media']=='text/css']
    for path in dict.fromkeys(styles):
        if re.search(br'background[^;{}]*url\s*\(',resources[path],re.I):
            notes.append({'kind':'css_image','path':path,'text':'來源樣式含 CSS 背景圖，需要核對顯示效果'})
    if conflict:
        notes.append({'kind': 'language', 'text': '出版標記與正文抽樣語言不同'})
    repeats = Counter(asset.get('sha256') for asset in images if not asset['missing'])
    for asset in images:
        asset['duplicates'] = repeats[asset.get('sha256')]
    if progress:
        progress(len(spine), len(spine))
    return {'version': SCAN_VERSION, 'sha256': source, 'title': title, 'declared_language': declared, 'language': detected,
            'language_conflict': conflict, 'documents': documents, 'chapters': sections, 'toc': toc, 'images': images, 'notes': notes,
            'stats': {'documents': len(documents), 'chapters': len(sections), 'images': len(images), 'assets': len(repeats),
                      'toc_repaired': sum(e['status']=='repaired' for e in toc), 'toc_unresolved': sum(e['status']=='unresolved' for e in toc)},
            'opf': opf, 'direction': direction, 'cover': cover, 'creators': creators or []}
