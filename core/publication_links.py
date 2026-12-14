"""Resolve only links we can reproduce in a generated EPUB, including detached notes."""
import re
from lxml import etree as ET

import epub
from series_source import EPUB_NS, XHTML, XML_LANG, content, image_type, package, reference

EXTERNAL = re.compile(r'^(?:https?://|mailto:)', re.I)
NOTE_TAGS = frozenset('aside section div p li blockquote span a b i u s em strong sup sub small br ruby rt rp rb code cite q abbr'.split())
EPUB_TYPE = '{'+EPUB_NS+'}type'


class PublicationLinks:
    """Same resolution for preflight and render. Do not copy an entire unlisted chapter."""
    def __init__(self, resources, source, documents, paths, media_path=None):
        self.resources = resources
        self.paths = paths
        self.known = {d['path'] for d in source['documents']} | set(source.get('outside_project',()))
        self.visible = {d['path']:d for d in documents}
        self.media_path = media_path
        self.unresolved = []
        self.notes = {}
        self.manifest = None
        self.fragments = {}
        self.images = {}
        self.used_nodes = set()

    def _spine(self, path, fragment):
        doc = self.visible.get(path)
        if not doc or (fragment and fragment not in doc['anchors']):
            return None
        if not fragment and doc.get('_volume_ranges', [(0,None)])[0][0] != 0:
            return None
        return self.paths[doc['id']]+'#source-'+str(doc['anchors'].get(fragment, 0))

    def _note(self, path, fragment):
        key = (path, fragment)
        if key in self.notes:
            return 'notes.xhtml#'+self.notes[key].get('id')
        if not fragment:
            raise ValueError('未指定註腳位置')
        if path not in self.fragments:
            root, body = content(self.resources, path)
            index = self.fragments[path] = {}
            for node in body.iter():
                for ident in {node.get('id'), node.get('name') if epub.local(node)=='a' else None}:
                    if ident:
                        index[ident] = None if ident in index else node
        original = self.fragments[path].get(fragment)
        if original is None:
            raise ValueError('註腳不存在或識別碼重複')
        if epub.local(original) not in {'aside','section','div','p','li','blockquote'}:
            raise ValueError('無法安全判定註腳範圍')
        if not ''.join(original.itertext()).strip():
            raise ValueError('註腳沒有可保留的文字')
        # Only simple text notes with a closed set of inert tags and verifiable backlinks.
        # A nested/overlapping target must not multiply the source content.
        if original in self.used_nodes or any(n in self.used_nodes for n in original.iterdescendants()):
            raise ValueError('註腳範圍重疊')
        note = ET.Element('{'+XHTML+'}aside', {'id':'note-'+str(len(self.notes)+1), EPUB_TYPE:'footnote'})
        lang = next((n.get(XML_LANG) or n.get('lang') for n in [original,*original.iterancestors()]
                     if n.get(XML_LANG) or n.get('lang')), 'und')
        note.set('lang',lang)
        note.set(XML_LANG,lang)

        def copy_text(src, parent):
            tag = epub.local(src)
            if tag not in NOTE_TAGS or ET.QName(src).namespace not in (XHTML, None):
                raise ValueError('註腳含不支援的圖像或標記')
            dest = ET.SubElement(parent,'{'+XHTML+'}'+('div' if tag in ('li','aside','section') else tag))
            dest.text = src.text
            for attr in ('lang', XML_LANG, 'dir'):
                if src.get(attr):
                    dest.set(attr,src.get(attr))
            if tag=='a' and src.get('href'):
                target = self._spine(*reference(path,src.get('href')))
                if not target:
                    raise ValueError('註腳回連無法定位')
                dest.set('href',target)
                dest.set(EPUB_TYPE,'backlink')
            for child in src:
                copy_text(child,dest).tail = child.tail
            return dest

        copy_text(original,note)
        self.used_nodes.update(original.iter())
        self.notes[key] = note
        return 'notes.xhtml#'+note.get('id')

    def resolve(self, path, href):
        try:
            if any(ord(c)<32 for c in href):
                raise ValueError('連結格式無效')
            if EXTERNAL.match(href):
                return href
            target, fragment = reference(path,href)
            if target in self.known:
                value = self._spine(target,fragment)
                if value:
                    return value
                raise ValueError('目標已排除、缺少定位或識別碼重複')
            if target not in self.resources:
                raise ValueError('找不到目標檔案')
            if self.manifest is None:
                self.manifest = {item['path']:item for item in package(self.resources)[2].values()}
            item = self.manifest.get(target,{})
            if item.get('media')=='application/xhtml+xml' and 'nav' not in item['properties']:
                return self._note(target,fragment)
            if target not in self.images:
                self.images[target] = image_type(self.resources[target])
            if self.images[target] and not fragment:
                return self.media_path(target) if self.media_path else target
            raise ValueError('未支援的目標類型')
        except (ValueError, ET.XMLSyntaxError) as error:
            reason = '註腳 XHTML 無法解析' if isinstance(error,ET.XMLSyntaxError) else str(error)
            self.unresolved.append({'path':path,'href':href[:1000],'reason':reason[:200]})
            return None

    def report(self):
        return {'unresolved_links':self.unresolved,'preserved_notes':len(self.notes)}


def preview(db, resources, source, layout):
    import formatter
    import manuscript
    hidden, omitted = formatter.effective(source,layout)
    documents = [d for d in source['documents'] if d['role']!='navigation' and d['id'] not in hidden]
    links = PublicationLinks(resources,source,documents,{d['id']:d['path'] for d in documents})
    for doc in documents:
        body = manuscript.body_for(db,doc['path']) if db is not None else content(resources,doc['path'])[1]
        absent = {n for i,n in enumerate(body.iter()) if i in omitted.get(doc['id'],())}
        from volume_publication import contains
        for index,node in enumerate(body.iter()):
            if '_volume_ranges' in doc and not contains(doc,index):
                continue
            if epub.local(node) in ('a','area') and node.get('href'):
                if absent and (node in absent or any(p in absent for p in node.iterancestors())):
                    continue
                links.resolve(doc['path'],node.get('href'))
    return links.report()
