"""Stable source and selected-draft coordinates for editorial windows.

All offsets in this module are half-open Unicode code point intervals unless
specified otherwise. A preview is a projection: it never re-groups revisions.
"""
from dataclasses import dataclass
import bisect
import codecs
import json
import html
from input_integrity import InputBlocked
import re
import unicodedata

import epub
import manuscript
import segmentation
import series_source
from store import Conflict


def sha(text):
    return epub.digest(text.encode('utf8'))


def check_range(length, start, end):
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= length:
        raise ValueError('位置不在可用文字範圍內')


def utf16_range(text, start, end):
    check_range(len(text), start, end)
    return [len(text[:i].encode('utf-16-le')) // 2 for i in (start, end)]


def codepoints(text, start, end):
    raw = text.encode('utf-16-le')
    check_range(len(raw) // 2, start, end)
    try:
        return [len(raw[:i * 2].decode('utf-16-le')) for i in (start, end)]
    except UnicodeDecodeError:
        raise ValueError('框選範圍切到不完整字元') from None


def cluster_edges(text):
    """Conservative cut points for CJK text, combining forms and emoji."""
    yield 0
    flags = 0
    for i, ch in enumerate(text):
        cp = ord(ch)
        regional = 0x1f1e6 <= cp <= 0x1f1ff
        prev = text[i-1] if i else ''
        if i and not (
            unicodedata.category(ch).startswith('M') or ch in '\u200c\u200d\uff9e\uff9f'
            or prev == '\u200d' or prev == '\r' and ch == '\n'
            or 0x1f3fb <= cp <= 0x1f3ff or 0xe0020 <= cp <= 0xe007f
            or regional and flags % 2 or unicodedata.combining(prev) == 9
            or 0x1160 <= cp <= 0x11ff and 0x1100 <= ord(prev) <= 0x11ff
        ):
            yield i
        flags = flags + 1 if regional else 0
    if text:
        yield len(text)


@dataclass(frozen=True)
class SearchView:
    text: str
    owners: tuple
    length: int

    def source(self, start, end):
        check_range(len(self.text), start, end)
        # Expansions such as one ligature into three letters cannot be
        # subdivided to create an alleged exact matching original position.
        if (start and self.owners[start-1] == self.owners[start] or
                end < len(self.text) and self.owners[end-1] == self.owners[end]):
            raise ValueError('查找範圍僅涵蓋正規化字元的一部分')
        return self.owners[start][0], self.owners[end-1][1]

    def offsets(self, start, end):
        check_range(self.length, start, end)
        hits = [i for i,(a,b) in enumerate(self.owners) if a < end and start < b]
        if not hits:
            return None
        pair = hits[0], hits[-1]+1
        return pair if self.source(*pair) == (start,end) else None


def search_view(text):
    chars, owners = [], []
    a = 0
    for b in cluster_edges(text):
        if not b:
            continue
        normalized = unicodedata.normalize('NFKC', text[a:b]).casefold()
        for ch in normalized:
            if not ch.isspace():
                chars.append(ch)
                owners.append((a,b))
        a = b
    return SearchView(''.join(chars), tuple(owners), len(text))


def inline_text(value, mapping):
    """Strip generated syntax, preserving offsets in the saved editable string.

    Only tags whose placeholders actually belong to this block are markup.
    Ruby fallback delimiters, readings and inert content have no body offsets.
    """
    text, offsets = [], []
    pos = 0
    hidden = []
    for match in segmentation.MARKER.finditer(value):
        markup = mapping.get(match.group())
        if markup is None:
            continue
        if not hidden:
            text.append(value[pos:match.start()])
            offsets.extend(range(pos, match.start()))
        pos = match.end()
        tag = re.match(r'<(/?)(?:\w+:)?([\w-]+)\b', markup)
        if not tag:
            continue
        close, name = tag.groups()
        if name in series_source.SKIP_TEXT:
            if close:
                if hidden and hidden[-1] == name:
                    hidden.pop()
            elif not (markup.endswith('/>') or re.search(r'</(?:\w+:)?'+name+r'\s*>$',markup)):
                hidden.append(name)
    if not hidden:
        text.append(value[pos:])
        offsets.extend(range(pos, len(value)))
    return ''.join(text), tuple(offsets)


_TAG=re.compile(r'^<(/?)(?:[\w.-]+:)?([\w-]+)\b')


def inline_layout(raw,mapping,text,*,include_empty=False):
    """Match actual token events to source slots, including old-style rp delimiters."""
    readable,offsets=inline_text(raw,mapping)
    if text!=readable:
        raise InputBlocked('段落顯示文字與來源不同，請重新整理。')
    stack=[]
    marks=[]
    breaks=set()
    seen=set()
    for m in segmentation.MARKER.finditer(raw):
        token=m[0]
        if token not in mapping or token in seen:
            raise InputBlocked('段落的格式定位缺少或重複，原稿已保留。')
        seen.add(token)
        value=mapping[token]
        tag=_TAG.match(value)
        cp=bisect.bisect_left(offsets,m.start())
        if not tag:
            # Comments, processing instructions and similar opaque objects.
            breaks.add(cp)
            continue
        closing,name=tag.groups()
        if closing:
            if not stack or stack[-1][0]!=name:
                raise InputBlocked('原文行內格式未成對，請檢查該段。')
            _,left,readings=stack.pop()
            if name in ('rt','rp'):
                continue
            if left==cp and not (include_empty and name=="ruby"):
                breaks.add(cp)
            else:
                mark=dict(kind=name,cp=[left,cp])
                if name=='ruby':
                    mark['reading']=''.join(readings)
                marks.append(mark)
        elif name=='rp' and re.search(r'</(?:[\w.-]+:)?rp\s*>$',value):
            # TWBook with a source ledger protects both fallback delimiters
            # as opaque objects. Older books keep opening and closing slots.
            continue
        elif name=='rt' and re.search(r'</(?:[\w.-]+:)?rt\s*>$',value):
            # The host tokenizer stores the whole reading in one opaque slot.
            for parent,_,notes in reversed(stack):
                if parent=='ruby':
                    notes.append(html.unescape(re.sub(r'<[^>]+>','',value)))
                    break
        elif value.rstrip().endswith('/>'):
            if name not in ('rp','rt'):
                breaks.add(cp)
                marks.append(dict(kind=name,cp=[cp,cp]))
        else:
            if name in ('br','img','image','svg','math','audio','video'):
                breaks.add(cp)
            stack.append((name,cp,[]))
    if stack or set(mapping)!=seen:
        raise InputBlocked('原稿行內標記不完整，未建立初譯句群。')
    return marks,breaks


def ruby_targets(raw,mapping,text,*,include_empty=False):
    marks,_=inline_layout(raw,mapping,text,include_empty=include_empty)
    return [m['cp'] for m in marks if m['kind']=='ruby']


def editable_ranges(offsets, start, end):
    check_range(len(offsets),start,end)
    result = []
    for i in offsets[start:end]:
        if not result or result[-1][1] != i:
            result.append([i,i+1])
        else:
            result[-1][1] += 1
    return result


def split_unit(unit, raw):
    """Return editable ranges without touching CR/LF in the original content."""
    pieces = []
    cursor = 0
    for boundary in unit.get('boundaries', []):
        pos = raw.find(boundary,cursor)
        if pos < 0:
            raise ValueError('缺少段落定位')
        stop = pos - (1 if raw[cursor:pos].endswith('\n') else 0)
        if stop > cursor and raw[stop-1] == '\r':
            stop -= 1
        pieces.append((cursor, raw[cursor:stop]))
        cursor = pos + len(boundary)
        cursor += 2 if raw.startswith('\r\n',cursor) else int(raw.startswith('\n',cursor))
    pieces.append((cursor,raw[cursor:]))
    return pieces


def node_map(node):
    """Map readable block text to individual DOM text/tail slots."""
    runs, attachments = [], []
    pos = 0
    def add(path, slot, text):
        nonlocal pos
        if text:
            runs.append((pos,pos+len(text),path,slot))
            pos += len(text)
    def visit(parent, path):
        begin = pos
        add(path,'text',parent.text)
        for i,child in enumerate(parent):
            tag = epub.local(child)
            if tag and tag not in series_source.SKIP_TEXT:
                if tag in ('img','image','br'):
                    attachments.append(dict(kind=tag,cp=[pos,pos]))
                visit(child,path+(i,))
            add(path+(i,),'tail',child.tail)
        if epub.local(parent) == 'ruby':
            reading = ''.join(series_source.text(c) for c in parent if epub.local(c)=='rt')
            attachments.append(dict(kind='ruby',cp=[begin,pos],reading=reading))
    visit(node,())
    return runs, attachments


def byte_map(text, origin, raw, codec):
    a,b = origin['bytes']
    physical = raw[a:b].decode(codec)
    if physical.replace('\r\n','\n').replace('\r','\n') != text:
        raise Conflict('TXT 來源行與結構稿不同')
    positions = [a]
    for i,ch in enumerate(text):
        value = physical[i:] if i==len(text)-1 and ch=='\n' else ch
        positions.append(positions[-1]+len(value.encode(codec)))
    if positions[-1]!=b:
        raise Conflict('TXT 原文位元位置不符')
    return tuple(positions)


@dataclass
class Block:
    key: str
    block: str
    source_version: str
    section: str
    kind: str
    text: str
    origin: dict
    runs: list
    attachments: list
    bytes_at: tuple
    source_offsets: tuple
    unit: str
    ordinal: int
    protection: str
    revision: str | None
    target: str | None
    target_offsets: tuple
    alignment: str
    gap: bool
    hard_break: bool
    anchors: tuple = ()
    origin_start: int = 0
    ruby_pairs: tuple = ()
    source_only_ruby: tuple = ()
    local_retries: tuple = ()
    line_breaks: tuple = ()
    reference_index: int | None = None
    gap_lines: int = 0
    possible_shift: bool = False

    def ref(self, start=0, end=None):
        end = len(self.text) if end is None else end
        check_range(len(self.text), start, end)
        return dict(id=self.key,block=self.block,source=self.source_version,section=self.section,
                    hash=sha(self.text),cp=[start,end])

    def at(self, ref):
        a,b = ref['cp']
        if self.ref(a,b)!=ref:
            raise Conflict('原文版本或段落位置已變更')
        return self.text[a:b]

    def locate(self, start, end):
        """Only return positions, never unrelated source or draft contents."""
        loc = dict(ref=self.ref(start,end), utf16=utf16_range(self.text,start,end),
                   unit=self.unit,editable=editable_ranges(self.source_offsets,start,end))
        if self.bytes_at:
            loc.update(line=self.origin['line'],column=self.origin['column_cp']+self.origin_start+start,
                       bytes=[self.bytes_at[start],self.bytes_at[end]],evidence_eligible=True)
        elif self.runs:
            start+=self.origin_start
            end+=self.origin_start
            physical=self.origin.get('source_slots')
            positions=[]
            slots=[]
            if physical and len(physical)!=len(self.runs):
                raise Conflict('原始節點與工作段落數量不同')
            for n,(a,b,path,slot) in enumerate(self.runs):
                if a>=end or b<=start:
                    continue
                cp=[max(a,start)-a,min(b,end)-a]
                positions.append(dict(path=list(path),slot=slot,cp=cp))
                if physical:
                    source=physical[n]
                    if (source['cp']!=[0,b-a] or source['slot'] not in ('text','tail')
                            or not source['xpath']):
                        raise Conflict('原書定位區間無法核對')
                    slots.append(dict(source,cp=cp))
            loc['working']=dict(path=self.origin['path'],xpath=self.origin.get('working_xpath',
                                self.origin.get('xpath')),slots=positions)
            if slots:
                loc.update(path=self.origin['path'],xpath=slots[0]['xpath'],slots=slots,
                           evidence_eligible=True)
            else:
                # Before 0.24.1 XPath referred to the normalized tree only.
                # Retain the local cursor but never advertise it as a citation.
                loc.update(legacy=True,evidence_eligible=False,slots=positions)
        else:
            loc.update(legacy=True,evidence_eligible=False)
        return loc

    def source_evidence(self,start,end):
        loc=self.locate(start,end)
        if not loc['evidence_eligible']:
            raise Conflict('舊工作沒有可核對的原書位置，不能作為來源證據。')
        return {k:v for k,v in loc.items() if k not in ('working','unit','editable')}

    def from_source(self, location):
        """Round trip a physical reference. Reject hidden, wrong-slot or partial bytes."""
        if 'bytes' in location and self.bytes_at:
            a,b = [bisect.bisect_left(self.bytes_at,i) for i in location['bytes']]
        elif self.runs and location.get('slots'):
            physical=self.origin.get('source_slots')
            if physical:
                positions={(r['xpath'],r['slot']):run[0] for r,run in zip(physical,self.runs,strict=True)}
            else:
                positions={(tuple(path),slot):a for a,_,path,slot in self.runs}
            spans = []
            for item in location['slots']:
                key=item.get('xpath') if physical else tuple(item.get('path',()))
                base = positions.get((key,item['slot']))
                if base is None:
                    raise Conflict('找不到原始節點')
                spans.append([base+i for i in item['cp']])
            a,b = spans[0][0]-self.origin_start,spans[-1][1]-self.origin_start
        else:
            a,b = location['ref']['cp']
        expected = self.locate(a,b)
        # The owning unit and its markup positions may have changed with grouping.
        if any(location.get(k)!=v for k,v in expected.items() if k not in ('unit','editable','working')):
            raise Conflict('段落或版本無法對齊')
        return a,b

    def draft_at(self, ref):
        a,b = ref['cp']
        if self.target_ref(a,b)!=ref:
            raise Conflict('目前選稿已改變，無法沿用舊位置')
        return self.target[a:b]

    def target_ref(self, start, end):
        if self.alignment!='block' or self.target is None:
            raise ValueError('譯文缺少可驗證的段落對齊')
        return dict(block=self.key,revision=self.revision,hash=sha(self.target),cp=[start,end],
                    utf16=utf16_range(self.target,start,end),
                    editable=editable_ranges(self.target_offsets,start,end))

    def aligned(self, start, end):
        check_range(len(self.text),start,end)
        # Block boundaries prove only a whole-block correspondence. A smaller
        # selection requires a separately verified source/target alignment.
        if self.alignment!='block':
            return None
        if (start,end)==(0,len(self.text)):
            return self.target_ref(0,len(self.target))
        # A name may move relative to the rest of the sentence. Such a
        # pair proves only that exact range, not the text on either side.
        pair = dict(self.ruby_pairs).get((start,end))
        if pair:
            return self.target_ref(*pair)
        offsets = dict(self.anchors)
        if start in offsets and end in offsets and offsets[start]<offsets[end]:
            return self.target_ref(offsets[start],offsets[end])
        return None


def selected_parts(unit):
    raw = unit.get('selected_text')
    parts = unit.get('parts') or [unit]
    empty = [None]*len(parts)
    if not unit.get('selected') or not raw:
        return empty
    try:
        epub.validate_text(unit,raw)
        values = split_unit(unit,raw)
        if len(values)!=len(parts):
            return empty
        return values
    except ValueError:
        return empty


def adapter_anchors(block, pairs):
    """Keep only independently verified, two-sided adapter cut points."""
    if not block.target or not pairs:
        return ()
    source = block.source_offsets
    target = block.target_offsets
    a = bisect.bisect_right(pairs,(source[0],float('inf')))
    cuts = [(0,0)]
    for x,y in pairs[a:]:
        if x>source[-1]:
            break
        if (not target[0]<y<=target[-1] or
            x not in source or y not in target):
            return ()
        cuts.append((bisect.bisect_left(source,x),bisect.bisect_left(target,y)))
    cuts.append((len(source),len(target)))
    if len(cuts)<=2:
        return ()
    left = set(cluster_edges(block.text))
    right = set(cluster_edges(block.target))
    return tuple((x,y) for x,y in cuts if x in left and y in right)


def verified_cuts(store, unit):
    """Check the actual raw strings before deriving any finer correspondence."""
    import review_alignment
    if not unit.get('selected') or not unit.get('revision_request'):
        return ()
    revision = {'request':unit['revision_request'],'text':unit['selected_text']}
    # A normalized marker may stand for several display characters. Only
    # unmarked text can map normalized offsets directly to the editable text.
    if unit.get('mapping') or unit.get('boundaries'):
        raw = review_alignment.stored_alignment(store,unit,revision)
        proof = (raw or {}).get('inline')
        if isinstance(proof,dict) and proof.get('version')==1:
            unit['_inline_proof'] = proof
        return ()
    manifest = review_alignment.saved_manifest(store,unit,revision)
    if not manifest:
        return ()
    pairs = [(row['source_cp'][1],row['editable_cp'][1]) for row in manifest['spans']]
    prev = (0,0)
    for x,y in pairs:
        if x<=prev[0] or y<=prev[1]:
            return ()
        prev = (x,y)
    return tuple(pairs)


def attach_proof(block, proof, wire, mapping):
    """Re-read the current draft's exact ruby nodes. Never reuse stale positions."""
    def records(key):
        return [note for note in proof.get(key,[]) if isinstance(note,dict) and note.get('block')==block.block]
    block.local_retries = tuple(tuple(r['cp']) for r in records('local_retries')
                                if isinstance(r.get('cp'),list) and len(r['cp'])==2
                                and all(type(i) is int for i in r['cp']) and 0<=r['cp'][0]<r['cp'][1]<=len(block.text))
    entries = records('annotations')
    if not entries:
        return
    try:
        targets = ruby_targets(wire,mapping,block.target,include_empty=True)
    except ValueError:
        return
    originals = [m['cp'] for m in block.attachments if m['kind']=='ruby']
    if len(entries)!=len(targets) or len(entries)!=len(originals):
        return
    verified = []
    original_only = []
    for note,cp,pair in zip(entries,originals,targets,strict=True):
        if cp!=note.get('cp') or block.text[slice(*cp)]!=note.get('base'):
            return
        if note.get('source_only') is True and note.get('draft_cp') is None and pair[0]==pair[1]:
            original_only.append(tuple(cp))
            continue
        if pair!=note.get('draft_cp') or not block.target[slice(*pair)].strip():
            return
        verified.append((tuple(cp),tuple(pair)))
    block.ruby_pairs = tuple(verified)
    block.source_only_ruby = tuple(original_only)


def project(units, version, section, *, rows=None, nodes=None, raw=None, codec=None):
    """Rebuild positions directly from visible source blocks, independent of grouping."""
    seen = set()
    blocks = []
    for unit in units:
        if sha(unit['source_text']) != unit['source_sha256']:
            raise Conflict('原文區塊版本不符')
        parts = unit.get('parts') or [unit]
        sources = split_unit(unit,unit['source_text'])
        targets = selected_parts(unit)
        for part,(s_pos,s_raw),draft in zip(parts,sources,targets,strict=True):
            if s_raw!=part['source_text']:
                raise Conflict('原始段落與工作單元不一致')
            bid = part.get('block_id',part['id'])
            if bid in seen:
                raise Conflict('重複的段落定位')
            seen.add(bid)
            text, offsets = inline_text(s_raw,part['mapping'])
            origin = part.get('origin',{})
            runs, marks, byte_positions = [], [], ()
            a,b = part.get('source_slice',[0,len(text)])
            if rows is not None:
                row = rows.get(bid)
                if row is None or row['section']!=section or row['node']!=part['node']:
                    raise Conflict('來源章節或段落已變動')
                origin = json.loads(row['origin'])
                original=row['text']
                if (not 0<=a<b<=len(original) or text!=original[a:b] or
                        original[:a].strip() or original[b:].strip() or sha(original)!=row['text_hash']):
                    raise Conflict('可讀文字與來源位置不相符')
                if codec:
                    byte_positions = byte_map(original,origin,raw,codec)[a:b+1]
                else:
                    node = nodes[row['node']]
                    runs,marks = node_map(node)
                    if series_source.text(node)!=original:
                        raise Conflict('原文節點與結構稿內容不同')
                    for mark in marks:
                        left,right=mark['cp']
                        if not a<=left<=right<=b:
                            raise Conflict('清理範圍超過圖位或注音位置')
                        mark['cp']=[left-a,right-a]
            breaks=()
            if rows is None and part['mapping']:
                # Legacy works have host tokens but no separate DOM table.
                marks,breaks = inline_layout(s_raw,part['mapping'],text)
            if not text.strip():
                continue
            target = None
            draft_offsets = ()
            aligned = 'unavailable' if unit.get('selected') else 'missing'
            if draft is not None:
                t_pos,t_raw = draft
                visible, index = inline_text(t_raw,part['mapping'])
                if visible.strip():
                    target = visible
                    draft_offsets = tuple(t_pos+i for i in index)
                    aligned = 'block'
            key = series_source.stable('position-v1',version,section,bid)
            blocks.append(Block(key,bid,version,section,part.get('kind','paragraph'),text,origin,
                                runs,marks,byte_positions,tuple(s_pos+i for i in offsets),
                                unit['id'],unit['ordinal'],unit.get('protection',''),unit.get('selected'),
                                target,draft_offsets,aligned,bool(part.get('gap_before')),
                                bool(part.get('hard_break_before'))))
            blocks[-1].origin_start=a
            blocks[-1].line_breaks=tuple(sorted(breaks))
            if target and unit.get('_inline_proof'):
                attach_proof(blocks[-1],unit['_inline_proof'],t_raw,part['mapping'])
            blocks[-1].anchors = adapter_anchors(blocks[-1],unit.get('_verified_cuts'))
    return blocks


def txt_codec(scan,raw):
    codec = scan['encoding']
    if codec=='utf-16':
        return 'utf-16-le' if raw.startswith(codecs.BOM_UTF16_LE) else 'utf-16-be'
    return codec


def section_view(db, scan, chapter, units, raw=None, *, reference=False):
    sid = chapter['source_section']
    rows = {r['id']:r for r in db.execute('SELECT * FROM blocks WHERE section=? ORDER BY node',(sid,))}
    txt = scan['source_format']=='txt'
    nodes = None if txt else list(manuscript.body_for(db,chapter['path']).iter())
    blocks=project(units,scan['original_sha256'],sid,rows=rows,nodes=nodes,raw=raw,
                   codec=txt_codec(scan,raw) if txt else None)
    if reference:
        import reference_boundaries
        reference_boundaries.annotate(blocks,rows.values(),nodes)
    return blocks


def load(store,bid,number,*,reference=False):
    """Read one published chapter. Caller holds Store.lock; no DB writes or model calls."""
    import finalization
    r = store.db.execute('SELECT language,chapters FROM books WHERE id=?',(bid,)).fetchone()
    if not r:
        raise ValueError('找不到作品')
    chapters = json.loads(r['chapters'])
    if type(number) is not int or not 0<=number<len(chapters) or chapters[number]['id']!=number:
        raise ValueError('章節已變更，請重新選擇')
    chapter = chapters[number]
    units = []
    for row in store.rows('''SELECT u.id,u.chapter,u.ordinal,u.data,u.selected,u.version,u.locked,u.book,
       r.text AS selected_text,r.request AS revision_request,d.unit AS has_draft FROM units u
       LEFT JOIN revisions r ON r.id=u.selected AND r.unit=u.id
       LEFT JOIN workspace_drafts d ON d.unit=u.id
       WHERE u.book=? AND u.chapter=? AND NOT EXISTS(SELECT 1 FROM unit_groups g WHERE g.member=u.id)
       ORDER BY u.ordinal''',(bid,number)):
        unit = json.loads(row.pop('data'))
        unit.update(row)
        state = finalization.status(store,unit)['state']
        unit['protection'] = ('draft' if unit['has_draft'] else state if state in ('finalized','stale')
                              else 'locked' if unit['locked'] else '')
        unit['_verified_cuts'] = verified_cuts(store,unit)
        units.append(unit)
    current = manuscript.current(store,bid)
    if current:
        scan = current[0]
        path = manuscript.original_path(store,bid,scan)
        raw = path.read_bytes() if scan['source_format']=='txt' else None
        if raw is not None and epub.digest(raw)!=scan['original_sha256']:
            raise Conflict('TXT 原稿已變動，暫停定位')
        with manuscript.open_book(path,scan) as db:
            blocks = section_view(db,scan,chapter,units,raw,reference=reference)
    else:
        blocks = project(units,'legacy:'+bid,str(number))
    return chapter,units,blocks
