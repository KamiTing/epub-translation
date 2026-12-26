"""Apply ordered UTF-16 patches to selected, source-anchored paragraph parts.

Only a transient projection lives here. A paragraph's original block and owner
never change. The LF between two blocks is a layout edge, distinct from text
inserted inside a block. Automatic line wrapping has no document coordinate.
"""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
import re
import unicodedata

import context_positions
import paragraph_joins
import segmentation
from desktop_contract import fields
from store import Conflict


BREAKS = '\n\u2028'
SEPARATORS = BREAKS + '\t'
MAX_EDITS = 1024
_BOUNDARY_ERROR = '跨段改寫無法逐段對回原文，請在各原段間加上換段，或縮小選取範圍'


def utf16(value):
    return len(value.encode('utf-16-le')) // 2


def _edge(text, cp):
    """LF, the soft break and Tab isolate graphemes as in the native editor."""
    if cp == 0 or cp == len(text) or text[cp] in SEPARATORS or text[cp-1] in SEPARATORS:
        return
    left = max(text.rfind(c, 0, cp) for c in SEPARATORS) + 1
    if cp-left not in context_positions.cluster_edges(text[left:cp+1]):
        raise ValueError('選取或輸入會切開組合字，請調整位置')


def _range(text, edit):
    start, end = sorted((edit['start'], edit['end']))
    raw = text.encode('utf-16-le')
    if not 0 <= start <= end <= len(raw)//2:
        raise ValueError('選取位置超出本章的 UTF-16 範圍')
    try:
        a = len(raw[:start*2].decode('utf-16-le'))
        old = raw[start*2:end*2].decode('utf-16-le')
    except UnicodeDecodeError:
        raise ValueError('選取位置切到不完整的字元') from None
    if old != edit['old']:
        raise Conflict('選取位置的文字已改變，請保留輸入並重新核對')
    b = a + len(old)
    _edge(text, a)
    _edge(text, b)
    return a, b


def check_edits(edits):
    if not isinstance(edits, list) or not 1 <= len(edits) <= MAX_EDITS:
        raise ValueError('一次可提交 1 至 1024 筆連續編輯')
    for e in edits:
        fields(e, ('start', 'end', 'old', 'replacement'))
        if (type(e['start']) is not int or type(e['end']) is not int
                or not isinstance(e['old'], str) or not isinstance(e['replacement'], str)):
            raise ValueError('請提供 UTF-16 起訖位置、原選文及替換文字')
        value = e['replacement']
        if (segmentation.MARKER.search(value) or
                any(c in '\ufffc\ufffe\uffff' or c not in '\t\n\r' and
                    unicodedata.category(c) in ('Cc','Cs','Zp') for c in value)):
            raise ValueError('輸入含有格式標記、保留物件、控制碼或不完整的字元')


