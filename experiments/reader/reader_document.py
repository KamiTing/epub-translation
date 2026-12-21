"""閱讀器 R02。不可變的單章工作稿，所有公開選文座標皆為 UTF-16。

片段內部與原稿範圍使用 Unicode 碼點。原稿位置永遠屬於建立文件時的
版本，切片保留原片段識別與位移。畫面自動折行沒有對應的文件元素。
"""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass, replace
from functools import cached_property
from hashlib import sha256
import re
import unicodedata

from context_positions import cluster_edges


LINE = '\u2028'
OBJECT = '\ufffc'
_BREAKS = '\n' + LINE


def normalize(text):
    if not isinstance(text, str):
        raise ValueError('輸入必須是文字')
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    if any(c == OBJECT or c not in '\n\t' and unicodedata.category(c) in ('Cc', 'Cs', 'Zp')
           for c in text):
        raise ValueError('文字含有保留物件、控制碼或不完整字元')
    return text


@dataclass(frozen=True)
class SourceRange:
    block: str
    start: int
    end: int
    version: str


@dataclass(frozen=True)
class Original:
    """來源定位與原有選稿依據。origin、mapping 是未執行的 JSON 字串。"""
    source: SourceRange
    text: str
    paragraph_id: str
    unit: str
    status: str = 'selected'
    revision: str | None = None
    version: int = 0
    protection: str = ''
    origin: str = '{}'
    mapping: str = '{}'
    raw_source: str = ''
    raw_target: str | None = None


@dataclass(frozen=True)
class Revision:
    id: str
    unit: str
    text: str
    author: str
    created: float
    request: str | None


@dataclass(frozen=True)
class Alignment:
    sources: tuple[SourceRange, ...]
    precision: str  # exact 指有證據的對應範圍，最細可能僅到原段，不能推論逐字對譯。


@dataclass(frozen=True)
class Fragment:
    id: str
    offset: int
    text: str
    sources: tuple[SourceRange, ...]
    kind: str = 'text'

    def cut(self, start, end):
        if start == 0 and end == len(self.text):
            return self
        return replace(self, offset=self.offset + start, text=self.text[start:end])


def fragments(key, text, sources, offset=0):
    """結構可提供空段插入點的來源提示，本身不構成譯文。"""
    for match in re.finditer(r'[^\n\u2028\ufffc]+|[\n\u2028\ufffc]', text):
        value = match[0]
        kind = {'\n': 'paragraph', LINE: 'line', OBJECT: 'object'}.get(value, 'text')
        yield Fragment(key, offset + match.start(), value, sources, kind)


@dataclass(frozen=True)
class Protected:
    start: int
    end: int
    kind: str
    detail: str = ''
    whole: bool = False  # 區塊保護包含首尾的插入點


@dataclass(frozen=True)
class Anchor:
    fragment: str
    offset: int
    affinity: str


def _affinity(side):
    if side not in ('left', 'right'):
        raise ValueError('接縫方向應為 left 或 right')


def _body(text):
    return text.replace('\n', '').replace(LINE, '')


def _boundaries(text):
    # LF、段內換行與 Tab 強制分開字素，兩側都可放游標。
    start = 0
    edges = [0]
    for match in re.finditer(r'[\n\u2028\t]', text):
        edges.extend(start+i for i in cluster_edges(text[start:match.start()]) if i)
        start = match.end()
        edges.append(start)
    edges.extend(start+i for i in cluster_edges(text[start:]) if i)
    return tuple(edges)


def _reflow(selected, replacement, key, sources):
    """以不含換行的正文順序逐片沿用，只生成新換行。"""
    old = iter(p for p in selected if p.kind not in ('paragraph', 'line'))
    pos = 0
    for new in fragments(key, replacement, sources):
        if new.kind != 'text':
            yield new
            continue
        length = len(new.text)
        while length:
            if not pos:
                piece = next(old)
            size = min(length, len(piece.text) - pos)
            yield piece.cut(pos, pos + size)
            pos = (pos + size) % len(piece.text)
            length -= size


