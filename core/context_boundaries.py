"""Rebuildable sentence index. No network or model dependencies.

Signals describe punctuation and local evidence, not established identities.
The source block owns the text. A window is a disjoint selection of spans.
"""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
import re

from context_positions import cluster_edges
import segmentation

OPEN = dict(zip('「『“‘（【《〈(', '」』”’）】》〉)'))
STOP = re.compile(r'[。！？!?…]+[」』”’）】》〉)]*|[.．](?![0-9０-９])(?=\s|$)|\r\n?|\n')
CLAUSE = re.compile(r'[，、；：,:;]+|\s+')
QUESTION = re.compile(r'[?？]|(?:ですか|ますか|なのか|かい|かな|嗎|吗|呢)[。…」』”\s]*$')
DIALOGUE = re.compile(r'^\s*[「『“‘"]')
SPEAKER = re.compile(
    r'(?:[」』”][、，,]?\s*(?:と|って|と[、，]|她|他|我)|(?:と|が|は)(?:言った|答えた|訊いた|叫んだ|尋ねた|呟いた)|'
    r'(?:說|问|問|答道|喊道|低語|说道|說道)[：:，,]\s*[「『“]?|^(?:と|って)[、，]?\S{0,16}(?:は|が|言))')
SCENE = re.compile(r'^(?:◇|◆|※|✦|✧|＊|☆|★|✶|❖|☙|✽|✳|✣|✻|\*|[─━—]{2,})(?:[\s◇◆※✦✧＊☆★✶❖☙✽✳✣✻*─━—]*)$')
SHIFT = re.compile(r'^\s*(?:一方[、，]|その頃[、，]|数[日年]後[、，]|翌朝[、，]|另一邊[，、]|與此同時[，、]|幾年後[，、]|【[^】]{1,32}(?:視点|視角)】)')
# A hint can restrict access. It can never authorize a name or a new fact.
HINT = re.compile(r'(?:本名|真名|正体|真の名|実は|真實身分|真正(?:的)?(?:身分|身份|名字)|其實是|原來是)')
SUFFIX = r'(?:お嬢様|ちゃん|さん|くん|さま|せんせい|様|君|殿下|陛下|殿|先輩|先生|小姐|女士|大人|公爵|閣下)'
HONORIFIC = re.compile(SUFFIX)
NAME = re.compile(r'[ァ-ヴー]{2,}(?:・[ァ-ヴー]+)*|[一-龥]{1,8}(?='+SUFFIX+')')
ATOMIC = re.compile(
    r'\[\[[\da-f]{8}:\d+\]\]|[0-9０-９]+(?:[.,，．:/][0-9０-９]+)*(?:\s?(?:キロメートル|メートル|公斤|公里|公尺|公分|小時|歲|円|年|月|日|時|分|秒|万|萬|億|％|%|[a-zA-Z]+))?'
    r'|[a-zA-Z][a-zA-Z0-9]*(?:[._’\x27-][A-Za-z0-9]+)*')
NON_BODY = {'scene','contents','publication'}


def speaker_hint(text):
    # Explicit attribution only. A question and its answer do not establish
    # either identity. Keep the candidate attached to this exact sentence.
    cue = re.search(
        r'(?:^|[」』”][、，,]?)\s*(?:と[、，]?)?'
        r'([一-龥ぁ-んァ-ヴー・A-Za-z]{1,18}?)'
        r'(?:[はが](?:言った|答えた|訊いた|叫んだ|尋ねた|呟いた)|'
        r'(?:說道|答道|問道|說|问|問|喊道)[：:，,。]|[：:]\s*[「『“])',text)
    if cue and cue.group(1) not in ('と','は','が','私','我','彼','彼女','他','她'):
        return cue.group(1)
    return None


def spans_to_keep(text, terms, attachments):
    spans = [(m.start(),m.end()) for m in ATOMIC.finditer(text)]
    flags = set()
    for token in terms:
        if not token:
            continue
        i = text.find(token)
        while i>=0:
            j = i+len(token)
            honor = HONORIFIC.match(text,j)
            spans.append((i,honor.end() if honor else j))
            flags.add('專名')
            i = text.find(token,i+1)
    for m in NAME.finditer(text):
        honor = HONORIFIC.match(text,m.end())
        spans.append((m.start(),honor.end() if honor else m.end()))
        flags.add('專名候選')
    for m in HONORIFIC.finditer(text):
        spans.append((max(0,m.start()-1),m.end()))
        flags.add('敬稱')
    for obj in attachments:
        if obj['kind']=='ruby':
            spans.append(tuple(obj['cp']))
            flags.add('注音')
    return spans,flags


