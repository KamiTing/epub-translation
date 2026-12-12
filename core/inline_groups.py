"""B01. Project an authorized work unit to plain lines and bind them back locally.

The model has no access to the markup map. Visible code points, host offsets
and translated offsets are different coordinate systems. A full line can be
written only if every interior attachment has an unambiguous destination.
"""
from collections import defaultdict
from dataclasses import dataclass
import re

import epub
import context_boundaries as boundaries
import context_positions as positions
from context_positions import ruby_targets
from input_integrity import InputBlocked
from segmentation import MARKER
from term_forms import mappings

_NEWLINE=re.compile(r'\r\n|[\r\n\v\f\x1c-\x1e\x85\u2028\u2029]')
_ARTIFACT=re.compile(r'[［\[]{1,2}\s*[\da-f]{8}\s*[:：]\s*\d+|</?(?:[\w.-]+:)?(?:ruby|rt|rp|rb|rtc|img|image|br|em|strong|span|a|sup|sub|think)\b|<\|im_(?:start|end)\|>',re.I)


def check_prompt(prompt):
    # User-supplied notes can also contain copied work-file markers.
    if _ARTIFACT.search(prompt.replace('<|im_start|>','').replace('<|im_end|>','')):
        raise InputBlocked('初譯輸入含有內部定位或讀音標記，已停止派送。',code='INLINE_VISIBLE_TEXT')


def check_visible(text):
    if not isinstance(text,str) or not text.strip() or _ARTIFACT.search(text):
        raise InputBlocked('初譯文字為空或混入格式標記，未保存候選。',code='INLINE_VISIBLE_TEXT')


def ruby_note(source,reading):
    """The reading is a hint, never an automatic replacement or an approved alias."""
    # Katakana over a different spelling may convey a separate name or pun.
    other=bool(reading and source.strip()!=reading and re.search(r'[ァ-ヴA-Za-z一-龯]',reading))
    return dict(base=source,reading=reading,check=other,emphasis=epub.ruby_emphasis(reading))


@dataclass(frozen=True)
class Line:
    paragraph: int
    block: str
    cp: int
    start: int
    end: int
    text: str
    # (offset in readable line, exact raw token sequence retained by the host)
    slots: tuple
    # (start, end, kind) of spans within this line, including nested spans
    spans: tuple

    def record(self):
        return dict(paragraph=self.paragraph,block=self.block,cp=[self.cp,self.cp+len(self.text)],
                    source_cp=[self.start,self.end],slots=[p for p,_ in self.slots])

    def pieces(self):
        """Exact independently writable text slots for this line only."""
        cursor=0
        for pos,_ in self.slots:
            yield self.text[cursor:pos]
            cursor=pos
        yield self.text[cursor:]

    def interleave(self,parts):
        if len(parts)!=len(self.slots)+1:
            raise InputBlocked('行內文字區域數目不符。')
        values=[parts[0]]
        for value,(_,tokens) in zip(parts[1:],self.slots,strict=True):
            values.extend((tokens,value))
        return ''.join(values)

    def restore(self,target,approved):
        """No proportional offset or approximate string matching is permitted."""
        check_visible(target)
        if _NEWLINE.search(target):
            raise InputBlocked('翻譯回覆增加換行，無法核對原段落。')
        if not self.slots:
            return target
        if self.text==target:
            return self.interleave(list(self.pieces()))
        # An attachment may legitimately reach either edge after reordering.
        # Only edges backed by captured markup may move away from that edge.
        movable={p for p,_ in self.slots}
        matched={p:q for p,q in ((0,0),(len(self.text),len(target))) if p not in movable}
        safe=set(positions.cluster_edges(target))
        for left,right,_ in self.spans:
            if left==0 and right==len(self.text):
                if matched.setdefault(0,0)!=0 or matched.setdefault(right,len(target))!=len(target):
                    return None
                continue
            base=self.text[left:right]
            if not base.strip() or self.text.find(base)!=self.text.rfind(base):
                continue
            choices=approved.get(base,{base})
            if len(choices)!=1:
                continue
            word=next(iter(choices))
            a=target.find(word)
            if a<0 or a!=target.rfind(word):
                continue
            for old,new in ((left,a),(right,a+len(word))):
                if new not in safe or matched.setdefault(old,new)!=new:
                    return None
        at=[matched.get(pos) for pos,_ in self.slots]
        if None in at:
            return None
        points=[0,*at,len(target)]
        pieces=[]
        for i,(orig,a,b) in enumerate(zip(self.pieces(),points[:-1],points[1:],strict=True)):
            # Reordered particles may disappear outside a proven name. Never
            # collapse a styled or annotated span or reverse two attachments.
            if a>b or (0<i<len(self.slots) and (a==b or bool(orig.strip())!=bool(target[a:b].strip()))):
                return None
            pieces.append(target[a:b])
        for left,right,_ in self.spans:
            if left in matched and right in matched and not target[matched[left]:matched[right]].strip():
                return None
        return self.interleave(pieces)