@dataclass(frozen=True)
class ReaderDocument:
    pieces: tuple[Fragment, ...]
    originals: tuple[Original, ...]
    protected: tuple[Protected, ...] = ()
    history: tuple[Revision, ...] = ()
    book: str = ''
    chapter: int = 0
    version: int = 0
    text_version: int = 0
    layout_version: int = 0

    @classmethod
    def from_paragraphs(cls, paragraphs, sources=None):
        """自寫例句。每一項是一段，項內既有換行一律視為軟換行。"""
        if isinstance(paragraphs, str) or isinstance(sources, str):
            raise ValueError('請逐段提供原稿和譯文')
        rows = tuple(normalize(p).replace('\n', LINE) for p in paragraphs)
        originals, pieces = [], []
        for i, (row, source) in enumerate(zip(rows, rows if sources is None else sources,
                                               strict=True), 1):
            block = f'p{i}'
            ref = SourceRange(block, 0, len(source), sha256(source.encode()).hexdigest())
            originals.append(Original(ref, source, block, block, raw_source=source, raw_target=row))
            if i > 1:
                pieces.extend(fragments('before:' + block, '\n', (originals[-2].source, ref)))
            pieces.extend(fragments(block, row, (ref,)))
        return cls(tuple(pieces), tuple(originals))

    @cached_property
    def text(self):
        return ''.join(p.text for p in self.pieces)

    @property
    def paragraphs(self):
        return tuple(self.text.split('\n'))

    @cached_property
    def _edges(self):
        return _boundaries(self.text)

    def _index_after(self, after, a, b, value):
        """整組連打只重新判定變動段落的字素。段界刪除時兩側一起重算。"""
        delta = len(value) - (b-a)
        lo = self.text.rfind('\n', 0, a) + 1
        hi = self.text.find('\n', b)
        if hi < 0:
            hi = len(self.text)
        local = _boundaries(after.text[lo:hi+delta])
        edges = (self._edges[:bisect_left(self._edges, lo)] +
                 tuple(lo+i for i in local) +
                 tuple(i+delta for i in self._edges[bisect_left(self._edges, hi)+1:]))
        extra = (self._utf16[:bisect_left(self._utf16, a)] +
                 tuple(a+i for i, c in enumerate(value) if ord(c) > 0xffff) +
                 tuple(i+delta for i in self._utf16[bisect_left(self._utf16, b):]))
        # 與 cached_property 相同，僅預填新文件的位置索引。
        after.__dict__.update(_edges=edges, _utf16=extra)

    def _edge(self, cp, affinity):
        """僅供新稿內部定位。外部輸入仍須通過嚴格的字素邊界檢查。"""
        i = bisect_left(self._edges, cp)
        return self._edges[i-1] if affinity == 'left' and self._edges[i] != cp else self._edges[i]

    @cached_property
    def _utf16(self):
        return tuple(i for i, c in enumerate(self.text) if ord(c) > 0xffff)

    def to_utf16(self, cp):
        if type(cp) is not int or not 0 <= cp <= len(self.text):
            raise ValueError('碼點位置超出章節範圍')
        i = bisect_left(self._edges, cp)
        if self._edges[i] != cp:
            raise ValueError('不能切開組合字')
        return cp + bisect_left(self._utf16, cp)

    def to_codepoint(self, offset):
        if type(offset) is not int or not 0 <= offset <= len(self.text) + len(self._utf16):
            raise ValueError('UTF-16 位置超出章節範圍')
        cp = offset - bisect_left(range(len(self._utf16)), offset,
                                  key=lambda i: self._utf16[i] + i)
        if self.to_utf16(cp) != offset:
            raise ValueError('不能切開代理對')
        return cp

    def _spans(self):
        pos = 0
        for piece in self.pieces:
            end = pos + len(piece.text)
            yield pos, end, piece
            pos = end

    def _slice(self, start, end):
        for left, right, piece in self._spans():
            if left >= end:
                break
            if start < right:
                yield piece.cut(max(0, start-left), min(right, end)-left)

    def anchor(self, offset, affinity='right'):
        _affinity(affinity)
        cp = self.to_codepoint(offset)
        for left, right, piece in self._spans():
            if right > cp or right == cp and (affinity == 'left' or cp == len(self.text)):
                return Anchor(piece.id, piece.offset + cp-left, affinity)
        return Anchor('', 0, affinity)

    def locate(self, anchor):
        """仍存在的片段可直接定位。被取代的錨點交給 Change.map_offset。"""
        _affinity(anchor.affinity)
        for left, right, piece in self._spans():
            if piece.id != anchor.fragment:
                continue
            cp = left + anchor.offset - piece.offset
            if (left < cp < right or cp == left and (not cp or anchor.affinity == 'right')
                    or cp == right and (cp == len(self.text) or anchor.affinity == 'left')):
                return self.to_utf16(self._edge(cp, anchor.affinity))
        return 0 if not self.text and not anchor.fragment else None

    def sources_for(self, start, end):
        a, b = sorted(map(self.to_codepoint, (start, end)))
        return tuple(dict.fromkeys(s for p in self._slice(a, b) if p.kind == 'text' for s in p.sources))

    def _insertion_sources(self, a, b, prefix, suffix):
        # 空段的兩側段界若各有兩個候選，交集才是該空段的來源。
        neighbors = prefix[-1:] + suffix[:1]
        sides = [p.sources for p in neighbors if p.kind == 'text' and p.sources]
        if not sides:
            sides = [p.sources for p in self._slice(a, b) if p.sources]
        if not sides:
            sides = [p.sources for p in neighbors if p.kind != 'object' and p.sources]
            if len(neighbors) == 1 and neighbors[0].id.startswith(('before:', 'break:')):
                # 自寫及匯入稿的首尾空段只有一側原始段界，依該段界的左、右原段定位。
                return neighbors[0].sources[-1:] if prefix else neighbors[0].sources[:1]
            if not neighbors:
                # 全章清空後連段界都不再存在，重寫內容只能對應整組原段。
                return tuple(o.source for o in self.originals)
            if len(sides) == 2:
                common = tuple(s for s in sides[0] if s in sides[1])
                if common:
                    return common
        return tuple(dict.fromkeys(s for side in sides for s in side))

    def alignment(self, start, end):
        sources = self.sources_for(start, end)
        return Alignment(sources, 'group' if len(sources) > 1 else 'exact' if sources else 'none')

    def targets_for(self, block):
        """同一字素可跨數個穩定片段。查詢取完整字素，保留底層各自的來源。"""
        ranges = []
        previous = ()
        for a, b, p in self._spans():
            if p.kind != 'text' or not any(s.block == block for s in p.sources):
                continue
            left = self.to_utf16(self._edge(a, 'left'))
            right = self.to_utf16(self._edge(b, 'right'))
            if ranges and (ranges[-1][1] > left or ranges[-1][1] == left and previous == p.sources):
                ranges[-1] = (ranges[-1][0], right)
            else:
                ranges.append((left, right))
            previous = p.sources
        return tuple(ranges)

    def _shift_protected(self, a, b, delta):
        for item in self.protected:
            if (a < item.end and item.start < b or
                    item.whole and a == b and item.start <= a <= item.end):
                raise ValueError(f'選文碰到受保護的{item.kind}，請縮小範圍或保留物件')
            if item.start >= b:
                item = replace(item, start=item.start + delta, end=item.end + delta)
            yield item

    def replace(self, start, end, text, *, operation=None):
        """一次套用已完成的輸入。傳回前後快照及原始選取方向，失敗不動現稿。"""
        a, b = sorted(map(self.to_codepoint, (start, end)))
        value = normalize(text)
        old = self.text[a:b]
        sources = self.sources_for(start, end)
        if value == old:
            return Change(self, self, start, end, value, 'noop', sources)
        if a == b and OBJECT in self.text[max(0, a-1):a+1]:
            raise ValueError('無法確認佔位物件旁的插入位置，請移至正文')
        guard = tuple(self._shift_protected(a, b, len(value)-len(old)))
        prefix = tuple(self._slice(0, a))
        suffix = tuple(self._slice(b, len(self.text)))
        if not sources:
            sources = self._insertion_sources(a, b, prefix, suffix)
        layout = _body(old) == _body(value)
        # 同組連打可含數個操作，提交的版號只前進一次。
        identity = self.version + 1 if operation is None else operation
        key = f'edit:{identity}:{a}:{b}:{sha256(value.encode()).hexdigest()}'
        if layout:
            middle = _reflow(self._slice(a, b), value, key, sources)
        else:
            middle = fragments(key, value, sources)
        changed_layout = layout or any(c in _BREAKS for c in old + value)
        after = replace(self, pieces=prefix + tuple(middle) + suffix, protected=guard,
                        version=self.version+1, text_version=self.text_version+int(not layout),
                        layout_version=self.layout_version+int(changed_layout))
        self._index_after(after, a, b, value)
        # 可以跨一般文字片段組字，不能把受保護物件併進新字素。
        for mark in guard:
            if (after._edge(mark.start, 'left') != mark.start or
                    after._edge(mark.end, 'right') != mark.end):
                raise ValueError(f'組字會跨過受保護的{mark.kind}，請調整輸入位置')
        return Change(self, after, start, end, value, 'layout' if layout else 'text', sources)


