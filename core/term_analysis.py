"""Bounded local candidate indexing. Counts are literal spans, not entity claims."""
import re
from review_context import digest

def candidates(snapshot,limit=30):
    names={};proposed=0
    for c in snapshot['draft_chapters']:
        for u in c['units']:
            for n in u.get('draft_signals',{}).get('names',[]):
                source=n['source'];proposed+=1
                if source not in names and len(names)>=500:continue
                item=names.setdefault(source,{'id':'tc_'+digest(source)[:20],'source':source,'proposed_translations':[],'origin':'draft_model'})
                observation={'target':n['target'],'unit_id':u['unit_id'],'revision_id':u['revision'],'status':'suggested_not_aligned'}
                if observation not in item['proposed_translations'] and len(item['proposed_translations'])<6:item['proposed_translations'].append(observation)
    result=[]
    for source,item in names.items():
        hits=[];count=0;chapters=set()
        for c in snapshot['draft_chapters']:
            for u in c['units']:
                raw=snapshot['_sources'][u['unit_id']]['text']
                for m in re.finditer(re.escape(source),raw):
                    # A short katakana/Latin name must not match a longer name.
                    if re.fullmatch(r'[ァ-ヿーA-Za-z0-9]+',source) and ((m.start()>0 and re.match(r'[ァ-ヿーA-Za-z0-9]',raw[m.start()-1])) or (m.end()<len(raw) and re.match(r'[ァ-ヿーA-Za-z0-9]',raw[m.end()]))):continue
                    count+=1;chapters.add(c['chapter'])
                    if len(hits)<2000:hits.append({'unit_id':u['unit_id'],'chapter':c['chapter'],'start_cp':m.start(),'end_cp':m.end()})
        if not count:continue
        item.update(occurrences=count,chapter_count=len(chapters),match_kind='literal_span_not_entity',possible_translation_variation=len({n['target'] for n in item['proposed_translations']})>1,version=1)
        result.append((item,hits))
    result.sort(key=lambda x:(not x[0]['possible_translation_variation'],-x[0]['chapter_count'],-x[0]['occurrences'],x[0]['source']))
    chosen=result[:limit]
    return {'mode':'basic','scope':'authorized_chapters','counting_note':'只統計選取章節的字面出現；暫定譯名不是正文對齊，也不代表實體已確認。未安裝斷詞器，未使用 C-value。','included':len(chosen),'omitted':len(result)-len(chosen),'input_signals':proposed,'candidate_limit':limit,'scan_truncated':len(names)>=500,'items':[item for item,hits in chosen]}, {item['id']:hits for item,hits in chosen}

def occurrences(snapshot,cid,offset=0,limit=10):
    if type(offset) is not int or offset<0:raise ValueError('用例位置無效')
    items={**snapshot.get('_source_name_occurrences',{}),**snapshot.get('_candidate_occurrences',{})}
    if cid not in items:raise ValueError('候選不屬於此次授權範圍')
    hits=items[cid]
    if offset>len(hits):raise ValueError('用例位置超過範圍')
    units={u['unit_id']:u for c in snapshot['draft_chapters'] for u in c['units']}
    rows=[]
    for hit in hits[offset:offset+limit]:
        raw=snapshot['_sources'][hit['unit_id']]['text'];start=max(0,hit['start_cp']-100);end=min(len(raw),hit['end_cp']+100)
        rows.append(dict(hit,offset=start,source_text=raw[start:end],revision_id=units[hit['unit_id']]['revision']))
    def build(selected):
        return {'candidate_id':cid,'occurrences':selected,'total_indexed':len(hits),'next_offset':offset+len(selected) if offset+len(selected)<len(hits) else None,'charged_chars':sum(len(r['source_text']) for r in selected)}
    bounds=snapshot.get('_transport_limits',{})
    if bounds.get('version')=='bounded_legacy.1':
        from evidence_paging import bounded_rows
        from review_render import lookup_wire_bytes
        return bounded_rows(rows,build,bounds['max_tool_result_bytes'],measure=lambda r:lookup_wire_bytes(snapshot,r))
    return build(rows)