def safe_edges(text, spans):
    ranges = sorted(spans)
    idx = end = 0
    for edge in cluster_edges(text):
        while idx<len(ranges) and ranges[idx][0]<edge:
            end = max(end,ranges[idx][1])
            idx += 1
        if edge>=end:
            yield edge


@dataclass(frozen=True)
class Span:
    index: int
    block: object
    start: int
    end: int
    scene: int
    epoch: int
    flags: tuple
    join: int
    depth: int
    protect: str
    cut: str

    @property
    def text(self):
        return self.block.text[self.start:self.end]

    @property
    def scope(self):
        return (self.block.source_version,self.block.section,self.scene,self.epoch)

    @property
    def ref(self):
        return self.block.ref(self.start,self.end)


def rule_edges(blocks, rules, units=None):
    """A reveal inside markup or a grapheme is fenced on both sides.

    The evidence sentence may itself reveal a secret. Fence its start as
    well as the first offset at which the claim can be used as background.
    """
    result = {}
    by_unit = {}
    for b in blocks:
        by_unit.setdefault(b.unit,[]).append(b)

    def mark(key,pos):
        rows = by_unit.get(key,[])
        for b in rows:
            cp = bisect_left(b.source_offsets,pos)
            if cp < len(b.text):
                result.setdefault(b.key,set()).add(cp)
                return
        # The next unit may be the first place where a rule is usable.
        # Do not let a trailing marker erase the grant boundary.
        if rows:
            b = rows[-1]
            result.setdefault(b.key,set()).add(len(b.text))

    for rule in rules:
        for mention in rule.get('eligible_mentions',[]):
            if mention['minimum_cp']:
                mark(mention['unit_id'],mention['minimum_cp'])
        if units:
            from name_rules import raw_boundary
            last = rule.get('revealed_at',{})
            for ev in rule.get('evidence',[]):
                key = ev['unit_id']
                if (key in units and key==last.get('unit_id') and
                        ev['end_cp']==last.get('end_cp')):
                    mark(key,raw_boundary(units[key],ev['start_cp']))
    return result


def _cuts(text, edges, stops, fences, limit):
    """Take a whole sentence, then a clause, then a valid grapheme."""
    ends = sorted(set(stops) & set(edges) | {len(text)} | fences)
    if len(text.encode())<=limit:
        for end in ends:
            yield end,'sentence'
        return
    size = [0]
    for ch in text:
        size.append(size[-1]+len(ch.encode()))
    clauses = sorted({m.end() for m in CLAUSE.finditer(text)} & set(edges))
    start = 0
    for end in ends:
        while size[end]-size[start]>limit:
            stop = bisect_right(size,size[start]+limit)-1
            k = bisect_right(clauses,stop)
            cut = clauses[k-1] if k else 0
            kind = 'clause'
            if cut<=start:
                cut = edges[bisect_right(edges,stop)-1]
                kind = 'grapheme'
            if cut<=start:
                cut = edges[bisect_right(edges,start)]
                kind = 'oversize'
            yield cut,kind
            start = cut
        if end>start:
            yield end,'sentence'
        start = end


