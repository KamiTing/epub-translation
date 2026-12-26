"""Bounded EPUB container handling. Never extracts files to user-controlled paths."""
import hashlib,html,io,posixpath,re,uuid,zipfile,copy
from collections import OrderedDict
from threading import Lock
from urllib.parse import unquote
from lxml import etree as ET
from segmentation import group_units,split_parts

class EpubError(ValueError): pass
MAX_TOTAL=256*1024*1024
def digest(data):return hashlib.sha256(data).hexdigest()
LEGACY_DECLARATIONS = (
    (b'html', b'-//W3C//DTD XHTML 1.1//EN', b'http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd'),
    (b'ncx', b'-//NISO//DTD ncx 2005-1//EN', b'http://www.daisy.org/z3986/2005/ncx-2005-1.dtd'),
)
_XML_PREAMBLE = br'^((?:\xef\xbb\xbf)?\s*)((?:<\?xml[^?]*\?>\s*)?)'
_LEGACY_DTD = re.compile(
    _XML_PREAMBLE + br'<!DOCTYPE\s+(html|ncx)\s+PUBLIC\s+(["\'])([^"\']+)\4\s+(["\'])([^"\']+)\6\s*>'
)
_HTML_DOCTYPE = re.compile(_XML_PREAMBLE + br'<!DOCTYPE\s+html\s*>', re.I)

def xml(data):
    # Recognize complete, inert declarations before XML parsing. Never load a DTD.
    known = _LEGACY_DTD.match(data)
    if known and (known[3], known[5], known[7]) in LEGACY_DECLARATIONS:
        data = known[1] + known[2] + data[known.end():]
    else:
        data = _HTML_DOCTYPE.sub(br'\1\2', data, count=1)
    if re.search(br'<!\s*(DOCTYPE|ENTITY)',data,re.I):raise EpubError('不支援 DTD／外部實體')
    node=ET.fromstring(data,ET.XMLParser(resolve_entities=False,load_dtd=False,no_network=True,recover=False,huge_tree=False))
    if node.getroottree().docinfo.doctype:raise EpubError('不支援 DTD／外部實體')
    return node
def local(node):return ET.QName(node).localname if isinstance(node.tag,str) else ''
def check_content(tree):
    for node in tree.iter():
        if local(node).lower() in ('script','iframe','object','embed'):
            raise EpubError('Demo 拒絕含主動內容的 EPUB')
        if any(ET.QName(key).localname.lower().startswith('on') for key in node.attrib):
            raise EpubError('EPUB 包含事件腳本')

def resolve(base,href):
    href=unquote(href.split('#')[0])
    if re.match(r'^[a-zA-Z][a-zA-Z0-9+.-]*:',href) or '\\' in href or href.startswith('/') or any(ord(c)<32 for c in href):raise EpubError('無效的 EPUB 資源路徑')
    path=posixpath.normpath(posixpath.join(posixpath.dirname(base),href))
    if path=='..' or path.startswith('../'):raise EpubError('EPUB 路徑越界')
    return path
class ValidatedResources:
    def __init__(self,data,names):self.archive=zipfile.ZipFile(io.BytesIO(data));self.names=set(names)
    def __contains__(self,key):return key in self.names
    def __getitem__(self,key):
        if key not in self.names:raise KeyError(key)
        return self.archive.read(key)
    def close(self):self.archive.close()

