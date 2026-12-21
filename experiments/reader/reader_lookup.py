"""R05　從指定版本的不可變章節查原文。選文用 UTF-16，原段內用碼點。"""


def lookup(doc, start, end, context=0):
    """只顯示有證據的句／段。展開時補上同段其餘文字及前後各一段。"""
    if type(context) is not int or context not in (0, 1):
        raise ValueError('請指定是否展開前後文。')
    a, b = sorted(map(doc.to_codepoint, (start, end)))
    if a == b:
        raise ValueError('請先選取譯文。')

    # 段界和軟換行上的來源只是插入提示。缺稿佔位有來源，可查原段。
    refs = {ref for p in doc._slice(a, b) if p.kind in ('text', 'object')
            for ref in p.sources}
    result = dict(chapter=doc.chapter, version=doc.version, start=min(start, end),
                  end=max(start, end), before='', text='', after='', more=False,
                  grouped=len(refs) > 1, missing=False)
    if not refs:
        return result
    order = {o.source.block: i for i, o in enumerate(doc.originals)}
    spans = []
    for ref in refs:
        index = order.get(ref.block)
        if index is None:
            raise ValueError('找不到對應的原段。')
        original = doc.originals[index]
        if original.source.version != ref.version or not 0 <= ref.start <= ref.end <= len(original.text):
            raise ValueError('原文版本或範圍不符，請重新讀取。')
        result['missing'] |= original.status == 'missing'
        spans.append((index, ref.start, ref.end))

    # 跨段重打後，幾個片段可能共用來源。依原書順序合併重疊與相連的範圍。
    merged = []
    for i, x, y in sorted(spans):
        if merged and merged[-1][0] == i and x <= merged[-1][2]:
            _, left, right = merged.pop()
            x, y = left, max(y, right)
        merged.append((i, x, y))
    rows = doc.originals
    result['text'] = '\n'.join(rows[i].text[x:y].removesuffix('\n') for i, x, y in merged)
    first, left, _ = merged[0]
    last, _, right = merged[-1]
    before = [rows[first-1].text.removesuffix('\n')] if first else []
    after = [rows[last+1].text.removesuffix('\n')] if last+1 < len(rows) else []
    if left:
        before.append(rows[first].text[:left])
    if suffix := rows[last].text[right:].removesuffix('\n'):
        after.insert(0, suffix)
    result['more'] = any(before + after)
    if context:
        result.update(before='\n'.join(before), after='\n'.join(after))
    return result
