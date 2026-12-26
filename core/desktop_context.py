"""Read only the sealed long-form packets, never a reconstruction from the edited book."""
import json

import reference_examples
import review_transport


def history(store, book, body):
    if not isinstance(body, dict) or set(body) - {'chapter', 'request', 'page', 'offset'}:
        raise ValueError('輸入紀錄查詢欄位無效')
    chapter, request = body.get('chapter'), body.get('request')
    page, offset = body.get('page', 0), body.get('offset', 0)
    if any(type(n) is not int or not 0 <= n < 2**31 for n in (chapter, page, offset)):
        raise ValueError('請指定書內章次和頁次')
    # The final merged review can refer to many windows. Its snapshot is not
    # necessarily the packet sent on that turn. Read the original request.
    query = """
        FROM jobs j JOIN requests r ON r.job=j.id
        WHERE j.book=? AND r.receipt IS NOT NULL
          AND json_extract(r.receipt,'$.review_id') IS NOT NULL
          AND json_extract(r.snapshot,'$.task')='review_chapters'
          AND EXISTS (SELECT 1 FROM json_each(r.snapshot,'$.draft_chapters') d
                      WHERE json_extract(d.value,'$.chapter')=?)"""
    with store.lock:
        if 'request' not in body:
            if 'page' in body:
                raise ValueError('請先選取紀錄')
            rows = store.rows("""SELECT r.id,j.created,
                json_extract(r.snapshot,'$._analysis_plan') IS NOT NULL AS synthesis,
                json_extract(r.snapshot,'$.analysis_window') IS NOT NULL AS windowed""" +
                query + " ORDER BY j.created DESC,r.rowid DESC LIMIT 21 OFFSET ?", (book, chapter, offset))
            return dict(items=rows[:20], next_offset=offset+20 if len(rows)>20 else None)
        if not isinstance(request, str) or not request or 'offset' in body:
            raise ValueError('請重新選取紀錄')
        row = store.db.execute("SELECT r.snapshot " + query + " AND r.id=?", (book,chapter,request)).fetchone()
        if not row:
            raise ValueError('找不到本書本章已保存回執的輸入紀錄')
        snapshot = json.loads(row[0])
        reference_examples.guard(store, book, snapshot)
        if not review_transport.enabled(snapshot):
            return dict(presentation='legacy', pages=0)
        render = snapshot['_render']
        pages = render['pages']
        if page >= len(pages):
            raise ValueError('輸入頁次超出範圍')
        return dict(presentation=render['presentation'], pages=len(pages), page=page, text=pages[page]['text'])