def container(data,lazy=False):
    if len(data)>128*1024*1024:raise EpubError('Demo 原檔上限 128 MiB')
    result={};seen=set();total=0
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if len(z.infolist())>10000:raise EpubError('ZIP 項目過多')
        for item in z.infolist():
            name=item.filename;norm=posixpath.normpath(name)
            if '\\' in name or ':' in name or name.startswith('/') or norm.startswith('../') or any(p in ('..','') for p in name.rstrip('/').split('/')):raise EpubError('ZIP 包含不安全路徑')
            if norm.casefold() in seen:raise EpubError('ZIP 包含重複資源名稱')
            seen.add(norm.casefold())
            if item.flag_bits&1 or ((item.external_attr>>16)&0o170000)==0o120000:raise EpubError('不支援加密或連結資源')
            if item.is_dir():continue
            if item.file_size>32*1024*1024 or item.file_size>max(1,item.compress_size)*300:raise EpubError('ZIP 資源超出配額')
            with z.open(item) as f:raw=f.read(min(32*1024*1024+1,MAX_TOTAL-total+1))
            total+=len(raw)
            if len(raw)!=item.file_size or total>MAX_TOTAL:raise EpubError('ZIP 解壓大小超出配額')
            result[name]=raw if not lazy or name=='mimetype' else None
    if result.get('mimetype')!=b'application/epub+zip':raise EpubError('不是支援的 EPUB')
    if 'META-INF/encryption.xml' in result:raise EpubError('Demo 尚不支援加密／字型混淆 EPUB')
    return ValidatedResources(data,result) if lazy else result
# Only successful, complete validations can populate this small index.
# Keep names, never user files, open handles or decoded image bytes.
_image_indexes=OrderedDict()
_image_lock=Lock()


def image_resource(data,resource):
    if not isinstance(resource,str) or not resource or len(resource)>2000 or resolve('',resource)!=resource:
        raise EpubError('圖片資源路徑無效')
    if len(data)>128*1024*1024:
        raise EpubError('原檔上限 128 MiB')
    if not isinstance(data,bytes):
        data=bytes(data)
    key=digest(data)
    with _image_lock:
        names=_image_indexes.get(key)
        if names is not None:
            _image_indexes.move_to_end(key)
    if names is None:
        resources=container(data,lazy=True)
        try:
            names=frozenset(resources.names)
            if resource not in names:raise EpubError('書內圖片不存在')
            raw=resources[resource]
        finally:
            resources.close()
        if sum(map(len,names))<=500000:
            with _image_lock:
                _image_indexes[key]=names
                if len(_image_indexes)>4:
                    _image_indexes.popitem(last=False)
        return raw
    if resource not in names:raise EpubError('書內圖片不存在')
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return archive.read(resource)


def inner(node):
    return (html.escape(node.text or '',quote=False)+''.join(ET.tostring(c,encoding='unicode',with_tail=True) for c in node))
def tokenize(node,uid,*,protect_fallback=False):
    raw=inner(node);mapping={};prefix='[['+uid[:8]+':'
    if prefix in raw:raise EpubError('來源與格式標記碰撞')
    def protect(match):
        key=prefix+str(len(mapping))+']]';mapping[key]=match.group(0);return key
    # Ruby readings and images are trusted immutable objects, not translatable prose.
    if protect_fallback:
        # A self-closing <rt/> must never capture the next ruby's base text.
        raw=re.sub(r'<((?:[\w.-]+:)?(?:rt|rp))(?=\s|>)[^>]*(?<!/)>.*?</\1\s*>',protect,raw,flags=re.S)
    else:
        raw=re.sub(r'<(?:\w+:)?rt\b[^>]*>.*?</(?:\w+:)?rt\s*>',protect,raw,flags=re.S)
    raw=re.sub(r'<[^>]+>',protect,raw)
    return html.unescape(raw),mapping
def validate_text(unit,text):
    if not isinstance(text,str) or not text.strip() or len(text)>200000:raise EpubError('譯文為空或過長')
    pattern=r'\[\[[a-f0-9]{8}:\d+\]\]'
    expected=re.findall(pattern,unit['source_text']);actual=re.findall(pattern,text)
    if actual!=expected:raise EpubError('段落或格式結構不一致，回覆未套用；請重新編輯或產生候選。')
    if unit.get('parts'):
        for part,value in zip(unit['parts'],split_parts(unit,text)):validate_text(part,value)
    return text
