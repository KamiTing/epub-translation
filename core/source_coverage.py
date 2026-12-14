"""Source-side proof of translation coverage, independent of the job queue.

A document ledger is ordered by the unmodified text stream. Each row holds the
original element ordinal, field, [start,end) in Unicode, post-layout owner (-1
for a gap) and policy. The document key identifies the source revision + path.
Only the normalized working tree ever gets synthetic paragraphs.
"""
from collections import defaultdict
import json
import zlib

from lxml import etree as ET

import epub
import formatter
import series_source as source


TAGS = source.BLOCKS | {'dt','td','th','text','pre','address','caption'}
FLOW = {'body','div','aside','article','section','main','header','footer','figure',
        'blockquote','li','dd','td','th','details','address','figcaption'}
STRUCTURE = FLOW | TAGS | {'table','tr','thead','tbody','tfoot','ol','ul','dl','nav','hr',
                           'math','form','fieldset','hgroup'}
PRESERVE = {'nav':'navigation','rt':'reading','rp':'reading','script':'nonbody',
            'style':'nonbody','desc':'description','title':'description'}
NO_WRAP = set(PRESERVE) | {'svg','math','form'}
KEEP = frozenset(PRESERVE.values())
LIMIT = 12


def _addresses(body):
    """Positional XPath independent of prefixes in the original publication."""
    root=body.getroottree().getroot()
    paths={root:'/*[1]'}
    for node in root.iter():
        counts=defaultdict(int)
        for child in node:
            test='*' if epub.local(child) else 'comment()' if child.tag is ET.Comment else 'processing-instruction()'
            counts[test]+=1
            paths[child]=f'{paths[node]}/{test}[{counts[test]}]'
    return [(paths[node],node.sourceline) for node in body.iter()]


def block_origin(anchors, node, path, working_xpath):
    """A normalized paragraph may own many original text and tail ranges."""
    def fields(parent):
        if parent.text:
            yield parent,'text'
        for child in parent:
            if epub.local(child) and epub.local(child) not in source.SKIP_TEXT:
                yield from fields(child)
            if child.tail:
                yield child,'tail'

    slots=[anchors[child,field] for child,field in fields(node)]
    first=slots[0] if slots else {}
    return dict(path=path,working_xpath=working_xpath,xpath=first.get('xpath'),
                line=first.get('line'),source_slots=slots)


def slots(body, owners=None, *, include_spaces=False):
    """Enumerate the original, including children tails at the *parent* scope."""
    owners = owners or {}
    numbers = {node:i for i,node in enumerate(body.iter())}

    def emit(node, field, owner, kind):
        value = getattr(node,field)
        if value and (include_spaces or value.strip()):
            yield [numbers[node],field,len(value)-len(value.lstrip()),len(value.rstrip()),
                   owner,kind],value

    def walk(node, owner, kind, in_svg=False):
        tag = epub.local(node)
        if not tag:
            return
        if kind not in KEEP:
            if tag in PRESERVE and (tag not in ('desc','title') or in_svg):
                kind = PRESERVE[tag]
            elif tag in ('figcaption','caption'):
                kind = 'caption'
            elif tag == 'aside' or set(node.get('{'+source.EPUB_NS+'}type','').split()) & {'footnote','endnote','note'}:
                kind = 'note'
            elif tag in ('td','th'):
                kind = 'cell'
        if node in owners:
            owner = owners[node] if owner == -1 else -2
        yield from emit(node,'text',owner,kind)
        for child in node:
            yield from walk(child,owner,kind,in_svg or tag=='svg')
            yield from emit(child,'tail',owner,kind)

    yield from walk(body,-1,'body')


