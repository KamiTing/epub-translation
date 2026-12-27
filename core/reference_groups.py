"""Fold evidence in the inbox only. Neither spelling nor frequency establishes identity."""
import json

from store import Conflict


def key(row):
    item=row['item']
    if row['state']=='inactive' or row['issue'] or item.get('kind') not in ('name','address','term'):
        return ('single',row['id'])
    # Separate provisional evidence, confirmed people and their exact forms.
    # Do not normalize names, strip suffixes, or combine speakers.
    return ('form',row['state'],row['entity'],row['direction'],*(item[k] for k in
            ('kind','form','surface','original','reading','speaker','listener')))


def fold(store,series,rows,selected=None):
    if selected is not None:
        target=next((r for r in rows if r['id']==selected.get('id') and r['revision']==selected.get('revision')),None)
        if not target or key(target)[0]!='form':
            raise Conflict('這組表記已變更，請重新查詢。')
        name=key(target)
        return [r for r in rows if key(r)==name]
    stacks={}
    for row in rows:
        stacks.setdefault(key(row),[]).append(row)
    duplicates={(r['id'],r['revision']):[] for group in stacks.values() if len(group)>1 for r in group}
    if duplicates:
        # Read the physical location, not any quote text. A bilingual witness
        # counts only once if both appearances coincide in both editions.
        for line in store.db.execute("""SELECT claim,revision,side,source,block,offsets FROM series_mentions
                                      WHERE series=? ORDER BY claim,revision,side""",(series,)):
            item=duplicates.get((line[0],line[1]))
            if item is not None:
                item.append((line[2],json.dumps(json.loads(line[3]),sort_keys=True),line[4],line[5]))
    result=[]
    for group in stacks.values():
        head=group[0]
        if len(group)>1:
            points=set()
            for row in group:
                witness=duplicates[row['id'],row['revision']]
                points.add(tuple(witness) if witness else ('missing',row['id']))
            head=dict(head,appearances=len(points),entries=len(group),repeated=len(group)-len(points))
        result.append(head)
    return result
