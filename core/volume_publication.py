"""Read-only projection onto a saved volume. Keep immutable TWBook node coordinates."""
import json

import epub
import manuscript
import volume_plan
from store import Conflict


def choices(store, book):
    if not store.db.execute('SELECT 1 FROM workshop_sources WHERE book=? AND json_type(scan,\'$.manuscript\') IS NOT NULL', (book,)).fetchone():
        return []
    try:
        volumes = volume_plan.view(store, book, include_signals=False, strict=True)
    except Conflict:
        return []  # A damaged old plan must not prevent exporting the whole book.
    return [dict(id=v['id'], title=v['title'], chapters=v['chapters']) for v in volumes]


def resolve(store, book, volume):
    if volume is None:
        return None
    if not isinstance(volume, str) or not volume:
        raise ValueError('請指定要匯出的卷次')
    volumes = choices(store, book)
    chosen = next((v for v in volumes if v['id'] == volume), None)
    info = manuscript.current(store, book)
    if not chosen or not info:
        raise Conflict('卷次已改變或缺少結構稿，請重新選取匯出範圍')
    chapters = json.loads(store.db.execute('SELECT chapters FROM books WHERE id=?', (book,)).fetchone()[0])
    sections = [c.get('source_section') for c in chapters if c['id'] in chosen['chapters']]
    if not sections or None in sections or len(set(sections)) != len(chosen['chapters']):
        raise Conflict('無法對回原書章節，未建立分卷成品')
    return Scope(info, dict(chosen, sections=sections), chosen == volumes[0], chosen == volumes[-1])


def contains(doc, node):
    ranges = doc.get('_volume_ranges')
    return ranges is None or any(start <= node and (end is None or node < end) for start, end in ranges)


def trim(body, nodes, doc):
    """Remove other sections before copying markup, media or links. Never renumber targets."""
    if '_volume_ranges' not in doc:
        return set()
    outside = {i for i in range(len(nodes)) if not contains(doc, i)}
    # Keep only structural wrappers required by selected descendants.
    parents = set()
    for start, end in doc['_volume_ranges']:
        if start >= len(nodes) or (end is not None and end > len(nodes)):
            raise Conflict('卷界與原稿位置不符')
        parents.update(nodes[start].iterancestors())
    for i in sorted(outside):
        node = nodes[i]
        if node is body or node in parents:
            if node is not body and epub.local(node) not in ('section','div','article','main'):
                raise epub.EpubError('卷界位於無法安全分離的標記內，請調整章節範圍')
            node.attrib.clear()
            node.text = node.tail = None
        elif node.getparent() is not None:
            node.getparent().remove(node)
    return outside


class Scope:
    def __init__(self, info, selection, first, last):
        scan, settings, version = info
        self.selection = selection
        self.chapters = set(selection['chapters'])
        self.first, self.last = first, last
        wanted = set(selection['sections'])
        sections = {c['id']:c for c in scan['chapters']}
        docs, outside = {}, set(scan.get('outside_project', ()))
        for original in scan['documents']:
            ids = original['sections']
            keep = [sid for sid in ids if sid in wanted]
            if not keep:
                outside.add(original['path'])
                continue
            doc = dict(original, sections=keep)
            if len(keep) != len(ids):
                starts = [0] + [sections[sid]['node'] for sid in ids[1:]]
                if starts != sorted(set(starts)):
                    raise Conflict('同一份正文的章節界線重疊，無法分卷')
                doc['_volume_ranges'] = [(starts[i], starts[i+1] if i+1 < len(ids) else None)
                                         for i, sid in enumerate(ids) if sid in wanted]
                doc['anchors'] = {k:n for k,n in doc['anchors'].items() if contains(doc,n)}
            docs[doc['id']] = doc
        if [sid for doc in docs.values() for sid in doc['sections']] != selection['sections']:
            raise Conflict('卷內章序與原稿不符，請重新檢查分卷')
        self.docs = docs
        images, operations = [], {}
        for image in scan['images']:
            key = image['id']
            op = settings['images'].get(key, {'placement':'original'})
            here = self.includes(image)
            if op['placement'] != 'original' and not self.placed_here(op):
                if not here:
                    continue
                op = {'placement':'hidden'}  # moved to a different volume
            elif op['placement'] == 'original' and not here:
                continue
            images.append(image)
            operations[key] = op
        cover = scan.get('cover')
        if cover and any(i['resource']==cover for i in scan['images']) and not any(
                i['resource']==cover and operations[i['id']]['placement']!='hidden' for i in images):
            cover = None
        toc = [e for e in scan['toc'] if settings['toc'].get(e['section_key'],e['section']) in wanted]
        projected = dict(scan, title=scan['title']+' · '+selection['title'], documents=list(docs.values()),
                         chapters=[sections[sid] for sid in selection['sections']], toc=toc,
                         images=images, cover=cover, outside_project=sorted(outside))
        self.info = projected, dict(settings, images=operations), version

    def includes(self, position):
        doc = self.docs.get(position.get('document'))
        return bool(doc and contains(doc, position['node']))

    def placed_here(self, op):
        if op['placement']=='front':
            return self.first
        if op['placement']=='appendix':
            return self.last
        return op['placement'] in ('before','after') and self.includes(op)

    def artwork(self, rows):
        return [row for row in rows if self.placed_here(row['operation'])]

    def review(self, view):
        chapters = [c for c in view['chapters'] if c['id'] in self.chapters]
        issues = [i for i in view['issues'] if self.chapters.intersection(i.get('chapters',[i['chapter']]))]
        return dict(view, chapters=chapters, issues=issues, missing=sum(c['missing'] for c in chapters),
                    pending=sum(i['state'] in ('open','stale') for i in issues))

    def terms(self, store, book):
        # Preserve highlighting without disclosing notes/aliases about future chapters.
        rows = store.db.execute("""SELECT json_extract(u.data,'$.source_text'),r.text FROM units u
            LEFT JOIN revisions r ON r.id=u.selected WHERE u.book=?
            AND u.chapter IN (SELECT value FROM json_each(?))
            AND u.id NOT IN (SELECT member FROM unit_groups)""",
            (book,json.dumps(self.selection['chapters'])))
        text = '\n'.join(value for row in rows for value in row if value)
        return [dict(t, note='', aliases=[a for a in t['aliases'] if isinstance(a,str) and a in text],
                     name_forms=[f for f in t['name_forms'] if f.get('source') and f['source'] in text and f.get('target') and f['target'] in text])
                for t in store.terms(book) if t['kind']!='記憶' and t['source'] in text and t['target'] in text]