def parse(data,grouping='source',on_chapter=None,progress=None,cancel=None,spine_only=False, chapter_map=None):
    if grouping not in ('source','context'):raise EpubError('未知的翻譯分段方式')
    resources=container(data,lazy=on_chapter is not None)
    root=xml(resources['META-INF/container.xml'])
    roots=root.xpath('//*[local-name()="rootfile"]')
    if not roots:raise EpubError('找不到 OPF')
    opf=roots[0].get('full-path');package=xml(resources[opf]);manifest={}
    for item in package.xpath('//*[local-name()="manifest"]/*'):
        manifest[item.get('id')]=(resolve(opf,item.get('href','')),item.get('media-type',''))
    paths=[]
    for item in package.xpath('//*[local-name()="spine"]/*'):
        if item.get('idref') in manifest:paths.append(manifest[item.get('idref')][0])
    if chapter_map is not None:
        paths=list(chapter_map)
    elif not spine_only:
        for path,media in manifest.values():
            if media in ('application/xhtml+xml','application/x-dtbncx+xml') and path not in paths:paths.append(path)
    title=package.xpath('//*[local-name()="metadata"]/*[local-name()="title"]/text()')
    units=[];chapters=[];result=[];raw_count=0;group_count=0
    tags={'p','h1','h2','h3','h4','h5','h6','li','dt','dd','td','th','figcaption','div','text'}
    if spine_only:
        # The read-only edition must include the same leaf elements that the
        # source ledger can assign, including captions and standalone quotes.
        import source_coverage
        tags=source_coverage.TAGS
    for chapter,path in enumerate(paths):
        if cancel and cancel():raise EpubError('匯入已取消')
        units=[]
        if progress:progress({'stage':'parsing','done':chapter,'total':len(paths),'raw_units':raw_count})
        if path not in resources:raise EpubError('EPUB 缺少章節資源')
        tree=xml(resources[path])
        check_content(tree)
        heads=[''.join(n.itertext()).strip() for n in tree.xpath('//*[local-name()="h1" or local-name()="h2"]')]
        heads=[h for h in heads if h] or tree.xpath('//*[local-name()="head"]/*[local-name()="title"]/text()')
        meta=chapter_map[path] if chapter_map is not None else {}
        chapters.append({'id':chapter,'path':path,'title':meta.get('title') or (heads[0] if heads else posixpath.basename(path)),**meta})
        previous=None
        is_text=meta.get('source_format')=='txt'
        blank_lines=0
        for n in tree.iter():
            if local(n) not in tags or any(local(c) in tags for c in n.iterdescendants()):continue
            if any(local(p) in ('head','style','script') for p in n.iterancestors()):continue
            visible=''.join(n.itertext())
            if not visible.strip():
                if is_text and local(n)=='p' and 'workshop-collapsed' not in n.get('class','').split():
                    blank_lines+=max(1,visible.count('\n'))
                continue
            uid=uuid.uuid4().hex;text,mapping=tokenize(n,uid,protect_fallback=spine_only)
            if not is_text and not re.sub(r'\[\[.*?\]\]','',text).strip():continue
            parent=n.getparent();gap=False;hard=False
            if previous is not None and previous.getparent() is parent:
                for sibling in previous.itersiblings():
                    if sibling is n:break
                    empty=local(sibling) in ('p','div') and not ''.join(sibling.itertext()).strip() and all(local(c)=='br' for c in sibling.iterdescendants())
                    if empty:gap=True
                    else:hard=True
            units.append({'id':uid,'chapter':chapter,'resource':path,'xpath':tree.getroottree().getpath(n),'tag':local(n),'source_text':text,'source_sha256':digest(text.encode()),'mapping':mapping,'ordinal':raw_count,'parent_xpath':tree.getroottree().getpath(parent),'gap_before':gap,'hard_break_before':hard})
            if is_text:
                units[-1]['blank_lines_before']=blank_lines
                blank_lines=0
            previous=n;raw_count+=1
            if raw_count>250000:raise EpubError('原文區塊超過 250,000 上限')
            if raw_count%500==0 and cancel and cancel():raise EpubError('匯入已取消')
        grouped=group_units(units) if grouping=='context' else units
        for u in grouped:u['ordinal']=group_count;group_count+=1
        if on_chapter:on_chapter(grouped)
        else:result.extend(grouped)
    if not raw_count and not spine_only:raise EpubError('找不到可翻譯文字；Demo 支援 XHTML 文字型 EPUB')
    return {'title':title[0] if title else '未命名書籍','opf':opf,'chapters':chapters,'units':result,'resources':resources,'raw_count':raw_count,'group_count':group_count}