@dataclass
class Paragraph:
    """wire excludes the one physical line ending owned by a TXT source line."""
    block: str
    part: dict
    item: dict
    before: int
    text: str
    wire: str | None
    tail: str
    guard: str
    cross: bool = False

    def marks(self):
        if self.guard:
            return [(0, len(self.text), self.guard, True)]
        if not self.part['mapping']:
            return []
        records, objects = context_positions.inline_layout(
            self.wire, self.part['mapping'], self.text, include_empty=True)
        names = {'a': '連結或註腳', 'ruby': '注音', 'img': '插圖', 'image': '插圖'}
        marks = [(a, b, names.get(r['kind'], '行內格式'), a == b)
                 for r in records for a, b in [r['cp']]]
        marks.extend((i, i, '行內物件', True) for i in objects)
        return marks

    def _raw_range(self, a, b):
        if not self.part['mapping']:
            return a, b
        text, offsets = context_positions.inline_text(self.wire, self.part['mapping'])
        if text != self.text:
            raise Conflict('正文與選稿的格式位置已變動')
        if a < b:
            lo, hi = offsets[a], offsets[b-1]+1
            if self.wire[lo:hi] != text[a:b]:
                raise Conflict('選取跨越了格式或注音標記，請縮小範圍')
            return lo, hi
        # Insert *outside* an adjacent protected element. An insertion point
        # between two opaque tags has no unique editable slot.
        marks = self.marks()
        if not a or not any(x < a <= y for x,y,_,_ in marks):
            pos = offsets[a-1]+1 if a else 0
        elif a == len(text) or not any(x <= a < y for x,y,_,_ in marks):
            pos = offsets[a] if a < len(text) else len(self.wire)
        else:
            raise Conflict('無法判斷兩個行內格式之間的插入位置')
        return pos, pos

    def splice(self, a, b, replacement):
        if self.text[a:b] == replacement:
            return
        if self.guard or self.wire is None:
            raise Conflict('這個段落受保護，未更動選稿')
        lo, hi = self._raw_range(a, b)
        self.wire = self.wire[:lo] + replacement + self.wire[hi:]
        self.text = self.text[:a] + replacement + self.text[b:]
        if (len(self.wire) > 200000 or segmentation.MARKER.findall(self.wire) !=
                segmentation.MARKER.findall(self.part['source_text'])):
            raise ValueError('譯文過長或會變更格式標記，未更動選稿')


def _partition(value, boundaries, *, keep=False):
    """Boundaries are ordered code point cuts. A single LF is a native seam."""
    start = 0
    chunks, breaks = [], []
    for cp in boundaries:
        chunks.append(value[start:cp])
        line = not keep and value[cp:cp+1] == '\n'
        breaks.append(int(line))
        start = cp + int(line)
    return chunks + [value[start:]], breaks


def _reflow(old, replacement):
    """Preserve all original non-break text owners even on a whole-chapter paste."""
    cuts = []
    cursor = 0
    for part in old[:-1]:
        for ch in part:
            if ch not in BREAKS:
                while replacement[cursor] in BREAKS:
                    cursor += 1
                cursor += 1
        cuts.append(cursor)
        if replacement[cursor:cursor+1] == '\n':
            cursor += 1
    return _partition(replacement, cuts)


def _distribute(rows, old, value, prefix, suffix):
    n = len(rows)
    if n == 1:
        return [value], []
    def body(s):
        return s.replace('\n','').replace('\u2028','')
    if body(''.join(old)) == body(value):
        return _reflow(old, value)
    # Explicit paragraph boundaries take priority. Never split a replacement
    # by relative length or move text outside the selected range.
    cuts = [m.start() for m in re.finditer(r'\n+', value)]
    if len(cuts) == n-1:
        return _partition(value, cuts)
    if not cuts:
        # Accept a unique set of complete sentence or clause boundaries.
        # Keep closing quotes and punctuation with their source sentence.
        # Match each run once. A trailing run can be many thousands of
        # characters, so testing for a following sentence inside a greedy
        # regular expression would repeatedly rescan that same punctuation.
        closers = '」』】）”’"'
        for marks in ('。！？!?', '。！？!?；;', '。！？!?；;，'):
            cuts = []
            for match in re.finditer(f'[{marks}]+[{closers}]*',value):
                pos = match.end()
                while pos < len(value) and value[pos].isspace():
                    pos += 1
                if pos < len(value) and value[pos] not in marks+closers:
                    cuts.append(match.end())
            if len(cuts) == n-1:
                return _partition(value, cuts, keep=True)
            if len(cuts) >= n:
                break
    # At a seam, the untouched outside text can itself still account for an
    # original paragraph. Only one wholly replaced owner may lack such text.
    first, last = int(bool(prefix.strip())), n-1-int(bool(suffix.strip()))
    if first <= last and last != first:
        raise Conflict(_BOUNDARY_ERROR)
    chunks = ['']*n
    chunks[min(first,last)] = value
    return chunks, [0]*(n-1)


