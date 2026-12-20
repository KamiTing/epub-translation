"""Read-only lineage of one series claim, including superseded revisions."""
from collections import Counter
import json

import hierarchy
import series_memory
from source_visibility import read_scope


@read_scope
def history(store, series, body):
    claim = series_memory.get(store, series, body)
    # One request may carry both a spelling and its example, or several
    # matching spans. Count each request once. Do not expose source text.
    rows = store.db.execute("""
        WITH links AS (
            SELECT request,book,unit,'translate' stage,pins
              FROM reference_receipts WHERE series=?
            UNION ALL
            SELECT e.request,e.book,NULL,e.stage,e.pins
              FROM reference_uses e JOIN series_books s ON s.book=e.book AND s.series=?
        )
        SELECT l.request,l.book,b.title,l.stage,l.pins,u.chapter,r.receipt IS NOT NULL,
               EXISTS(SELECT 1 FROM request_dispatches d WHERE d.request=l.request),
               l.unit,json_extract(r.snapshot,'$._paragraph_scope.blocks'),
               coalesce(json_extract(r.snapshot,'$._paragraph_scope.source'),json_extract(r.snapshot,'$.source_sha256')),
               json_extract(u.data,'$.source_sha256')
          FROM links l JOIN requests r ON r.id=l.request JOIN books b ON b.id=l.book
          LEFT JOIN units u ON u.id=COALESCE(l.unit,r.unit) AND u.book=l.book
         WHERE EXISTS (SELECT 1 FROM json_each(l.pins) p
                         WHERE json_extract(p.value,'$.claim')=?
                           AND json_extract(p.value,'$.series')=?)
         ORDER BY l.unit IS NULL,l.request""", (series, series, claim['id'], series))
    seen, counts, locations = set(), Counter(), {}
    for request, book, title, stage, raw, chapter, saved, dispatched, unit, parts, old, current in rows:
        if request in seen:
            continue
        pin = next(p for p in json.loads(raw) if p.get('series') == series and p.get('claim') == claim['id'])
        seen.add(request)
        status = '已存回執' if saved else ('有派送紀錄，結果未確認' if dispatched else '已備妥，未確認派送')
        label = '遠端' if pin['remote'] else '本機'
        positions = ()
        if unit and chapter is not None and old and old == current:
            if (book,chapter) not in locations:
                blocks = hierarchy.blocks(store, book, chapter)[2]
                locations[book,chapter] = [(b.unit,b.block) for _,b in blocks if b.text.strip()]
            selected = set(json.loads(parts)) if parts else None
            pos = [i for i,(key,block) in enumerate(locations[book,chapter],1)
                   if key == unit and (selected is None or block in selected)]
            if not selected or len(pos) == len(selected):
                positions = tuple(pos)
        counts[book, title, chapter, positions, stage, f"第 {pin['knowledge']} 版 · {label} · {status}"] += 1
    items = [dict(book=b, title=t, chapter=c, paragraphs=pos, stage=s, status=status, count=count)
             for (b,t,c,pos,s,status),count in counts.items()]
    return dict(items=items, total=len(seen),
                note='按請求計次，含舊版。回執表示工作已回傳，實際用字與是否採用請對照工作稿。撤回僅影響後續引用。')