def ruby_emphasis(reading):
    """A literal run of dots over the base is an emphasis mark, not furigana."""
    return bool(re.fullmatch(r'[・･﹅﹆·•●◦○]+',reading.strip()))


def fragment_tree(unit,text,translated):
    """Use the same validated XML for the reader and exported translations."""
    validate_text(unit,text)
    rendered=html.escape(text,quote=False)
    for token,markup in unit['mapping'].items():
        rendered=rendered.replace(token,markup)
    root=xml(('<wrapper xmlns="http://www.w3.org/1999/xhtml">'+rendered+'</wrapper>').encode())
    if translated:
        # Keep the source reading in the original / bilingual source. Do not
        # leave empty fallback parentheses or delete text following a reading.
        # Children first so an unaligned phonetic-only ruby disappears after
        # its reading, while its tail remains in the original reading order.
        for node in reversed(list(root.iter())):
            tag=local(node)
            empty_ruby=tag=='ruby' and not len(node) and not node.text and not node.attrib
            if tag not in ('rt','rp') and not empty_ruby:
                continue
            if tag=='rt' and ruby_emphasis(''.join(node.itertext())):
                continue
            parent=node.getparent()
            previous=node.getprevious()
            if node.tail:
                if previous is not None:
                    previous.tail=(previous.tail or '')+node.tail
                else:
                    parent.text=(parent.text or '')+node.tail
            parent.remove(node)
    return root

def set_language(node,language,*,nested=False):
    xml_lang = '{http://www.w3.org/XML/1998/namespace}lang'
    if language in (None,'','mixed'):
        language = 'und'
    node.set('lang',language)
    node.set(xml_lang,language)
    if nested:
        for child in node.iterdescendants():
            if local(child) and (child.get('lang') or child.get(xml_lang)):
                child.set('lang',language)
                child.set(xml_lang,language)


def replace_inner(node,unit,text):
    wrapper=fragment_tree(unit,text,True)
    for c in list(node):node.remove(c)
    node.text=wrapper.text
    for c in list(wrapper):node.append(c)
    # A line break inside one selected translation must survive XHTML's
    # default whitespace collapsing. Preserve the exact text for frozen
    # selection verification, and the outer source node for edition lookup.
    if '\n' in text or '\u2028' in text:
        style=node.get('style','').strip().rstrip(';')
        if not re.search(r'white-space\s*:\s*pre-wrap\s*$',style,re.I):
            node.set('style',(style+'; ' if style else '')+'white-space: pre-wrap')