class Chapter:
    def __init__(self, rows):
        self.rows = rows
        self._index()

    def _index(self):
        parts, starts, ends, protected = [], [], [], []
        pos = 0
        for i, row in enumerate(self.rows):
            if row.before:
                if not row.cross:
                    protected.append((pos, pos+row.before, '排版分隔', False))
                parts.append('\n'*row.before)
                pos += row.before
            starts.append(pos)
            protected.extend((pos+a, pos+b, kind, whole) for a,b,kind,whole in row.marks())
            parts.append(row.text)
            pos += len(row.text)
            ends.append(pos)
        self.text = ''.join(parts)
        self.starts, self.ends, self.protected = starts, ends, protected

    def surface(self):
        """Convert every outgoing position in one linear pass, including guards."""
        wide = [i for i,c in enumerate(self.text) if ord(c) > 0xffff]
        def offset(cp):
            return cp + bisect_left(wide, cp)
        guards = [dict(start=offset(a), end=offset(b), kind=kind, whole=whole)
                  for a,b,kind,whole in self.protected]
        spans = [dict(row.item, start=offset(a), end=offset(b))
                 for row,a,b in zip(self.rows, self.starts, self.ends, strict=True)]
        return dict(text=self.text, spans=spans, protections=guards)

    def patch(self, edit):
        a,b = _range(self.text, edit)
        value = edit['replacement'].replace('\r\n','\n').replace('\r','\n')
        if self.text[a:b] == value:
            return
        if not self.rows:
            raise Conflict('此章沒有可編輯的正文')
        left = bisect_left(self.ends, a)
        right = bisect_right(self.starts, b)-1
        if left > right or a < self.starts[left] or b > self.ends[right]:
            raise Conflict('請保留原稿的空白行與排版分隔')
        if left < right:
            if a < b:
                # A zero-width join belongs to neither visible part.
                if self.starts[left+1] == a:
                    left += 1
                if self.ends[right-1] == b:
                    right -= 1
            elif '\n' not in value:
                right = left
        if any(not r.cross for r in self.rows[left+1:right+1]):
            raise Conflict('選取跨過未選稿、插圖或排版分隔，請縮小範圍')
        split_only = a == b and left < right and value == '\n'
        for x,y,kind,whole in self.protected:
            if a < y and x < b or a == b and whole and x <= a <= y and not split_only:
                raise Conflict(f'選取碰到受保護的{kind}，請保留原文或縮小範圍')

        rows = self.rows[left:right+1]
        begin, end = a-self.starts[left], b-self.starts[right]
        local = [(begin if i == 0 else 0, end if i == len(rows)-1 else len(row.text))
                 for i,row in enumerate(rows)]
        old = [r.text[x:y] for r,(x,y) in zip(rows,local)]
        pieces, seams = _distribute(rows,old,value,rows[0].text[:begin],rows[-1].text[end:])
        expected = self.text[:a] + value + self.text[b:]
        for i,(row,(x,y),piece) in enumerate(zip(rows,local,pieces,strict=True)):
            if i:
                row.before = seams[i-1]
            row.splice(x,y,piece)
            if not row.text.strip():
                raise Conflict('不可清空整個原段，請保留正文或選取換段來合併')
        self._index()
        if self.text != expected:
            raise Conflict('修改後的段落順序無法核對，已保留原稿')
        for x,y,_,_ in self.protected:
            if x <= a+len(value) and a <= y:
                _edge(self.text, x)
                _edge(self.text, y)

    def changed_edges(self, current):
        added, removed = set(), set()
        count = 1
        for left,right in zip(self.rows, self.rows[1:]):
            edge = left.block,right.block
            if right.before:
                count = 1
                if edge in current and right.item['join_previous']:
                    removed.add(edge)
                continue
            count += 1
            if count > paragraph_joins.MAX_GROUP:
                raise Conflict('合併後的一組段落不可超過 40 個原段，請保留中間換段')
            if edge not in current:
                added.add(edge)
        return added, removed
