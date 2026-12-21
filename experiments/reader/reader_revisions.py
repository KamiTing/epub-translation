"""受保護文字的換段與明確修訂。僅由存檔交易及其歷史重播呼叫。"""
from dataclasses import replace

from reader_document import LINE, normalize

FINAL = frozenset(('定案稿', '待核對定案稿'))
SEAM = '定案接縫'


def _plain(text):
    return text.replace('\n', '').replace(LINE, '')


def _touch(mark, a, b):
    return (a < mark.end and mark.start < b or
            mark.whole and a == b and mark.start <= a <= mark.end)


def _layout_edge(after, a, b, old, new, cp, side):
    if cp < a:
        return cp
    if cp > b:
        return cp + len(new) - len(old)
    count = len(_plain(old[:cp-a]))
    i = 0
    while i < len(new):
        if not count and (side == 'left' or new[i] not in ('\n', LINE)):
            break
        count -= new[i] not in ('\n', LINE)
        i += 1
    pos = a + i
    if after._edge(pos, 'left') != pos:
        raise ValueError('不能把定案文字和相鄰字元組成同一個字素。')
    return pos


def edit_document(doc, item, operation, *, revision=False):
    """純換段重定位定案。改字只允許採用先前已存下的修訂提案。"""
    start, end = item['start'], item['end']
    a, b = sorted(map(doc.to_codepoint, (start, end)))
    old = doc.text[a:b]
    value = normalize(item['replacement'])
    if old != item['old']:
        raise ValueError('目前選取的內容已改變。')
    layout = _plain(old) == _plain(value)
    affected = [m for m in doc.protected if _touch(m, a, b)]
    finals = [m for m in affected if m.kind in FINAL]
    if revision and (not finals or layout):
        raise ValueError('請只對已定案且確實改字的範圍另存修訂。')
    if any(m.kind not in FINAL and m.kind != SEAM for m in affected):
        raise ValueError('選文含鎖定、草稿或受保護物件，已保留原稿。')
    if affected and not layout and not revision:
        raise ValueError('已定案文字須另存修訂草稿。')

    # 原有定案判定留在舊版。僅移除被明確採用的修訂所涉及的定案標記。
    # 改段時同步重建保護範圍，防止位置因換行而漂移。
    visible = (replace(doc, protected=tuple(m for m in doc.protected if m not in affected))
               if affected else doc)
    change = visible.replace(start, end, value, operation=operation)
    if not layout:
        # A workspace candidate often repeats the unchanged beginning and end.
        # Preserve those original fragments as well as the review evidence.
        from reader_impact import _trim
        trimmed = _trim(change)
        if trimmed != change:
            if revision:
                left, right = map(doc.to_codepoint, (trimmed.start, trimmed.end))
                touched = [m for m in affected if _touch(m, left, right)]
                if not any(m.kind in FINAL for m in touched):
                    raise ValueError('實際修改在定案範圍外，請縮小選取範圍。')
                visible = replace(doc, protected=tuple(m for m in doc.protected if m not in touched))
            change = visible.replace(trimmed.start, trimmed.end, trimmed.replacement, operation=operation)
        return replace(change, before=doc)
    after = change.after
    if affected:
        moved = []
        for m in affected:
            left = _layout_edge(after, a, b, old, value, m.start, 'right')
            right = _layout_edge(after, a, b, old, value, m.end, 'left')
            if left < right:
                moved.append(replace(m, start=left, end=right))
        after = replace(after, protected=tuple(sorted((*after.protected, *moved), key=lambda m: m.start)))
    return replace(change, before=doc, after=after)
