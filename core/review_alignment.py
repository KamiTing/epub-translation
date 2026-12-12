"""Offsets in normalized source, normalized draft, and the editable EPUB draft."""
import json

import understanding
from review_context import digest
from segmentation import MARKER


def adapter_manifest(unit_id, source_chunks, target_chunks, fragments):
    """Record only cuts proven by the adapter's actual source and final target."""
    spans=[]
    source_pos=target_pos=0
    for i,(source,target) in enumerate(zip(source_chunks,target_chunks,strict=True)):
        pairs=fragments.get(i,[(source,target)])
        if ''.join(a for a,b in pairs)!=source or ''.join(b for a,b in pairs)!=target:
            pairs=[(source,target)]
        for a,b in pairs:
            source_pos+=len(a)
            target_pos+=len(b)
            if a or b:spans.append([source_pos,target_pos])
    return {'version':'adapter_alignment.v1','unit_id':unit_id,
            'source_hash':digest(''.join(source_chunks)),'draft_hash':digest(''.join(target_chunks)),
            'ends':spans}


def stored_alignment(store,unit,revision):
    if not revision['request'] or not store.db.execute("SELECT 1 FROM sqlite_master WHERE name='provider_artifacts'").fetchone():
        return None
    row=store.db.execute("SELECT data FROM provider_artifacts WHERE request=? AND kind='aligned_output' ORDER BY id DESC LIMIT 1",(revision['request'],)).fetchone()
    if not row:return None
    value=json.loads(row[0]);source=unit['source_text'];target=revision['text']
    if (value.get('version'),value.get('unit_id'),value.get('source_hash'),value.get('draft_hash'))!=('adapter_alignment.v1',unit['id'],digest(source),digest(target)):
        return None
    return value


def saved_manifest(store,unit,revision):
    value=stored_alignment(store,unit,revision)
    if not value:
        return None
    source=unit['source_text']
    target=revision['text']
    spans=[];a=b=x=y=0
    for end,stop in value['ends']:
        if not a<=end<=len(source) or not b<=stop<=len(target) or (a,b)==(end,stop):return None
        sx=x+len(understanding.plain(dict(unit,source_text=source[a:end])))
        ty=y+len(understanding.plain(dict(unit,source_text=target[b:stop])))
        spans.append({'source_cp':[x,sx],'draft_cp':[y,ty],'editable_cp':[b,stop]})
        a,b,x,y=end,stop,sx,ty
    if (a,b)!=(len(source),len(target)) or len(spans)<2:return None
    return {k:value[k] for k in ('version','unit_id','source_hash','draft_hash')}|{'spans':spans}


def ranges(unit, text, anchors):
    raw_start = plain_start = 0
    result = []
    for marker in MARKER.finditer(text):
        if marker.group() not in anchors:
            continue
        part = text[raw_start:marker.end()]
        plain_end = plain_start + len(understanding.plain(dict(unit, source_text=part)))
        result.append((raw_start, marker.end(), plain_start, plain_end))
        raw_start, plain_start = marker.end(), plain_end
    rest = understanding.plain(dict(unit, source_text=text[raw_start:]))
    result.append((raw_start, len(text), plain_start, plain_start + len(rest)))
    return result


def manifest(unit, selected_text):
    source = unit['source_text']
    anchors = set(unit.get('boundaries', []))
    if not anchors:
        return None
    order = lambda text: [m.group() for m in MARKER.finditer(text) if m.group() in anchors]
    if order(source) != unit['boundaries'] or order(selected_text) != unit['boundaries']:
        return None
    pairs = zip(ranges(unit, source, anchors), ranges(unit, selected_text, anchors), strict=True)
    return {'version':'epub_part_alignment.v1','unit_id':unit['id'],
            'source_hash':digest(source),'draft_hash':digest(selected_text),
            'spans':[{'source_cp':[s[2],s[3]],'draft_cp':[t[2],t[3]],
                      'editable_cp':[t[0],t[1]]} for s,t in pairs]}