def export(data,units,selected,opf,bilingual=False,draft=False,*,layout=(None,None),joins=()):
    import joined_publication, source_coverage
    resources=container(data);docs={};verified_nodes={}
    check=source_coverage.legacy(resources,units,*layout)
    check.guard(draft)
    missing=check.missing()
    runs=joined_publication.plan(units,joins)
    joined_nodes={}
    # Expand translation context blocks back to the original XHTML nodes before writing.
    expanded=[];selections={}
    for unit in units:
        if unit['id'] in check.bad:continue
        value=selected.get(unit['id'])
        if unit.get('parts'):
            expanded.extend(unit['parts'])
            if value is not None:
                validate_text(unit,value)
                selections.update({p['id']:v for p,v in zip(unit['parts'],split_parts(unit,value))})
        else:
            expanded.append(unit)
            if value is not None:selections[unit['id']]=value
    units=expanded;selected=selections
    for unit in reversed(units):
        text=selected.get(unit['id'])
        if text is None:
            missing.append(unit['id']);continue
        path=unit['resource']
        if path not in docs:docs[path]=xml(resources[path])
        tree=docs[path];nodes=tree.getroottree().xpath(unit['xpath'],namespaces={k:v for k,v in tree.nsmap.items() if k})
        if len(nodes)!=1:raise EpubError('來源定位改變，無法安全寫回')
        node=nodes[0]
        if bilingual:
            translation=copy.deepcopy(node)
            translation.tail=None
            for c in translation.iter():
                c.attrib.pop('id',None)
            replace_inner(translation,unit,text)
            for c in translation.iter():c.attrib.pop('id',None)
            set_language(translation,'zh-Hant',nested=True)
            node.addnext(translation)
        else:
            replace_inner(node,unit,text);set_language(node,'zh-Hant',nested=True)
        actual=translation if bilingual else node
        if path in runs:
            joined_nodes[unit['id']]=actual
        verified_nodes.setdefault(path,[]).append((actual,translation_text(unit,text)))
    if missing and not draft:raise EpubError(f'還有 {len(missing)} 段未選稿；請完成或使用草稿匯出')
    for path,groups in runs.items():
        if path not in docs:
            raise EpubError('合併段落找不到可核對的選稿，請檢查排版')
        joined_publication.apply(docs[path],groups,joined_nodes)
    for path,tree in docs.items():
        if not missing and not bilingual:
            set_language(tree,'zh-Hant',nested=True)
        resources[path]=ET.tostring(tree,encoding='utf-8',xml_declaration=True)
    package=xml(resources[opf])
    # Legacy export copies the original ZIP, including unlisted resources.
    # Apply the same image checks to these bytes before writing any output.
    import raster_limits,svg_policy
    declared={resolve(opf,n.get('href')):n.get('media-type','') for n in
              package.xpath('//*[local-name()="manifest"]/*[local-name()="item"]') if n.get('href')}
    for name,raw in resources.items():
        mime=declared.get(name)
        if name.lower().endswith('.svg') or mime=='image/svg+xml':
            svg_policy.validate(raw)
        elif raster_limits.mime(raw) or mime in ('image/png','image/jpeg','image/gif','image/webp'):
            kind,_=raster_limits.inspect(raw)
            if not kind or (mime and mime.startswith('image/') and mime!=kind):
                raise EpubError('圖片格式與清單不符，請確認圖檔')
    for lang in package.xpath('//*[local-name()="metadata"]/*[local-name()="language"]'):lang.text='zh-Hant'
    resources[opf]=ET.tostring(package,encoding='utf-8',xml_declaration=True)
    output=io.BytesIO()
    with zipfile.ZipFile(output,'w') as z:
        z.writestr('mimetype',b'application/epub+zip',compress_type=zipfile.ZIP_STORED)
        for path,raw in resources.items():
            if path!='mimetype':z.writestr(path,raw,compress_type=zipfile.ZIP_DEFLATED)
    result=output.getvalue()
    with zipfile.ZipFile(io.BytesIO(result)) as finished:
        for path,pairs in verified_nodes.items():
            actual=list(xml(finished.read(path)).iter())
            positions={node:i for i,node in enumerate(docs[path].iter())}
            for node,expected in pairs:
                index=positions.get(node)
                if index is None or index>=len(actual) or ''.join(actual[index].itertext())!=expected:
                    raise EpubError('回讀成品與當前選稿不符，未交付')
    return result,missing


def translation_text(unit,value):
    """Expected text from the saved selection, independent of the output DOM."""
    return ''.join(fragment_tree(unit,value,True).itertext())