def phonetic_only(line,unit,notes):
    """Chinese does not display ordinary Japanese furigana. If a translation
    paraphrases its base, keep the original events together as an empty
    source-only annotation. Never invent target offsets or translate a
    sequence of kanji in isolation. Only plain, non-nested ruby qualifies.
    """
    if not line.slots or not line.spans or any(kind!='ruby' for _,_,kind in line.spans):
        return False
    ranges=[(line.cp+a,line.cp+b) for a,b,_ in line.spans]
    matched=[n for n in notes if n['block']==line.block and tuple(n['cp']) in ranges]
    if len(matched)!=len(ranges) or any(
            n['check'] or n['emphasis'] or not re.fullmatch(r'[ぁ-ゖゝゞー]+',n['reading'])
            or not re.search(r'[一-龯々]',n['base']) for n in matched):
        return False
    # Refuse anchors, attributes, emphasis, links and all other structural tags.
    # Namespace declarations inserted by the XML parser carry no user data.
    openings=closings=0
    for _,tokens in line.slots:
        for key in MARKER.findall(tokens):
            raw=unit['mapping'][key]
            tag=re.sub(r'\s+xmlns(?::[\w.-]+)?="[^"]*"','',raw)
            if re.fullmatch(r'<(?:[\w.-]+:)?ruby\s*>',tag):
                openings+=1
            elif re.fullmatch(r'</(?:[\w.-]+:)?ruby\s*>',tag):
                closings+=1
            elif not re.fullmatch(r'<(?:[\w.-]+:)?(rp|rt)\s*>[^<]*</(?:[\w.-]+:)?\1\s*>',tag):
                return False
    return openings==closings==len(ranges)


def annotated_draft(unit,result,notes,source_only=()):
    # Save actual visible offsets after conversion, never word-length ratios.
    by_block=defaultdict(list)
    for note in notes:
        by_block[note['block']].append(note)
    entries=[]
    parts=unit.get('parts') or [unit]
    for part,(_,wire) in zip(parts,positions.split_unit(unit,result),strict=True):
        block=part.get('block_id',part['id'])
        if block not in by_block:
            continue
        text,_=positions.inline_text(wire,part['mapping'])
        pairs=ruby_targets(wire,part['mapping'],text,include_empty=True)
        edges=set(positions.cluster_edges(text))
        if len(pairs)!=len(by_block[block]):
            raise InputBlocked('譯文中的讀音底字數目不同，請核對這一段。')
        for note,(a,b) in zip(by_block[block],pairs,strict=True):
            if (block,*note['cp']) in source_only and a==b and a in edges:
                entries.append(dict(note,draft_cp=None,source_only=True))
                continue
            if a not in edges or b not in edges or not text[a:b].strip():
                raise InputBlocked('譯文的讀音底字不完整，請核對這一段。')
            entries.append(dict(note,draft_cp=[a,b]))
    if len(entries)!=len(notes):
        raise InputBlocked('缺少讀音的來源位置。')
    return entries


def approved_targets(terms):
    result=defaultdict(set)
    for term in terms:
        if term.get('kind')=='記憶':
            continue
        for source,target in mappings(term):
            if source and target:
                result[source].add(target)
    return result


def atomic_forms(lines,approved):
    """Keep names with their honorifics and ruby bases intact on overflow."""
    forms=set()
    for line in lines:
        marks=[dict(cp=[a,b],kind=kind) for a,b,kind in line.spans]
        spans,_=boundaries.spans_to_keep(line.text,approved,marks)
        forms.update(line.text[a:b] for a,b in spans if a<b)
    return forms


def _line(source,b,index,first,last,marks,points,origin):
    start,end=first,last
    while first<last and b.text[first].isspace():
        first+=1
    while first<last and b.text[last-1].isspace():
        last-=1
    if first==last:
        return None
    off=b.source_offsets
    left,right=off[first],off[last-1]+1
    slots=[(i-first,source[off[i-1]+1:off[i]]) for i in range(first+1,last)
           if off[i-1]+1!=off[i]]
    spans=tuple((l-first,r-first,m['kind']) for m in marks for l,r in [m['cp']]
                if first<=l<r<=last)
    # Include adjacent opening/closing markup if it belongs to this line.
    # A break or an image stays physically between the two translated runs.
    if (first==0 or first>start) and first not in points and any(a==0 for a,_,_ in spans):
        prefix=off[first-1]+1 if first else origin[0]
        if prefix<left:
            slots.insert(0,(0,source[prefix:left]))
            left=prefix
    if (last==len(off) or last<end) and last not in points and any(z==last-first for _,z,_ in spans):
        suffix=off[last] if last<len(off) else origin[1]
        if suffix>right:
            slots.append((last-first,source[right:suffix]))
            right=suffix
    line=Line(index+1,b.block,first,left,right,b.text[first:last],tuple(slots),spans)
    check_visible(line.text)
    if line.interleave(list(line.pieces()))!=source[line.start:line.end]:
        raise InputBlocked('格式回寫預檢失敗，未派送這段。')
    return line


