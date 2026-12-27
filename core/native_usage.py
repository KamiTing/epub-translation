"""Read-only lineage of one series claim, including superseded revisions."""
from collections import Counter
import json

import finalization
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
        ), hits AS (
            SELECT l.request,l.book,l.stage,coalesce(l.unit,json_extract(p.value,'$.unit')) AS unit,
                   json_extract(p.value,'$.remote') AS remote,
                   CASE WHEN a.value IS NULL THEN c.revision ELSE json_extract(a.value,'$.revision') END AS revision,
                   a.value IS NOT NULL AS indirect
              FROM links l JOIN json_each(l.pins) p
              JOIN series_claims c ON c.series=? AND c.series=json_extract(p.value,'$.series')
                 AND c.id=json_extract(p.value,'$.claim') AND c.revision=json_extract(p.value,'$.knowledge')
              LEFT JOIN json_each(c.context,'$._identity_pins') a ON json_extract(a.value,'$.id')=?
             WHERE c.id=? OR a.value IS NOT NULL
        )
        SELECT l.request,l.book,b.title,l.stage,l.remote,l.revision,l.indirect,u.chapter,r.receipt IS NOT NULL,
               EXISTS(SELECT 1 FROM request_dispatches d WHERE d.request=l.request),
               l.unit,json_extract(r.snapshot,'$._paragraph_scope.blocks'),
               coalesce(json_extract(r.snapshot,'$._paragraph_scope.source'),
                        json_extract(r.snapshot,'$._sources."' || l.unit || '".source_sha256'),
                        json_extract(r.snapshot,'$.source_sha256')),
               json_extract(u.data,'$.source_sha256')
          FROM hits l JOIN requests r ON r.id=l.request JOIN books b ON b.id=l.book
          LEFT JOIN units u ON u.id=COALESCE(l.unit,r.unit) AND u.book=l.book
         ORDER BY l.indirect,l.unit IS NULL,l.request,l.unit""",
         (series, series, series, claim['id'], claim['id']))
    seen, counts, locations, protected = set(), Counter(), {}, {}
    for request, book, title, stage, remote, revision, indirect, chapter, saved, dispatched, unit, parts, old, current in rows:
        if request in seen:
            continue
        seen.add(request)
        status = '已存回執' if saved else ('有派送紀錄，結果未確認' if dispatched else '已備妥，未確認派送')
        label = '遠端' if remote else '本機'
        if indirect:
            label += ' · 經關係引用'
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
            if unit not in protected:
                protected[unit] = finalization.status(store,store.unit(unit))['state']
            if protected[unit] in ('finalized','stale'):
                status += ' · 保留人工定案'
        counts[book, title, chapter, positions, stage, f"第 {revision} 版 · {label} · {status}"] += 1
    items = [dict(book=b, title=t, chapter=c, paragraphs=pos, stage=s, status=status, count=count)
             for (b,t,c,pos,s,status),count in counts.items()]
    return dict(items=items, total=len(seen),
                note='按請求計次，含舊版。回執表示工作已回傳，實際用字與是否採用請對照工作稿。撤回僅影響後續引用。')
