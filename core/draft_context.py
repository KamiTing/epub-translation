"""Restrict optional source-only context to the two neighbouring turns."""
import context_boundaries as boundaries
import context_positions as positions
from inline_groups import check_visible
from input_integrity import InputBlocked


def adjacent(store,unit):
    """Never skip over a protected row to find a less relevant neighbour."""
    result=[]
    for direction in (-1,1):
        op,order=('<','DESC') if direction==-1 else ('>','ASC')
        row=store.db.execute('SELECT id FROM units WHERE book=? AND chapter=? AND ordinal '+op+
                             '? AND id NOT IN (SELECT member FROM unit_groups) ORDER BY ordinal '+order+' LIMIT 1',
                             (unit['book'],unit['chapter'],unit['ordinal'])).fetchone()
        if not row:
            continue
        other=store.unit(row[0])
        if (other.get('locked') or other.get('protection') or other.get('resource')!=unit.get('resource')
                or store.db.execute('SELECT 1 FROM workspace_drafts WHERE unit=?',(row[0],)).fetchone()):
            continue
        # Only project the source. Drafts and review decisions are not evidence here.
        result.append(other)
    return result


def neighbours(unit,others,rules):
    """Use the same scene and disclosure fences as the window inspector.

    A whole adjacent paragraph is optional. It is omitted rather than clipped
    if it crosses a boundary or needs more than the context allowance.
    """
    units=sorted([*others,unit],key=lambda u:u['ordinal'])
    blocks=positions.project(units,unit['book'],str(unit['chapter']))
    edges=boundaries.rule_edges(blocks,rules,{u['id']:u for u in units})
    spans=boundaries.index(blocks,reveals=edges)
    by_block={}
    for span in spans:
        by_block.setdefault(span.block.block,[]).append(span)
    result={}
    for i,b in enumerate(blocks):
        if b.unit!=unit['id']:
            continue
        here=by_block.get(b.block,[])
        if not here:
            continue
        for key,j in (('before',i-1),('after',i+1)):
            if not 0<=j<len(blocks):
                continue
            other=blocks[j]
            link=blocks[max(i,j)]
            if (link.hard_break or link.gap or other.kind in ('heading','caption')
                    or len(other.text)>240 or not other.text.strip() or other.line_breaks):
                continue
            group=by_block.get(other.block,[])
            near=here[0] if j<i else here[-1]
            if (near.protect or not group or any(s.protect or s.scope!=near.scope for s in group)
                    or '獨立區塊' in near.flags):
                continue
            try:
                check_visible(other.text)
            except InputBlocked:
                continue
            result[b.block,key]=dict(text=other.text.strip(),block=other.block,unit=other.unit,
                                     start=len(b.text)-len(b.text.lstrip()),end=len(b.text.rstrip()))
    return result


def for_group(near,group):
    view={}
    for tag,line in (('before',group[0]),('after',group[-1])):
        turn=near.get((line.block,tag))
        if turn and (line.cp==turn['start'] if tag=='before' else line.cp+len(line.text)==turn['end']):
            view[tag]=turn
    return view
