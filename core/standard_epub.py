"""Generate a bounded EPUB 3 with checked source text, anchors and image placements."""
from collections import defaultdict
from copy import deepcopy
from datetime import datetime, timezone
import io
import re
import zipfile

from lxml import etree as ET

import chapter_labels
import epub
from publication_links import EXTERNAL, PublicationLinks
from series_source import (
    EPUB_NS, XHTML, XML_LANG, XLINK_HREF, body_hash, content, exact_text_hash, image_type,
    package, paragraph_exclusion, reference, stable, text, normalized,
)

OPF = 'http://www.idpf.org/2007/opf'
DC = 'http://purl.org/dc/elements/1.1/'
SVG = 'http://www.w3.org/2000/svg'
HTML = '{'+XHTML+'}'
SVG_TAG = '{'+SVG+'}'
LAYOUT_CSS = '''body { max-width: 44em; margin: 1.5em auto; padding: 0 1em; line-height: 1.75; overflow-wrap: break-word; }
h1, h2, h3, h4, h5, h6 { line-height: 1.35; }
p { margin: .55em 0; }
figure { margin: 1em auto; text-align: center; }
img, svg { max-width: 100%; height: auto; object-fit: contain; }
.workshop-collapsed { display: none; }
.workshop-indent p:not(.workshop-no-indent) { text-indent: 1em; }
.workshop-tcy { text-combine-upright: all; }
.workshop-emphasis { text-emphasis: filled sesame; }
.workshop-txt p { margin: 0; }
.workshop-txt p.workshop-blank:not(.workshop-collapsed) { min-height: 1.75em; }
'''


def xhtml(title, lang):
    lang = lang if lang != 'mixed' else 'und'
    root = ET.Element(HTML+'html', nsmap={None:XHTML, 'epub':EPUB_NS}, attrib={'lang':lang, XML_LANG:lang})
    head = ET.SubElement(root, HTML+'head')
    ET.SubElement(head, HTML+'title').text = title
    ET.SubElement(head, HTML+'link', rel='stylesheet', type='text/css', href='style.css')
    return root, ET.SubElement(root, HTML+'body')


def xml_bytes(root):
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)


def anchor(index):
    return 'source-'+str(index)


def attach_tail(node):
    parent = node.getparent()
    previous = node.getprevious()
    if node.tail:
        if previous is not None:
            previous.tail = (previous.tail or '')+node.tail
        else:
            parent.text = (parent.text or '')+node.tail
    node.tail = None
    parent.remove(node)


def safe_style(value):
    allowed = {
        'text-align': r'left|right|start|end|center|justify',
        'writing-mode': r'horizontal-tb|vertical-rl|vertical-lr',
        'text-combine-upright': r'all|none',
        'text-indent': r'-?\d{1,2}(?:\.\d+)?(?:em|rem|px|%)|0',
        'white-space': r'normal|pre|pre-wrap|pre-line',
        'vertical-align': r'sub|super|middle|baseline|top|bottom',
    }
    safe = []
    for part in value.split(';'):
        key, _, entry = part.partition(':')
        key, entry = key.strip().lower(), entry.strip().lower()
        if key in allowed and re.fullmatch(allowed[key],entry):
            safe.append(key+': '+entry)
    return '; '.join(safe)


def safe_svg_attribute(key, value):
    if key in ('viewBox','preserveAspectRatio','width','height','x','y','x1','y1','x2','y2','d','points',
               'cx','cy','r','rx','ry','fill','stroke','opacity','stroke-width','transform','version'):
        return len(value) < 250_000 and not re.search(r'[<>\\]|url\s*\(', value, re.I)
    return False


def svg_asset(raw):
    from svg_policy import validate
    return validate(raw)


def _title_nodes(nodes, chapters, headings, translated):
    """Find a single proven title per section before replacing any text."""
    found = {}
    for i,chapter in enumerate(chapters):
        key = chapter['id']
        if chapter['role'] in ('contents','publication','illustration'):
            continue
        start = chapter['node']
        end = chapters[i+1]['node'] if i+1<len(chapters) else len(nodes)
        title = ''.join(chapter['title'].split())
        for n in range(max(start,1),end):
            if n not in translated:
                continue
            node = nodes[n]
            tag = epub.local(node)
            if not text(node).strip():
                continue
            if (tag in ('h1','h2','h3','h4','h5','h6') or n in headings or
                    (n==start and title and ''.join(text(node).split())==title)):
                found[n] = key
            # A later subtitle never becomes the title of a text-only chapter.
            break
    return found


