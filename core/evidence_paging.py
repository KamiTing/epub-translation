"""Bound review JSON pages by the complete legacy MCP envelope, not characters."""
from input_integrity import InputBlocked
import json

DEFAULT_LIMIT = 6144
INSTRUCTION = '依 offset 串接 json_text，即為完整核對資料；不可只讀第一頁。'


def bounded_prefix(text, build, limit=DEFAULT_LIMIT):
    """Fit a lossless prefix using the actual response shape supplied by caller."""
    if type(limit) is not int or not 1024 <= limit <= DEFAULT_LIMIT:
        raise ValueError('工具頁面預算必須介於 1024 與 6144 bytes')
    low, high, chosen = 0, len(text), -1
    while low <= high:
        size = (low + high) // 2
        if envelope_bytes(build(text[:size])) <= limit:
            chosen = size
            low = size + 1
        else:
            high = size - 1
    if chosen < 0 or (not chosen and text):
        raise InputBlocked('工具頁面標頭超過預算，未截斷資料')
    return text[:chosen]


def bounded_rows(rows, build, limit=DEFAULT_LIMIT, measure=None):
    if type(limit) is not int or not 1024 <= limit <= DEFAULT_LIMIT:
        raise ValueError('工具頁面預算必須介於 1024 與 6144 bytes')
    size=lambda value:max(envelope_bytes(value),measure(value) if measure else 0)
    chosen=[]
    if size(build(chosen))>limit:raise InputBlocked('工具頁面標頭超過預算')
    for row in rows:
        if size(build(chosen+[row]))>limit:break
        chosen.append(row)
    if rows and not chosen:raise InputBlocked('單筆回查資料超過工具預算；需要細分資料，未截斷內容')
    return build(chosen)


def source_page(unit_id, text, offset, limit=DEFAULT_LIMIT, measure=None):
    """Return a complete bounded source slice; the cursor is a codepoint offset."""
    if type(limit) is not int or not 1024 <= limit <= DEFAULT_LIMIT:
        raise ValueError('工具頁面預算必須介於 1024 與 6144 bytes')
    if type(offset) is not int or not 0 <= offset < max(1, len(text)):
        raise ValueError('原文回查位置無效')
    def result(size):
        end = offset + size
        return dict(unit_id=unit_id, offset=offset, source_text=text[offset:end],
                    next_offset=end if end < len(text) else None, charged_chars=size)
    low, high, chosen = 0, min(5000, len(text) - offset), -1
    while low <= high:
        size = (low + high) // 2
        if max(envelope_bytes(result(size)),measure(result(size)) if measure else 0) <= limit:
            chosen = size
            low = size + 1
        else:
            high = size - 1
    if chosen < 0 or (chosen == 0 and text):
        raise InputBlocked('原文頁面標頭超過預算，未截斷資料')
    return result(chosen)


def envelope_bytes(result):
    # Match the bridge's legacy tool representation, including both copies.
    tool = {
        'content': [{'type': 'text', 'text': json.dumps(result, ensure_ascii=False)}],
        'structuredContent': result, 'isError': False,
    }
    envelope = {'jsonrpc': '2.0', 'id': 'x' * 128, 'result': tool}
    return len(json.dumps(envelope, ensure_ascii=False).encode('utf8'))


def review_pages(body, limit=DEFAULT_LIMIT):
    if type(limit) is not int or not 1024 <= limit <= DEFAULT_LIMIT:
        raise ValueError('工具頁面預算必須介於 1024 與 6144 bytes')
    rows = []
    offset = 0
    # An upper bound on page count keeps final page-number metadata in budget.
    page_bound = max(1, len(body))
    while offset < len(body) or not rows:
        low, high, chosen = 0, len(body) - offset, -1
        while low <= high:
            size = (low + high) // 2
            result = dict(offset=offset, json_text=body[offset:offset + size],
                          page=page_bound, total_pages=page_bound,
                          instruction=INSTRUCTION)
            if envelope_bytes(result) <= limit:
                chosen = size
                low = size + 1
            else:
                high = size - 1
        if chosen < 0 or (chosen == 0 and offset < len(body)):
            raise InputBlocked('工具頁面標頭超過預算，未截斷資料')
        rows.append({'offset': offset, 'json_text': body[offset:offset + chosen]})
        offset += chosen
        if offset == len(body):
            break
    return rows
