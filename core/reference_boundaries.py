"""Recover reference separators from the immutable source, before display cleanup.

Ordinal is a work-unit coordinate and multiple paragraphs can share it. Keep
the original positions and authority pins unchanged. Only selection uses this
additional per-section block order.
"""
from collections import Counter
import re

import epub
from context_boundaries import SCENE, SHIFT

_TIME = re.compile(r'^\s*(?:[一二三四五六七八九十百千兩两數数幾几\d]+(?:個|个)?(?:年|月|日|天|週|周|小時|小时|時間)(?:之後|之后|後|后)|翌日|隔天|同一時間|另一边|そのころ)')


def _transition(node):
    kind=epub.local(node)
    if not kind:
        return False
    signals=set(node.get('{http://www.idpf.org/2007/ops}type','').split())
    if 'transition' in signals or node.get('role')=='doc-transition':
        return True
    return kind=='hr' and 'pagebreak' not in signals and node.get('role') not in ('doc-pagebreak','presentation','none')


def annotate(blocks,rows,nodes):
    """Read only spacing / structural signals. Never expose excluded text."""
    visible={b.block:b for b in blocks}
    blank=0
    cursor=None
    hard=False
    spacings=[]
    for row in rows:
        if nodes is not None:
            # A horizontal rule need not have a text block of its own.
            if cursor is None:
                cursor=row['node']  # Earlier sections in the same document do not apply.
            while cursor<=row['node']:
                if _transition(nodes[cursor]):
                    hard=True
                cursor+=1
        if row['kind']=='blank':
            blank+=1
            continue
        block=visible.get(row['id'])
        if block is None:
            hard=True  # Do not bridge a hidden, omitted or missing paragraph.
            continue
        block.reference_index=len(spacings)
        block.gap_lines=blank
        block.gap=blank>0
        scene=row['kind'] in ('separator','scene') or bool(SCENE.fullmatch(block.text.strip()))
        block.hard_break=hard or scene
        spacings.append(blank)
        hard=scene
        blank=0
    # A single dialogue break cannot establish a document-wide layout habit.
    body=[b for b in blocks if b.kind!='heading']
    gaps=[b.gap_lines for b in body[1:]]
    regular=0
    if len(gaps)>=3:
        amount,n=Counter(gaps).most_common(1)[0]
        if n*3>=2*len(gaps):
            regular=amount
    for b in blocks:
        if b.gap_lines>regular and (SHIFT.match(b.text) or _TIME.match(b.text)):
            b.possible_shift=True


def index(block):
    return block.ordinal if block.reference_index is None else block.reference_index