def _partition(body):
    """Wrap only safe runs of bare phrasing content separated by block nodes."""
    leaves, wrappers, structural = set(), set(), set()
    # Classify once, bottom up. Do not synthesize HTML inside SVG or MathML.
    for node in reversed(list(body.iter())):
        tag = epub.local(node)
        nested = any(child in structural for child in node)
        if tag in STRUCTURE or nested:
            structural.add(node)
        if tag in TAGS and not nested:
            leaves.add(node)
    for node in list(body.iter()):
        tag = epub.local(node)
        if node in leaves or tag not in FLOW:
            continue
        if any(n in leaves or epub.local(n) in NO_WRAP for n in node.iterancestors()):
            continue
        previous = None
        inline = []
        for boundary in [*node,None]:
            if boundary is not None and boundary not in structural:
                inline.append(boundary)
                continue
            start = previous.tail if previous is not None else node.text
            if (start or '').strip() or any((epub.local(n) and epub.local(n) not in source.SKIP_TEXT
                and source.text(n).strip()) or (n.tail or '').strip() for n in inline):
                wrapper = ET.Element(node.tag[:-len(tag)]+'p')
                wrapper.text = start
                if previous is None:
                    node.text = None
                    node.insert(0,wrapper)
                else:
                    previous.tail = None
                    previous.addnext(wrapper)
                for child in inline:
                    wrapper.append(child)
                leaves.add(wrapper)
                wrappers.add(wrapper)
            previous = boundary
            inline = []
    leaves = {n for n in leaves if not any(epub.local(a) in set(PRESERVE)|{'math','form'}
                                          for a in n.iterancestors())}
    return leaves, wrappers


def _problem(path,row,reason,text='',node=None):
    return dict(path=path,source_node=row[0],field=row[1],cp=row[2:4],node=row[4] if node is None else node,
                reason=reason,sample=text.strip()[:90])


class Ledger:
    def __init__(self, db):
        self.db = db
        self.summary = dict(total=0,recovered=0,retained=0,unresolved=0,issues=[])

    def prepare(self, doc, item, body, nav):
        physical = 'locations' not in item
        paths = _addresses(body) if physical else []
        before = list(slots(body,include_spaces=physical))
        # A navigation spine file can contain prose outside <nav>. Keep it.
        nav = nav and all(row[5] in KEEP for row,value in before if value.strip())
        leaves, wrappers = (set(),set()) if nav else _partition(body)
        owners = {node:i for i,node in enumerate(body.iter()) if node in leaves}
        item['coverage_nodes'] = set(owners.values())
        rows = []
        first = {}
        if physical:
            nodes=list(body.iter())
            item['source_anchors']={}
        for (original,value),(row,current) in zip(before, slots(body,owners,include_spaces=physical), strict=True):
            if value != current or original[5] != row[5]:
                raise epub.EpubError('整理前後的來源文字順序不一致，已停止匯入')
            if physical and row[4]>=0:
                # Keep the whole slot, not just its stripped coverage interval:
                # indentation and inter-tag spaces count in working offsets.
                xpath,line=paths[original[0]]
                item['source_anchors'][nodes[row[0]],row[1]]=dict(
                    source_node=original[0],xpath=xpath,line=line,slot=original[1],cp=[0,len(value)])
            if not value.strip():
                continue
            original[4] = row[4]
            rows.append(original)
            if row[4]<0 and row[5] not in KEEP:
                original.append(row[0])
            if original[5] in KEEP:
                self.summary['retained'] += 1
            elif row[4] < 0:
                self.summary['unresolved'] += 1
                if len(self.summary['issues']) < LIMIT:
                    self.summary['issues'].append(_problem(item['path'],original,'未能安全分段',value,row[0]))
            else:
                first.setdefault(row[4],original)
        self.summary['total'] += len(rows)
        self.summary['recovered'] += len(wrappers)
        item['coverage_origins'] = {owners[n]:first[owners[n]][:4] for n in wrappers
                                    if n in owners and owners[n] in first}
        self.db.execute('INSERT INTO source_ranges VALUES(?,?)',
                        (doc,zlib.compress(json.dumps(rows,separators=(',',':')).encode(),3)))
        return nav


def _parts(units):
    for unit in units:
        for part in unit.get('parts',[unit]):
            yield unit['id'],part


