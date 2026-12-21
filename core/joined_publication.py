"""Apply saved paragraph boundaries after layout and translation, by block identity."""
from collections import defaultdict
import re

from lxml import etree as ET

import epub
import paragraph_drafts
import paragraph_joins
import reader
import series_source
from store import Conflict


def grouped(rows, pairs):
    """Yield runs of (chapter, owner, block, value) in manuscript order.

    Both publication and frozen edition lookup must consume every edge exactly once.
    Database order of the edges need not match reading order.
    """
    pending = {tuple(edge) for edge in pairs}
    group = []
    for row in rows:
        if group:
            previous = group[-1]
            edge = (row[0], previous[2], row[2])
            if row[0] == previous[0] and edge in pending:
                pending.remove(edge)
            else:
                yield group
                group = []
        group.append(row)
    if pending:
        raise Conflict('合併段落的來源或順序已變更，無法核對相鄰段落')
    if group:
        yield group


def plan(units, pairs):
    """Resolve edges across unit boundaries without changing the source ledger."""
    documents = defaultdict(list)
    if pairs:
        rows = ((u['chapter'], u['id'], paragraph_drafts.block_id(p), p)
                for u in units for p in u.get('parts') or [u])
        for group in grouped(rows, pairs):
            if len(group) == 1:
                continue
            path = group[0][3]['resource']
            if any(p['resource'] != path or p.get('tag') != 'p' for _, _, _, p in group):
                raise epub.EpubError('合併段落必須是同一文件內的相鄰正文段落')
            documents[path].append([p['id'] for _, _, _, p in group])
    return documents


def _hide_ending(node, span):
    # TXT uses pre-wrap. Keep the physical line ending in the frozen text and
    # suppress only its visual break at the explicitly joined boundary.
    for value in reversed(node.xpath('.//text()')):
        owner = value.getparent()
        parent = owner.getparent() if value.is_tail else owner
        if any(epub.local(n) in series_source.SKIP_TEXT for n in (parent, *parent.iterancestors())):
            continue
        kept = value.rstrip('\r\n')
        if kept == value:
            break
        marker = ET.Element(span, {'class':'workshop-join-break', 'style':'display:none'})
        marker.text = value[len(kept):]
        if value.is_tail:
            owner.tail = kept
            owner.addnext(marker)
        else:
            owner.text = kept
            owner.insert(0, marker)
        if kept:
            break


def apply(root, runs, selected):
    """Move each whole selected paragraph into one p as an inline span.

    Reusing nodes preserves child markup, targets and legacy per-node verification.
    Never cross an illustration, spacer, container or non-layout tail.
    """
    for run in runs:
        nodes = [selected.get(key) for key in run]
        if any(node is None for node in nodes):
            raise epub.EpubError('合併段落缺少可核對的完整選稿，請檢查段落或取消合併')
        first = nodes[0]
        if (root not in first.iterancestors() or
                any(node.tag != first.tag or epub.local(node) != 'p'
                    or not paragraph_joins.prose(series_source.text(node))
                    or any(epub.local(c) in ('img','image','svg') for c in node.iterdescendants())
                    for node in nodes) or
                any(a.getnext() is not b or (a.tail or '').strip(' \t\r\n')
                    for a, b in zip(nodes, nodes[1:]))):
            raise epub.EpubError('合併段落含插圖、分隔或不相鄰的正文，請檢查排版或取消合併')
        expected = ''.join(''.join(n.itertext()) for n in nodes)
        paragraph = ET.Element(first.tag, attrib=first.attrib)
        first.addprevious(paragraph)
        first.attrib.clear()
        paragraph.tail = ''.join(n.tail or '' for n in nodes)
        span = first.tag[:-1] + 'span'
        for node in nodes:
            if node is not nodes[-1]:
                _hide_ending(node, span)
            node.tail = None
            node.tag = span
            paragraph.append(node)
        if ''.join(paragraph.itertext()) != expected:
            raise epub.EpubError('合併段落與原選稿內容不符，未建立成品')


def display(unit):
    """Make the inert reader projection hide the same line endings as EPUB CSS."""
    def visible(match):
        tag = unit['mapping'].get(match[1], '')
        return match[1] if 'class="workshop-join-break"' in tag and 'style="display:none"' in tag else match[0]
    value = re.sub(r'(\[\[[a-f0-9]{8}:\d+\]\])[\r\n]+', visible, unit['source_text'])
    if value != unit['source_text']:
        return reader.fragment(unit, value)
