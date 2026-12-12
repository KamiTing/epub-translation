"""Describe decisions using the exact submitted check snapshot, never today's draft."""
import json,re
import chapter_review,stage_windows

def visible(text):
    return re.sub(r'\[\[[a-f0-9]{8}:\d+\]\]','',text)

def enrich(store,detail):
    for stage in ('audit','recheck'):
        if not detail.get(stage):continue
        rows=store.rows('SELECT c.data,r.snapshot FROM pipeline_checks c JOIN requests r ON r.id=c.request WHERE c.run=? AND c.chapter=? AND c.stage=? ORDER BY c.created DESC',(detail['run'],detail['chapter'],stage))
        row=next((r for r in rows if json.loads(r['data'])==detail[stage]),None)
        snap=json.loads(row['snapshot']) if row else stage_windows.completed_input(store,detail['run'],detail['chapter'],stage,detail[stage])
        archived={}
        if not snap:
            for saved in rows:
                for entry in json.loads(saved['data'])['decisions']:
                    archived.setdefault(entry['id'],[]).append((entry,saved['snapshot']))
        for decision in detail[stage]['decisions']:
            evidence=snap
            if not evidence:
                matched=next((raw for entry,raw in archived.get(decision['id'],[]) if entry==decision),None)
                if matched:evidence=json.loads(matched)
            units=chapter_review.units(evidence) if evidence else {}
            items={i['id']:i for i in evidence.get('check_items',[])} if evidence else {}
            item=items.get(decision['id'])
            comparison={'available':False}
            if item and item['kind']=='unit' and item['unit_id'] in units:
                u=units[item['unit_id']];before=u.get('editable_translation');after=u.get('proposed_translation')
                if isinstance(before,str) and isinstance(after,str):
                    comparison={'available':True,'kind':'unit','title':'區塊 '+str(list(units).index(item['unit_id'])+1),'before':visible(before),'after':visible(after),'changed':before!=after,'source':visible(u.get('source_text',''))}
            elif item:
                comparison={'available':True,'kind':item['kind'],'value':item.get('value',{})}
            decision['comparison']=comparison
    return detail