class Check:
    """Resolve every source slot against today's layout and active work units."""
    def __init__(self):
        self.stats = dict(total=0,assigned=0,retained=0,excluded=0,manual=0,automatic=0,
                          unresolved=0,duplicate=0,issues=[])
        self.bad = set()

    def issue(self, path, row, reason, owners=(), duplicate=False, node=None):
        self.stats['unresolved'] += 1
        if duplicate:
            self.stats['duplicate'] += 1
        self.bad.update(owners)
        if len(self.stats['issues']) < LIMIT:
            self.stats['issues'].append(_problem(path,row,reason,node=node))

    def document(self, doc, rows, claims, hidden=(), omit=(), settings=None, block_ids=None, *, legacy=False):
        path, key = doc['path'],doc['id']
        manual = settings or {}
        manual_nodes = set(manual.get('hidden_paragraphs',{}).get(key,()))
        manual_doc = key in manual.get('hidden_documents',())
        used = set()
        for row in rows:
            owner = row[4]
            self.stats['total'] += 1
            if key in hidden or owner in omit:
                if legacy and row[5] not in KEEP:
                    # The pre-TWBook writer uses the original XHTML and does
                    # not apply layout exclusions. Never attest to their removal.
                    used.add(owner)
                    self.issue(path,row,'舊版回寫無法確認排除範圍',[u for u,_ in claims.get(owner,())])
                    continue
                self.stats['excluded'] += 1
                self.stats['manual' if manual_doc or owner in manual_nodes else 'automatic'] += 1
            elif row[5] in KEEP:
                self.stats['retained'] += 1
            elif owner < 0:
                self.issue(path,row,'來源有重疊區塊' if owner==-2 else '未能安全分段',duplicate=owner==-2,
                           node=row[6] if len(row)>6 else row[0])
            else:
                used.add(owner)
                links = claims.get(owner,())
                if not links:
                    self.issue(path,row,'缺少對應的工作段落')
                elif len(links)!=1:
                    self.issue(path,row,'同一處正文重複分配',[u for u,_ in links],True)
                elif block_ids is not None and (owner not in block_ids or block_ids[owner]!=links[0][1]):
                    self.issue(path,row,'工作段落與來源定位不符',[links[0][0]])
                else:
                    self.stats['assigned'] += 1
        for n in claims.keys()-used:
            self.issue(path,[n,'text',0,0,n],'工作段落不在本次整理範圍',[u for u,_ in claims[n]])

    def samples(self,start,body):
        nodes=list(body.iter())
        for item in self.stats['issues'][start:]:
            index=item['node']
            if not 0<=index<len(nodes):
                continue
            node=nodes[index]
            if item['reason']=='未能安全分段':
                value=getattr(node,item['field']) or ''
            else:
                value=source.text(node)
            item['sample']=value.strip()[:90]

    def guard(self, draft):
        if self.stats['unresolved'] and not draft:
            first = self.stats['issues'][0]
            raise epub.EpubError('來源覆蓋未完成，共 %d 處。%s · 節點 %s · %s。請檢查整理範圍或另建整理專案。'
                                %(self.stats['unresolved'],first['path'],first['source_node'],first['reason']))

    def missing(self):
        return ['coverage:'+str(n) for n in range(self.stats['unresolved'])]


def native(db,scan,settings,units,resources=None):
    """Read-only fallback for v1 manuscripts without a ledger; never re-segment."""
    import manuscript
    hidden, excluded = formatter.effective(scan,settings)
    claims = defaultdict(lambda:defaultdict(list))
    for uid,part in _parts(units or ()):
        claims[part['resource']][part.get('node',-1)].append((uid,part.get('block_id')))
    check = Check()
    check.stats['recovered']=scan.get('coverage',{}).get('recovered',0)
    has_ranges = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_ranges'").fetchone()
    for doc in scan['documents']:
        key,path = doc['id'],doc['path']
        blocks = dict(db.execute("SELECT node,id FROM blocks WHERE document=? AND kind!='blank'",(key,)))
        if units is None and key not in hidden:
            # Layout preview checks the independent source inventory against the block index.
            for n,block in blocks.items():
                if n not in excluded.get(key,()):
                    claims[path][n].append(('',block))
        if has_ranges:
            record = db.execute('SELECT ranges FROM source_ranges WHERE document=?',(key,)).fetchone()
            if record is None:
                check.issue(path,[0,'text',0,0,-1],'缺少來源覆蓋紀錄')
                continue
            rows = json.loads(zlib.decompress(record[0]))
        else:
            if doc['role']=='navigation':
                if resources is None:
                    check.issue(path,[0,'text',0,0,-1],'舊版導覽文件無法核對')
                    continue
                _,body = source.content(resources,path)
            else:
                body = manuscript.body_for(db,path)
            owners = {n:i for i,n in enumerate(body.iter()) if i in blocks}
            rows = (r for r,_ in slots(body,owners))
        start=len(check.stats['issues'])
        if '_volume_ranges' in doc:
            from volume_publication import contains
            rows = [row for row in rows if contains(doc,row[0])]
        check.document(doc,rows,claims.pop(path,{}),hidden,excluded.get(key,()),settings,blocks)
        if len(check.stats['issues'])>start and doc['role']!='navigation':
            check.samples(start,manuscript.body_for(db,path))
    for path,items in claims.items():
        check.document({'path':path,'id':''},(),items)
    return check