def _heading_targets(nodes, titles, roots, doc, targets):
    """Prove the link destination against the original heading before replacing it."""
    for index,key in titles.items():
        name=normalized(text(nodes[index]))
        targets[doc,index]=(key,name)
        # A container or empty anchor directly before a heading may point
        # to that heading. Never step back through other visible text.
        for previous in range(index-1,max(0,index-4),-1):
            node=nodes[previous]
            if text(node).strip() and not any(node is parent for parent in nodes[index].iterancestors()):
                break
            if (node.tail or '').strip():
                break
            targets.setdefault((doc,previous),(key,name))
        if roots.get(key)==0:
            targets[doc,0]=(key,name)


def _navigation_label(row, sections, edits, translated, translated_only, warnings):
    key=row['section']
    original=row['label']
    if row.get('fallback'):
        return sections[key]
    manual='title' in edits.get(key,{})
    if not manual and not translated_only:
        return original
    # A group may link to the first child for convenience. Its own name
    # belongs to the group, even if the first chapter has a manual title.
    if row['children'] and not row['matches'] and not row['redirected']:
        return original
    if manual and (row['matched_target'] or row['section_start'] or row['redirected']):
        return sections[key]
    if key in translated and (row['matched_target'] or row['redirected']):
        return sections[key]
    if translated_only and original:
        warnings.append(dict(label=original,target=row['target']))
    return original


def _tidy_txt(body):
    """Keep one inter-paragraph scene gap. Only unanchored TXT padding is disposable."""
    removed = 0
    pending = []
    previous = None
    for node in [*body,None]:
        if (node is not None and epub.local(node)=='p' and not len(node) and not node.get('id')
                and 'workshop-blank' in node.get('class','').split()
                and not (node.text or '').strip() and not (node.tail or '').strip()):
            pending.append(node)
            continue
        if pending:
            keep = (previous is not None and node is not None and
                    epub.local(previous) not in ('h1','h2','h3','h4','h5','h6') and
                    epub.local(node) not in ('h1','h2','h3','h4','h5','h6'))
            for spacer in pending[int(keep):]:
                attach_tail(spacer)
                removed += 1
            pending.clear()
        previous = node
    return removed


def export(data, source, layout, title, edition_id):
    if epub.digest(data) != source['sha256']:
        raise epub.EpubError('原文版本校驗失敗')
    resources = epub.container(data, lazy=True)
    try:
        return _export(resources, source, layout, title, edition_id)
    finally:
        resources.close()