@dataclass
class Plan:
    source: str
    groups: list
    annotations: list

    @property
    def lines(self):
        return [r for group in self.groups for r in group]

    def compose(self,values):
        src,dst=[],[]
        cursor=0
        for line,value in zip(self.lines,values,strict=True):
            if not isinstance(value,str) or not value.strip() or line.start<cursor:
                raise InputBlocked('初譯尚有未對齊的內容，未保存部分候選。')
            gap=self.source[cursor:line.start]
            part=self.source[line.start:line.end]
            if MARKER.findall(part)!=MARKER.findall(value):
                raise InputBlocked('行內格式的順序或數目已改變。')
            src.extend((gap,part))
            dst.extend((gap,value))
            cursor=line.end
        src.append(self.source[cursor:])
        dst.append(self.source[cursor:])
        if ''.join(src)!=self.source:
            raise InputBlocked('句群範圍不完整，未保存候選。')
        return src,dst


def plan(unit,terms=(),rules=(),limit=4096):
    """One unit is the outer permission boundary. Never import adjacent units."""
    if unit.get('locked') or unit.get('protection') or unit.get('has_draft'):
        raise InputBlocked('原文區塊受到保護，未派送初譯。')
    source=unit['source_text']
    parts=unit.get('parts') or [unit]
    if len(parts)!=len(unit.get('boundaries',[]))+1:
        raise InputBlocked('原文段落與邊界數目不符。')
    if any(part.get('chapter')!=unit.get('chapter') or part.get('resource')!=unit.get('resource')
           or part.get('locked') or part.get('protection') or part.get('has_draft') for part in parts):
        raise InputBlocked('句群跨越章節或受保護段落。')
    tokens=MARKER.findall(source)
    if (len(set(tokens))!=len(tokens) or set(tokens)!=set(unit['mapping']) or
            any(unit['mapping'].get(k)!=v for p in parts for k,v in p['mapping'].items())):
        raise InputBlocked('原稿的定位或行內內容與工作單元不同。')
    blocks=positions.project([unit],unit.get('book','work'),str(unit.get('chapter',0)))
    if len(blocks)!=len(parts):
        raise InputBlocked('原稿含無法定位的空白區塊，請檢查原文。')
    objects={}
    locations=positions.split_unit(unit,source)
    annotations=[]
    for i,(b,p) in enumerate(zip(blocks,parts,strict=True)):
        marks,points=b.attachments,b.line_breaks
        base=locations[i][0]
        objects[i]=marks,points,(base,base+len(p['source_text']))
        for m in marks:
            if m['kind']=='ruby':
                a,z=m['cp']
                annotations.append(dict(paragraph=i+1,block=b.block,cp=[a,z],
                                        **ruby_note(b.text[a:z],m.get('reading',''))))
    reveals=boundaries.rule_edges(blocks,rules,{unit['id']:unit})
    names=approved_targets(terms)
    spans=boundaries.index(blocks,names,reveals,limit=limit)
    batches=[]
    for indices in boundaries.windows(spans,limit,max_items=32):
        # Equal-scope sentences in one source paragraph stay one physical line.
        regions=[]
        for n in indices:
            s=spans[n]
            if s.protect=='unsafe':
                raise InputBlocked('第 %d 段含跨越揭露點或超出預算的不可拆分文字。'%(s.index+1))
            if s.protect=='scene':
                continue
            if regions and regions[-1][0]==s.index and regions[-1][2]==s.start:
                regions[-1][2]=s.end
            else:
                regions.append([s.index,s.start,s.end])
        batch=[]
        for i,start,end in regions:
            b=blocks[i]
            marks,points,origin=objects[i]
            boundaries_here={start,end}|{p for p in points if start<p<end}
            for m in _NEWLINE.finditer(b.text,start,end):
                boundaries_here.update(m.span())
            offsets=sorted(boundaries_here)
            for a,z in zip(offsets,offsets[1:]):
                line=_line(source,b,i,a,z,marks,points,origin)
                if line:
                    batch.append(line)
        if batch:
            batches.append(batch)
    return Plan(source,batches,annotations)