def legacy(resources,units,scan=None,settings=None):
    """Check pre-manuscript projects in their original XHTML coordinates."""
    check = Check()
    by_path = defaultdict(list)
    for uid,part in _parts(units):
        by_path[part['resource']].append((uid,part))
    docs = {d['path']:d for d in (scan or {}).get('documents',[])}
    hidden, excluded = formatter.effective(scan or {},settings or {})
    for item in source.package(resources)[3]:
        path = item['path']
        root,body = source.content(resources,path)
        tree = root.getroottree()
        doc = docs.get(path,dict(path=path,id=path))
        claims = defaultdict(list)
        locs = {tree.getpath(node):(node,i) for i,node in enumerate(body.iter()) if epub.local(node)}
        owners = {}
        start=len(check.stats['issues'])
        for uid,part in by_path.pop(path,()):
            record = locs.get(part.get('xpath'))
            if not record:
                check.issue(path,[0,'text',0,0,-1],'舊專案的來源位置不明',[uid])
                continue
            node,i = record
            owners[node] = i
            claims[i].append((uid,None))
        for i,node in enumerate(body.iter()):
            if i in excluded.get(doc['id'],()):
                owners[node] = i
        rows = (r for r,_ in slots(body,owners))
        check.document(doc,rows,claims,hidden,excluded.get(doc['id'],()),settings,legacy=True)
        check.samples(start,body)
    for path,items in by_path.items():
        # Legacy imports can include non-spine navigation/NCX records, which
        # have no body claim. Verify only actual missing resources here.
        if path not in resources:
            check.issue(path,[0,'text',0,0,-1],'找不到舊專案來源文件',[uid for uid,_ in items])
    return check


def legacy_layout(store,book):
    row = store.db.execute('''SELECT s.scan,l.settings FROM workshop_sources s JOIN workshop_layouts l
           ON l.book=s.book WHERE s.book=? ORDER BY l.version DESC LIMIT 1''',(book,)).fetchone()
    return (json.loads(row[0]),json.loads(row[1])) if row else (None,None)


def preview(store,book,*,link_report=None,scope=None):
    import manuscript
    from contextlib import ExitStack
    info = scope.info if scope else manuscript.current(store,book)
    units = (json.loads(row[0]) for row in store.db.execute(
        'SELECT data,chapter FROM units WHERE book=? AND id NOT IN (SELECT member FROM unit_groups)',(book,))
        if not scope or row[1] in scope.chapters)
    with ExitStack() as stack:
        if info:
            scan, settings, _ = info
            path = manuscript.original_path(store,book,scan)
            db = stack.enter_context(manuscript.open_book(path,scan))
            assets = None
            if ((link_report is not None and scan.get('source_format')=='epub') or
                    ('coverage' not in scan and any(d['role']=='navigation' for d in scan['documents']))):
                assets = epub.container(path.read_bytes(),lazy=True)
                stack.callback(assets.close)
            check = native(db,scan,settings,units,assets)
            if assets is not None and link_report is not None:
                import publication_links
                link_report.update(publication_links.preview(db,assets,scan,settings))
        else:
            assets = epub.container((store.path/(book+'.epub')).read_bytes(),lazy=True)
            stack.callback(assets.close)
            check = legacy(assets,units,*legacy_layout(store,book))
    check.stats['layout'] = bool(info or legacy_layout(store,book)[0])
    return check.stats