def _export(resources, source, layout, title, edition_id, *, read_body=None, translations=None, supplements=(), joins=None):
    import formatter
    is_text = source.get('source_format')=='txt'
    chapters = {c['id']:c for c in source['chapters']}
    chapter_edits, image_edits = layout['chapters'], dict(layout['images'])
    front=[]
    external={i['resource']:i['raw'] for i in supplements}
    for item in supplements:
        image_edits[item['id']]=item['operation']
    hidden,omitted = formatter.effective(source,layout)
    documents = [d for d in source['documents'] if d['role'] != 'navigation' and d['id'] not in hidden]
    paths = {d['id']:f'chapter-{d["ordinal"]+1:04}.xhtml' for d in documents}
    translated_only = translations is not None and layout.get('_translated_only',False)
    translated_titles,heading_targets,title_warnings=set(),{},[]
    sections = {c['id']:chapter_edits.get(c['id'], {}).get('title', c['title']) for c in source['chapters']}
    relevant = defaultdict(set)
    for d in documents:
        relevant[d['id']].update(d['anchors'].values())
    for c in chapters.values():
        relevant[c['document']].add(c['node'])
    for entry in source['toc']:
        if entry['section'] in chapters:
            relevant[chapters[entry['section']]['document']].add(entry['node'])
    for operation in image_edits.values():
        if operation['placement'] in ('before', 'after'):
            relevant[operation['document']].add(operation['node'])
    source_images = defaultdict(list)
    incoming = defaultdict(lambda:defaultdict(list))
    for occurrence in source['images']:
        source_images[occurrence['document']].append(occurrence)
    media, resource_names, moves, placements = {}, {}, {}, {}
    source_audit, section_map, excluded_paragraphs = [], {}, []
    appendix = []
    creators=source.get('creators')
    if creators is None:
        _,metadata,_,_=package(resources)
        creators=[n.text.strip() for n in metadata.xpath('//*[local-name()="metadata"]/*[local-name()="creator"]') if n.text and n.text.strip()]

    def media_path(path):
        if not path or (path not in external and path not in resources):
            raise epub.EpubError('書內有須先修復或明確隱藏的缺漏圖片')
        if path in resource_names:
            return resource_names[path]
        raw = external[path] if path in external else resources[path]
        mime = image_type(raw)
        if not mime and path.lower().endswith('.svg'):
            raw, mime = svg_asset(raw), 'image/svg+xml'
        if not mime:
            raise epub.EpubError('標準版不支援圖片格式：'+path)
        extension = {'image/png':'png','image/jpeg':'jpg','image/gif':'gif','image/webp':'webp','image/svg+xml':'svg'}[mime]
        digest = epub.digest(raw)
        name = 'media/'+digest+'.'+extension
        media.setdefault(name,(raw,mime))
        resource_names[path] = name
        return name

    for occurrence in [*source['images'],*supplements]:
        ident = occurrence['id']
        operation = image_edits.get(ident, {'placement':'original'})
        action = operation['placement']
        if occurrence['document'] in hidden:
            placements[ident] = {'placement':'hidden_document'}
            continue
        if action == 'hidden':
            placements[ident] = {'placement':'hidden'}
            moves[ident] = action
            continue
        image = media_path(occurrence['resource'])
        placement = {'placement':action, 'asset':image, 'fragment':'image-'+ident, 'sha256':occurrence['sha256']}
        placements[ident] = placement
        if action=='front':
            front.append(occurrence)
            placement['path']=paths[documents[0]['id']]
        elif action == 'appendix':
            appendix.append(occurrence)
            placement['path'] = 'illustrations.xhtml'
        elif action in ('before','after'):
            target = operation['document']
            if target not in paths:
                raise epub.EpubError('插圖目標位於隱藏或不存在的文件')
            incoming[target][operation['node']].append((action,occurrence))
            placement['path'] = paths[target]
        else:
            placement['path'] = paths[occurrence['document']]
        if action != 'original':
            moves[ident] = action

    def insert_image(parent, occurrence, sibling=None, after=False):
        figure = ET.Element(HTML+'figure', attrib={'id':'image-'+occurrence['id']})
        src = resource_names[occurrence['resource']]
        ET.SubElement(figure, HTML+'img', src=src, alt=occurrence['alt'])
        if sibling is None:
            parent.append(figure)
        elif after:
            sibling.addnext(figure)
            figure.tail, sibling.tail = sibling.tail, None
        else:
            sibling.addprevious(figure)
        return figure

    links = PublicationLinks(resources,source,documents,paths,media_path)
    output_docs = {}
    reading_map = {}
    for d in documents:
        path = d['path']
        body=read_body(path) if read_body else content(resources,path)[1]
        nodes = list(body.iter())
        if body_hash(body) != d['sha256']:
            raise epub.EpubError('原始正文位置已改變：'+path)
        excluded = set(omitted.get(d['id'],()))
        expected_hash = d['sha256']
        expected_text_hash = d.get('text_sha256')
        if expected_text_hash and exact_text_hash(body)!=expected_text_hash:
            raise epub.EpubError('TXT 的換行或空白已改變：'+path)
        cuts,spacers=formatter.plan_document(source,layout,body,path)
        newline=set()
        for index,bounds in cuts.items():
            if is_text and text(nodes[index]).endswith('\n'):
                newline.add(index)
            formatter.apply_cut(nodes[index],bounds)
        outside = set()
        if '_volume_ranges' in d:
            from volume_publication import trim
            outside = trim(body, nodes, d)
            excluded.difference_update(outside)
            spacers = spacers - outside
        if cuts or outside:
            expected_hash=body_hash(body)
            if expected_text_hash:
                expected_text_hash=exact_text_hash(body)
        excluded.update(spacers-relevant[d['id']])
        if excluded:
            projected = deepcopy(body)
            # Original indices remain stable when another volume shares this XHTML.
            originals = {node:i for i,node in enumerate(nodes)}
            projected_nodes = {originals[node]:copy for node,copy in zip(body.iter(),projected.iter())}
            for index in sorted(excluded):
                if not 0 < index < len(nodes) or paragraph_exclusion(nodes[index]) or index in relevant[d['id']] or index in d.get('heading_nodes',[]):
                    raise epub.EpubError('段落包含受保護內容或無法定位：'+path)
                node = nodes[index]
                if index not in spacers:
                    excluded_paragraphs.append({'path':path,'node':index,'sha256':epub.digest(text(node).encode())})
                attach_tail(projected_nodes[index])
            expected_hash = body_hash(projected)
            if expected_text_hash:
                expected_text_hash = exact_text_hash(projected)
        document_sections = [chapters[id] for id in d['sections']]
        first = document_sections[0]
        language = chapter_edits.get(first['id'],{}).get('language',first['language'])
        if language == 'und':
            language = layout.get('_original_language',layout['language'])
        original_language = language
        if translated_only:
            language = 'zh-Hant'
        root, placeholder = xhtml(sections[first['id']],language)
        omitted_nodes = {nodes[i] for i in excluded}
        image_nodes = {o['node']:o for o in source_images[d['id']]}
        has_svg = False
        for index,node in enumerate(nodes):
            if index in outside:
                continue
            tag = epub.local(node)
            if not tag:
                continue
            if index in excluded:
                attach_tail(node)
                continue
            original_attrib = dict(node.attrib)
            node.attrib.clear()
            is_svg = ET.QName(node).namespace == SVG or tag == 'svg'
            if is_svg:
                has_svg = True
                if tag in ('foreignObject','animate','animateTransform','set'):
                    raise epub.EpubError('內嵌 SVG 含無法安全保存的內容：'+path)
                node.tag = SVG_TAG+tag
                for attr,value in original_attrib.items():
                    if safe_svg_attribute(attr,value):
                        node.set(attr,value)
            else:
                node.tag = HTML+tag
                for attr in ('lang', XML_LANG, 'dir', 'title', 'alt', 'colspan','rowspan','scope', 'width','height',
                             'value', 'start', 'reversed', 'cite', 'datetime', '{'+EPUB_NS+'}type'):
                    if attr in original_attrib and attr != 'cite':
                        node.set(attr,original_attrib[attr])
                if tag in ('a','area') and original_attrib.get('href'):
                    href = original_attrib['href']
                    if not excluded or not any(parent in omitted_nodes for parent in node.iterancestors()):
                        target = links.resolve(path,href)
                        if target is not None:
                            node.set('href',target)
                classes = []
                old_classes = set(original_attrib.get('class','').lower().split())
                if old_classes & {'tcy','tate-chu-yoko','text-combine-upright'}:
                    classes.append('workshop-tcy')
                if old_classes & {'em-sesame','emphasis','sesame'}:
                    classes.append('workshop-emphasis')
                is_blank = tag=='p' and not ''.join(node.itertext()).strip() and all(epub.local(c) in ('br','span') for c in node.iterdescendants())
                if index in newline:
                    classes.append('workshop-line-end')
                if is_blank and is_text:
                    classes.append('workshop-blank')
                if is_blank and layout['collapse_spaces']:
                    # Keep a visible anchor target if this paragraph has a link destination.
                    if index not in relevant[d['id']]:
                        classes.append('workshop-collapsed')
                if tag == 'p' and ('text-align:center' in original_attrib.get('style','').replace(' ','') or any('center' in c for c in old_classes)):
                    classes.append('workshop-no-indent')
                if classes:
                    node.set('class',' '.join(classes))
                style = safe_style(original_attrib.get('style',''))
                if style:
                    node.set('style',style)
                # Linked styles and resource-loading HTML are excluded from source markup.
                if tag in ('link','base','meta','audio','video','source','track','form','input','button','style'):
                    node.tag = HTML+'span'
            if index in relevant[d['id']]:
                node.set('id',anchor(index))
            if index in image_nodes:
                occurrence = image_nodes[index]
                if occurrence['id'] in moves:
                    # Preserve a link/heading anchor even when this occurrence moves.
                    if index in relevant[d['id']]:
                        marker = ET.Element(node.tag, attrib={'id':anchor(index)})
                        marker.tag = SVG_TAG+'g' if is_svg else HTML+'span'
                        node.addprevious(marker)
                    attach_tail(node)
                    continue
                occurrence_id = occurrence['id']
                resource = resource_names[occurrence['resource']]
                node.set(XLINK_HREF if is_svg else 'src',resource)
                if not is_svg and not node.get('alt'):
                    node.set('alt',occurrence['alt'])
                fragment = node.get('id') or ('image-'+occurrence_id)
                node.set('id',fragment)
                placements[occurrence_id]['fragment'] = fragment
        for occurrence in source_images[d['id']]:
            if occurrence['id'] in moves and occurrence['format'] == 'svg' and not occurrence['complex_svg']:
                image_node = nodes[occurrence['node']]
                for svg in nodes:
                    if epub.local(svg) == 'svg' and not ''.join(svg.itertext()).strip() and not any(epub.local(n) == 'image' for n in svg.iterdescendants()) and svg.getparent() is not None and not svg.get('id'):
                        attach_tail(svg)
        if d is documents[0]:
            for occurrence in reversed(front):
                body.insert(0,insert_image(body,occurrence))
        for node_index, operations in incoming[d['id']].items():
            if not 0 < node_index < len(nodes) or epub.local(nodes[node_index]) not in ('p','h1','h2','h3','h4','h5','h6','div','blockquote','li','dd','figcaption'):
                raise epub.EpubError('找不到可定位的插圖段落')
            target = nodes[node_index]
            last_after = target
            for action,occurrence in operations:
                if action == 'before':
                    insert_image(target.getparent(),occurrence,target)
                else:
                    last_after = insert_image(target.getparent(),occurrence,last_after,True)
        for chapter in document_sections:
            chapter_id = chapter['id']
            node_index = chapter['node']
            if not translated_only and chapter_id in chapter_edits and 'language' in chapter_edits[chapter_id] and node_index:
                lang = chapter_edits[chapter_id]['language']
                nodes[node_index].set(XML_LANG,'und' if lang == 'mixed' else lang)
                nodes[node_index].set('lang','und' if lang == 'mixed' else lang)
            section_map[chapter_id] = {'document':d['id'],'path':paths[d['id']], 'fragment':anchor(node_index)}
        if layout['standard_indent']:
            body.set('class',((body.get('class') or '')+' workshop-indent').strip())
        if is_text:
            body.set('class',((body.get('class') or '')+' workshop-txt').strip())
        if translated_only:
            epub.set_language(body,'zh-Hant',nested=True)
        root.replace(placeholder,body)
        ET.cleanup_namespaces(root)
        generated = xml_bytes(root)
        check = epub.xml(generated).find(HTML+'body')
        if body_hash(check) != expected_hash:
            raise epub.EpubError('正文回讀與整理設定不一致：'+path)
        if expected_text_hash and exact_text_hash(check)!=expected_text_hash:
            raise epub.EpubError('TXT 成品的換行或空白未通過校驗：'+path)
        trimmed=0
        if translations is not None and path in translations:
            # Work from the sanitized tree so moved media and rewritten links stay local.
            selected=translations.pop(path)
            joined_nodes={}
            titles=(_title_nodes(nodes,document_sections,set(d.get('heading_nodes',())),
                                 selected) if translated_only else {})
            _heading_targets(nodes,titles,{c['id']:c['node'] for c in document_sections},
                             d['id'],heading_targets)
            for index,(part,value,bilingual) in selected.items():
                if index in excluded or index in outside or not 0<index<len(nodes):
                    raise epub.EpubError('譯文位置已排除或不存在')
                node=nodes[index]
                if bilingual:
                    source_lang = next((n.get(XML_LANG) or n.get('lang') for n in [node,*node.iterancestors()]
                                        if n.get(XML_LANG) or n.get('lang')),original_language)
                    epub.set_language(node,source_lang)
                    clone=deepcopy(node)
                    clone.tail=None
                    for child in clone.iter():
                        child.attrib.pop('id',None)
                    node.addnext(clone)
                    node=clone
                current,mapping=epub.tokenize(node,part['id'],protect_fallback='coverage' in source)
                if current!=part['source_text']:
                    import manuscript
                    removed=manuscript.removed_images(part,source,layout)
                    remaining=[k for k in part['mapping'] if k not in removed]
                    if not removed or len(remaining)!=len(mapping):
                        raise epub.EpubError('行內格式或文字已改變，請檢查此段的圖位與譯稿')
                    # Use sanitized tags in the same order, skipping only explicitly moved images.
                    renumber=dict(zip(remaining,mapping))
                    expected=re.sub(r'\[\[[a-f0-9]{8}:\d+\]\]',lambda m:renumber.get(m[0],''),part['source_text'])
                    if expected!=current:
                        raise epub.EpubError('行內圖位與文字不符')
                    mapping={t:mapping[renumber[t]] if t in renumber else '' for t in part['mapping']}
                selected_part=dict(part,mapping=mapping)
                epub.replace_inner(node,selected_part,value)
                if ''.join(node.itertext())!=epub.translation_text(selected_part,value):
                    raise epub.EpubError('成品正文與選稿不符')
                epub.set_language(node,'zh-Hant',nested=True)
                if joins and path in joins:
                    joined_nodes[part['id']]=node
                if index in titles and 'title' not in chapter_edits.get(titles[index],{}):
                    title_value=' '.join(text(node).split())
                    if title_value:
                        key = titles[index]
                        sections[key] = chapter_labels.translated(chapters[key]['title'], title_value)
                        translated_titles.add(titles[index])
            if translated_only:
                root.find(HTML+'head/'+HTML+'title').text=sections[first['id']]
                if is_text and layout.get('clean_spacing') and path not in source.get('formatter',{}).get('verbatim',()):
                    trimmed=_tidy_txt(body)
            if joins and path in joins:
                import joined_publication
                joined_publication.apply(body, joins.pop(path), joined_nodes)
            expected_hash=body_hash(body)
            if expected_text_hash:
                expected_text_hash=exact_text_hash(body)
            generated=xml_bytes(root)
        output_docs[paths[d['id']]] = (generated, has_svg, d['linear'])
        reading_map['EPUB/'+paths[d['id']]] = {'title':sections[first['id']], 'role':d['role'], 'language':language}
        source_audit.append({'path':path,'output':paths[d['id']],'sha256':expected_hash,'source_sha256':d['sha256']})
        if expected_text_hash:
            reading_map['EPUB/'+paths[d['id']]]['source_format']='txt'
            source_audit[-1]['text_sha256']=expected_text_hash
            if trimmed:
                source_audit[-1]['trimmed_blank_lines']=trimmed
    if joins:
        raise epub.EpubError('合併段落找不到可核對的選稿或來源文件，請檢查排版')
    if links.notes:
        root,body = xhtml('原書註腳','und')
        body.extend(links.notes.values())
        output_docs['notes.xhtml'] = (xml_bytes(root),False,False)
        reading_map['EPUB/notes.xhtml'] = {'title':'原書註腳','role':'notes','language':'und'}
    if appendix:
        root,body = xhtml('插圖附錄',layout['language'])
        for occurrence in appendix:
            insert_image(body,occurrence)
        output_docs['illustrations.xhtml'] = (xml_bytes(root),False,True)
        reading_map['EPUB/illustrations.xhtml'] = {'title':'插圖附錄','role':'illustration','language':layout['language']}
    if not output_docs:
        raise epub.EpubError('至少保留一份正文或圖片文件才能匯出')
    root, body = xhtml('目錄',layout['language'])
    nav = ET.SubElement(body, HTML+'nav', {'{'+EPUB_NS+'}type':'toc', 'id':'toc'})
    ET.SubElement(nav,HTML+'h1').text = '目錄'
    root_list = ET.SubElement(nav,HTML+'ol')
    listed = set()
    toc_root, ancestry = [], []
    position = {d['id']:d['ordinal'] for d in documents}
    for order,entry in enumerate(source['toc']):
        target_id = layout['toc'].get(entry['section_key'], entry['section'])
        mapped = section_map.get(target_id)
        if not mapped:
            continue
        point=(position[mapped['document']], chapters[target_id]['node'],order)
        for category in entry.get('categories',()):
            depth=category['depth']
            if depth<len(ancestry) and ancestry[depth].get('group')==category['id']:
                continue
            ancestry=ancestry[:depth]
            group=dict(pos=point,group=category['id'],label=category['label'],children=[])
            (ancestry[-1]['children'] if ancestry else toc_root).append(group)
            ancestry.append(group)
        ancestry=ancestry[:entry['depth']]
        redirected=entry['section_key'] in layout['toc']
        original_target=target_id == entry['section']
        fragment=anchor(entry['node']) if original_target else mapped['fragment']
        target=mapped['path']+'#'+fragment
        heading=heading_targets.get((mapped['document'],entry['node'])) if original_target else None
        label=entry['label'] or sections[target_id]
        matches=normalized(label)==(heading[1] if heading else normalized(chapters[target_id]['title']))
        if heading and matches and not redirected:
            target_id=heading[0]
        proven=bool(heading and heading[0]==target_id and
                    (entry['status']=='valid' or matches))
        item=dict(pos=point,target=target,label=label,section=target_id,children=[],
                  matches=matches,matched_target=proven,redirected=redirected,
                  section_start=entry['node']==chapters[target_id]['node'])
        (ancestry[-1]['children'] if ancestry else toc_root).append(item)
        ancestry.append(item)
        listed.add(target_id)

    def bounds(item):
        points = [item['pos'][:2]]
        for child in item['children']:
            points.extend(bounds(child))
        return min(points),max(points)

    def insert_fallback(items,item):
        point = item['pos'][:2]
        for parent in items:
            if parent['children']:
                first,last = bounds(parent)
                if first <= point <= last:
                    insert_fallback(parent['children'],item)
                    return
        items.append(item)

    for d in documents:
        for chapter_id in d['sections']:
            if chapter_id in listed:
                continue
            mapped = section_map[chapter_id]
            insert_fallback(toc_root,{'pos':(d['ordinal'],chapters[chapter_id]['node'],len(source['toc'])),
                                      'target':mapped['path']+'#'+mapped['fragment'],'label':sections[chapter_id],
                                      'section':chapter_id,'children':[],'fallback':True})

    def write_toc(listing,items):
        for row in sorted(items,key=lambda item:(bounds(item)[0],item['pos'][2])):
            item = ET.SubElement(listing,HTML+'li')
            if 'group' in row:
                ET.SubElement(item,HTML+'span').text=row['label']
            else:
                label=_navigation_label(row,sections,chapter_edits,translated_titles,translated_only,title_warnings)
                ET.SubElement(item,HTML+'a',href=row['target']).text=label
            if row['children']:
                write_toc(ET.SubElement(item,HTML+'ol'),row['children'])

    write_toc(root_list,toc_root)
    if appendix:
        ET.SubElement(ET.SubElement(root_list,HTML+'li'),HTML+'a', href='illustrations.xhtml').text = '插圖附錄'
    nav_bytes = xml_bytes(root)
    cover = media_path(source['cover']) if source['cover'] else None
    package_root = ET.Element('{'+OPF+'}package', nsmap={None:OPF, 'dc':DC}, attrib={'version':'3.0', 'unique-identifier':'workshop-id'})
    meta = ET.SubElement(package_root,'{'+OPF+'}metadata')
    ET.SubElement(meta,'{'+DC+'}identifier',id='workshop-id').text = 'urn:uuid:'+edition_id
    ET.SubElement(meta,'{'+DC+'}title').text = title
    for creator in creators:
        ET.SubElement(meta,'{'+DC+'}creator').text=creator
    # Credit the contributors without reintroducing a scanner's banner into prose.
    contributors=set()
    for group in formatter.applied(source,layout):
        if group['kind']=='credits':
            for item in group['items']:
                for line in item['text'].splitlines():
                    value=line.strip()
                    if formatter.staff(value) and not value.startswith(('論壇','论坛','發布','发布')) and value not in contributors:
                        ET.SubElement(meta,'{'+DC+'}contributor').text=value
                        contributors.add(value)
    ET.SubElement(meta,'{'+DC+'}language').text = layout['language'] if layout['language'] != 'mixed' else 'und'
    ET.SubElement(meta,'{'+OPF+'}meta',property='dcterms:modified').text = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    manifest = ET.SubElement(package_root,'{'+OPF+'}manifest')
    spine = ET.SubElement(package_root,'{'+OPF+'}spine')
    if source['direction'] in ('ltr','rtl'):
        spine.set('page-progression-direction',source['direction'])
    item_tag = '{'+OPF+'}item'
    ET.SubElement(manifest,item_tag,id='nav',href='nav.xhtml',attrib={'media-type':'application/xhtml+xml','properties':'nav'})
    ET.SubElement(manifest,item_tag,id='styles',href='style.css',attrib={'media-type':'text/css'})
    for index,(path,(_,has_svg,linear)) in enumerate(output_docs.items()):
        ident = 'chapter-'+str(index+1)
        item = ET.SubElement(manifest,item_tag,id=ident,href=path,attrib={'media-type':'application/xhtml+xml'})
        if has_svg:
            item.set('properties','svg')
        ref = ET.SubElement(spine,'{'+OPF+'}itemref',idref=ident)
        if not linear:
            ref.set('linear','no')
    for index,(path,(_,mime)) in enumerate(media.items()):
        item = ET.SubElement(manifest,item_tag,id='image-'+str(index+1),href=path,attrib={'media-type':mime})
        if path == cover:
            item.set('properties','cover-image')
    output = io.BytesIO()
    entries = {'META-INF/container.xml':b'<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="EPUB/package.opf" media-type="application/oebps-package+xml"/></rootfiles></container>',
               'EPUB/package.opf':xml_bytes(package_root), 'EPUB/nav.xhtml':nav_bytes, 'EPUB/style.css':LAYOUT_CSS.encode()}
    entries.update({'EPUB/'+path: value[0] for path,value in output_docs.items()})
    entries.update({'EPUB/'+path: value[0] for path,value in media.items()})
    with zipfile.ZipFile(output,'w') as archive:
        archive.writestr('mimetype',b'application/epub+zip',compress_type=zipfile.ZIP_STORED)
        for name,raw in entries.items():
            compression = zipfile.ZIP_STORED if is_text else zipfile.ZIP_DEFLATED
            archive.writestr(name,raw,compress_type=compression)
    epub_bytes = output.getvalue()
    publication=verify(epub_bytes, source_audit, placements)
    return epub_bytes, {'publication':publication,'chapters':reading_map,'sections':section_map,'illustrations':placements,'source_documents':source_audit,
                        'hidden_documents':[d['path'] for d in source['documents'] if d['id'] in hidden], 'hidden_paragraphs':excluded_paragraphs,
                        'preserved_toc_labels':title_warnings,
                        'unresolved_toc':[e['label'] for e in source['toc'] if e['status']=='unresolved' and e['section_key'] not in layout['toc']],
                        **links.report()}