def index(blocks, terms=(), reveals=None, limit=2048):
    """Assign one and only one span to each non-empty block code point."""
    if type(limit) is not int or limit<1:
        raise ValueError('分界預算無效')
    reveals = reveals or {}
    spans = []
    scene = -1
    epoch = 0
    stack = []
    previous = None
    terms = tuple(set(terms))
    for number,b in enumerate(blocks):
        text = b.text
        kind = 'scene' if (SCENE.fullmatch(text.strip()) or segmentation.SCENE.fullmatch(text.strip())) else b.kind
        special = kind in NON_BODY or kind in ('heading','caption')
        chapter = not previous or (b.source_version,b.section)!=(previous.block.source_version,previous.block.section)
        if chapter or special or SHIFT.match(text) or '獨立區塊' in previous.flags:
            scene += 1
            stack.clear()
        atomic,block_flags = spans_to_keep(text,terms,b.attachments)
        edges = list(safe_edges(text,atomic))
        # TXT keeps physical line endings. A newline following a closing quote
        # belongs to that turn, never to a separate answer or translation.
        stops = []
        for match in STOP.finditer(text):
            if stops and not text[stops[-1]:match.end()].strip():
                stops[-1] = match.end()
            else:
                stops.append(match.end())
        if stops and not text[stops[-1]:].strip():
            stops[-1] = len(text)
        fences = set()
        uncertain = set()
        for cp in reveals.get(b.key,()):
            if type(cp) is not int or not 0<=cp<=len(text):
                raise ValueError('揭露位置不在段落內')
            before = edges[bisect_right(edges,cp)-1]
            fences.add(before)
            if before!=cp:
                uncertain.add(before)
                fences.add(edges[bisect_left(edges,cp)])
        leading = len(text)-len(text.lstrip())
        for match in HINT.finditer(text):
            cp = match.start() if match.start()>leading else 0
            # Do not join the preceding sentence with a disclosure.
            fences.add(edges[bisect_right(edges,cp)-1])
        if 0 in fences:
            epoch += 1
        start = 0
        for end,cut in _cuts(text,edges,stops,fences-{0},limit):
            raw = text[start:end]
            flags = set()
            if chapter and start==0:
                flags.add('章首')
            if special:
                flags.add('獨立區塊')
            if kind=='scene' or start==0 and SHIFT.match(text):
                flags.add('場景切換')
            if start==0 and (b.gap or b.hard_break):
                flags.add('排版間隔')
            if not start and previous and previous.epoch!=epoch and previous.block.key in reveals and len(previous.block.text) in reveals[previous.block.key]:
                flags.add('揭露分界')
            if start in fences:
                flags.add('揭露分界' if start in reveals.get(b.key,()) else '可能揭露')
            if start in uncertain:
                flags.add('揭露位置待確認')
            if block_flags:
                if start==0 and end==len(text):
                    flags.update(block_flags)
                else:
                    flags.update(spans_to_keep(raw,terms,())[1])
                    if any(a['kind']=='ruby' and a['cp'][0]<end and start<a['cp'][1] for a in b.attachments):
                        flags.add('注音')
            if cut!='sentence':
                flags.add({'clause':'分句','grapheme':'字素分片','oversize':'不可安全拆分'}[cut])
            depth = len(stack)
            if depth or DIALOGUE.search(raw):
                flags.add('對話')
            if QUESTION.search(raw):
                flags.add('問句')
            if SPEAKER.search(raw) or speaker_hint(raw):
                flags.add('說話者提示')
            for ch in raw:
                if ch in OPEN:
                    stack.append(OPEN[ch])
                elif stack and ch==stack[-1]:
                    stack.pop()
            join = 0
            if previous and previous.scope==(b.source_version,b.section,scene,epoch):
                if '問句' in previous.flags and raw.strip() and '問句' not in flags and ('對話' in flags or len(raw.strip())<=45):
                    flags.add('可能回答')
                    join = 8
                if '說話者提示' in flags and '對話' in previous.flags or '對話' in flags and '說話者提示' in previous.flags:
                    join = max(join,7)
                if depth:
                    join = max(join,6)
                elif '對話' in flags and '對話' in previous.flags:
                    join = max(join,3)
                if start or not previous.text.rstrip().endswith(tuple('。！？!?…」』”．.')):
                    join = max(join,2)
            protection = b.protection or (kind if kind in NON_BODY else '')
            if cut=='oversize' or start in uncertain:
                protection = protection or 'unsafe'
            previous = Span(number,b,start,end,scene,epoch,tuple(sorted(flags)),join,depth,protection,cut)
            spans.append(previous)
            if end in fences:
                epoch += 1
            start = end
    return spans


def windows(spans, limit, *, max_items=24, cost=None):
    """Bounded lookback. Never pack through a hard fence to fill capacity."""
    if limit<1 or max_items<1:
        raise ValueError('取窗容量無效')
    measure = cost or (lambda s:len(s.text.encode()))
    run = []
    count = 0
    for i,span in enumerate(spans):
        if run and (span.scope!=spans[i-1].scope or span.protect!=spans[i-1].protect):
            yield run
            run = []
            count = 0
        weight = measure(span)
        if run and (count+weight>limit or len(run)>=max_items):
            pivot = len(run)
            # Prefer not to separate a question, speaker cue or unfinished quote.
            for j in range(len(run)-1,max(0,len(run)-6),-1):
                if spans[run[j]].join < spans[run[pivot] if pivot<len(run) else i].join:
                    pivot = j
            yield run[:pivot]
            run = run[pivot:]
            count = sum(measure(spans[k]) for k in run)
            if run and count+weight>limit:
                yield run
                run = []
                count = 0
        run.append(i)
        count += weight
    if run:
        yield run
