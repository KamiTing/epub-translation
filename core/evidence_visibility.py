"""Exact source-coordinate coverage; equal quotes at different offsets differ."""
import json
import review_transport

def spans(store,request,snapshot,reports=()):
    sources=snapshot['_sources'];ranges={}
    def add(key,start,end,text):
        source=sources.get(key,{}).get('text')
        if not isinstance(source,str) or type(start) is not int or type(end) is not int:return
        if not 0<=start<end<=len(source) or source[start:end]!=text:return
        ranges.setdefault(key,[]).append((start,end))
    rendered=review_transport.enabled(snapshot)
    if rendered:
        for row in store.rows('SELECT data FROM review_deliveries WHERE request=? AND render_hash=?',(request,snapshot['_render']['render_hash'])):
            for span in json.loads(row['data']):
                if span.get('source_sha256')!=sources.get(span['unit_id'],{}).get('source_sha256'):continue
                add(span['unit_id'],span['start_cp'],span['end_cp'],span.get('text'))
    else:
        for chapter in snapshot.get('draft_chapters',[]):
            for unit in chapter['units']:
                if 'source_text' in unit:add(unit['unit_id'],0,len(unit['source_text']),unit['source_text'])
        for row in store.rows("SELECT kind,data FROM review_access WHERE request=? AND kind IN ('source','search')",(request,)):
            data=json.loads(row['data'])
            for part in data['hits'] if row['kind']=='search' else [data]:
                text=part['source_text'];start=part.get('offset')
                # Legacy receipts without coordinates cannot authorize every
                # duplicate occurrence. A unique exact match is recoverable.
                if start is None:
                    source=sources.get(part['unit_id'],{}).get('text','')
                    if text and source.find(text)>=0 and source.find(text)==source.rfind(text):start=source.index(text)
                if type(start) is int:add(part['unit_id'],start,start+len(text),text)
    if not rendered or review_transport.complete(store,request,snapshot):
        for chapter in snapshot.get('readonly_context',[]):
            for unit in chapter['units']:
                if 'source_text' in unit:add(unit['unit_id'],0,len(unit['source_text']),unit['source_text'])
        for report in reports:
            for evidence in report['evidence']:
                add(evidence['unit_id'],evidence['start_cp'],evidence['end_cp'],evidence['quote'])
    merged={}
    for key,parts in ranges.items():
        output=[]
        for start,end in sorted(parts):
            if output and start<=output[-1][1]:output[-1][1]=max(output[-1][1],end)
            else:output.append([start,end])
        merged[key]=output
    return merged

def covers(snapshot,visible,evidence):
    source=snapshot['_sources'].get(evidence.get('unit_id'),{}).get('text')
    start,end=evidence.get('start_cp'),evidence.get('end_cp')
    return (isinstance(source,str) and type(start) is int and type(end) is int and
            0<=start<end<=len(source) and source[start:end]==evidence.get('quote') and
            any(a<=start and end<=b for a,b in visible.get(evidence['unit_id'],[])))