@dataclass(frozen=True)
class Change:
    before: ReaderDocument
    after: ReaderDocument
    start: int
    end: int
    replacement: str
    kind: str
    sources: tuple[SourceRange, ...]

    @property
    def caret(self):
        at = self.before.to_codepoint(min(self.start, self.end)) + len(self.replacement)
        return self.after.to_utf16(self.after._edge(at, 'right'))

    def inverse_range(self):
        """給原生正文的復原選文與文字。底層對照及保護狀態直接取 before。"""
        a, b = sorted(map(self.before.to_codepoint, (self.start, self.end)))
        delta = len(self.replacement) - (b-a)
        left = self.after._edge(a, 'left')
        while self.before._edge(left, 'left') != left:
            left = self.after._edge(left-1, 'left')
        right = self.after._edge(b+delta, 'right')
        while self.before._edge(right-delta, 'right') != right-delta:
            right = self.after._edge(right+1, 'right')
        return self.after.to_utf16(left), self.after.to_utf16(right), self.before.text[left:right-delta]

    def map_offset(self, offset, affinity='right'):
        _affinity(affinity)
        cp = self.before.to_codepoint(offset)
        a, b = sorted(map(self.before.to_codepoint, (self.start, self.end)))
        if self.kind == 'noop' or cp < a:
            return offset
        if cp > b:
            # 游標可能因組字移至後方，後文位移只看實際增刪的長度。
            mapped = cp + len(self.replacement) - (b-a)
        elif self.kind == 'layout':
            # 兩個舊換行之間的空段可能整段消失，依保留下來的正文定位。
            count = len(_body(self.before.text[a:cp]))
            i = 0
            while i < len(self.replacement):
                if not count and (affinity == 'left' or self.replacement[i] not in _BREAKS):
                    break
                count -= self.replacement[i] not in _BREAKS
                i += 1
            mapped = a+i
        else:
            mapped = a if affinity == 'left' else a+len(self.replacement)
        return self.after.to_utf16(self.after._edge(mapped, affinity))


def load_chapter(db_path, book_id, chapter):
    from reader_document_sqlite import read_snapshot
    return read_snapshot(db_path, book_id, chapter)
