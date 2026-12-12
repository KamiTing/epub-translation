"""Compact paged library cards, without chapter or source-text payloads."""
import review_state

def page(store,tab='projects',query='',sort='recent',filter='all',offset=0,limit=24,standalone=False):
    if tab not in ('projects','editions') or sort not in ('recent','title') or filter not in ('all','unfinished','pending'):raise ValueError('書庫查詢無效')
    if offset<0 or not 1<=limit<=50 or len(query)>2000:raise ValueError('書庫分頁無效')
    with store.lock:
        fields='id,title,created,language' if tab=='projects' else 'id,title,created,state,error,project'
        table='books' if tab=='projects' else 'editions'
        clause = ' WHERE id NOT IN (SELECT book FROM series_books)' if tab=='projects' and standalone else ''
        rows=store.rows(f'SELECT {fields} FROM {table}'+clause)
        rows=[r for r in rows if query.casefold() in r['title'].casefold()]
        rows.sort(key=(lambda r:(r['title'].casefold(),r['id'])) if sort=='title' else (lambda r:(-r['created'],r['id'])))
        def progress(row):
            o=review_state.overview(store,row['id'])
            row['progress']={k:o[k] for k in ('pending','missing','complete_chapters')}
            row['progress']['unfinished']=sum(c['units']>0 and not c['workflow_complete'] for c in o['chapters'])
            row['total']=sum(c['units'] for c in o['chapters']);row['done']=sum(c['translated'] for c in o['chapters'])
        if tab=='projects' and filter!='all':
            for row in rows:progress(row)
            rows=[r for r in rows if r['progress'][filter]>0]
        total=len(rows);offset=min(offset,max(0,(total-1)//limit*limit));items=rows[offset:offset+limit]
        if tab=='projects' and filter=='all':
            for row in items:progress(row)
        return {'items':items,'total':total,'offset':offset,'limit':limit}