def verify(data, source_documents, placements):
    resources = epub.container(data,lazy=True)
    try:
        opf, metadata, manifest, spine = package(resources)
        if metadata.get('version') != '3.0':
            raise epub.EpubError('整理成品不是 EPUB 3')
        expected = {'EPUB/'+doc['output']:doc for doc in source_documents}
        present,images = {},{}
        internal_links = []
        for d in spine:
            path = d['path']
            _,body = content(resources,path)
            if path in expected:
                document = expected[path]
                if body_hash(body) != document['sha256']:
                    raise epub.EpubError('成品正文校驗失敗：'+path)
                if document.get('text_sha256') and exact_text_hash(body)!=document['text_sha256']:
                    raise epub.EpubError('成品換行及空白校驗失敗：'+path)
            ids = [n.get('id') for n in body.iter() if n.get('id')]
            if len(ids) != len(set(ids)):
                raise epub.EpubError('成品片段識別碼重複：'+path)
            present[path] = set(ids)
            for node in body.iter():
                if epub.local(node) in ('a','area') and node.get('href') and not EXTERNAL.match(node.get('href')):
                    internal_links.append((path,node.get('href')))
                if epub.local(node) in ('img','image'):
                    ident = node.get('id') or node.getparent().get('id')
                    href = node.get('src') or node.get(XLINK_HREF)
                    if not ident or not href:
                        raise epub.EpubError('成品插圖缺少位置或資源')
                    images[path,ident] = reference(path,href)[0]
        media = {item['path'] for item in manifest.values() if item['media'].startswith('image/')}
        hashes = {}
        for item in manifest.values():
            if item['path'] not in media:
                continue
            if item['path'] not in resources:
                raise epub.EpubError('成品缺少插圖資源')
            raw=resources[item['path']]
            hashes[item['path']]=epub.digest(raw)
            if item['media']=='image/svg+xml':
                svg_asset(raw)
            elif image_type(raw)!=item['media']:
                raise epub.EpubError('成品圖片格式與清單不符')
        for source_path, href in internal_links:
            path,fragment = reference(source_path,href)
            if path in media and not fragment:
                continue
            if path not in present or (fragment and fragment not in present[path]):
                raise epub.EpubError(f'成品連結無法定位：{source_path} → {href}')
        if [d['path'] for d in spine if d['path'] in expected] != list(expected):
            raise epub.EpubError('成品閱讀順序或來源文件不完整')
        _,nav = content(resources,'EPUB/nav.xhtml')
        toc=0
        for node in nav.iter():
            if epub.local(node)=='a':
                toc+=1
                path,fragment = reference('EPUB/nav.xhtml',node.get('href'))
                if path not in present or (fragment and fragment not in present[path]):
                    raise epub.EpubError('成品有無法定位的目錄連結')
        for image in placements.values():
            if image['placement'] in ('hidden','hidden_document'):
                continue
            path = 'EPUB/'+image['path']
            image_path = 'EPUB/'+image['asset']
            if images.get((path,image['fragment'])) != image_path or image_path not in resources:
                raise epub.EpubError('成品插圖位置或資源校驗失敗')
            if image_path not in hashes or hashes[image_path] != image['sha256']:
                raise epub.EpubError('成品插圖與原始資源內容不一致')
        visible = sum(image['placement'] not in ('hidden','hidden_document') for image in placements.values())
        if len(images) != visible:
            raise epub.EpubError('成品插圖出現次數與預覽不一致')
        if expected and not toc:
            raise epub.EpubError('成品缺少可定位的目錄')
        return dict(documents=len(spine),toc=toc,navigation='toc',
                    anchors=sum(map(len,present.values())),links=len(internal_links),
                    assets=len(hashes),illustrations=visible,asset_inventory=hashes)
    finally:
        resources.close()
