"""R04 純函式。用隔離存檔內的請求快照核對回覆，不讀書庫、不派送、不寫稿。

對外一律採 UTF-16 左閉右開座標。核對與提交須在同一交易重新讀取權限、
人工範圍和暫存。回覆只提供替換文字，不能為自己指定來源、上下文或權限。
"""
from dataclasses import asdict
from hashlib import sha256
import json
import re

from context_boundaries import HONORIFIC
from reader_document import Anchor, LINE, OBJECT, normalize
from segmentation import MARKER
from term_forms import complete_name


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(',', ':'))


def _digest(value):
    return sha256(_json(value).encode()).hexdigest()


def _touches(a, b, left, right):
    # 刪字留下的人工位置也保護兩側接縫，否則可藉替換相鄰選文補回刪句。
    if left == right:
        return a <= left <= b
    return a < right and left < b


class _Scope:
    def __init__(self, doc, manual):
        self.doc = doc
        self.manual = [sorted(map(doc.to_codepoint, pair)) for pair in manual]
        self.originals = {o.source.block: o for o in doc.originals}
        self.versions = {}

    def guard(self, a, b):
        for mark in self.doc.protected:
            if _touches(a, b, mark.start, mark.end):
                return mark.kind
        if any(_touches(a, b, x, y) for x, y in self.manual):
            return '人工稿'
        return ''

    def capture(self, start, end):
        doc = self.doc
        a, b = sorted(map(doc.to_codepoint, (start, end)))
        if not doc.text[a:b].strip() or OBJECT in doc.text[a:b]:
            raise ValueError('請選取有來源的正文，避開佔位物件')
        # 錨點定位首尾，另核對中間的所有片段。不能因同字重打便沿用舊證據。
        pieces = []
        origins = {}
        for p in doc._slice(a, b):
            pieces.append(asdict(p))
            if p.kind == 'text' and not p.sources:
                raise ValueError('片段缺少原文依據')
            for s in p.sources:
                o = self.originals.get(s.block)
                if not o or o.source.version != s.version or not (
                        o.source.start <= s.start < s.end <= o.source.end):
                    raise ValueError('原文範圍或版本無法核對')
                if s.block not in self.versions:
                    self.versions[s.block] = _digest(asdict(o))
                origins[s.block] = self.versions[s.block]
        if not origins or not any(p['kind'] == 'text' for p in pieces):
            raise ValueError('缺少可核對的原文')
        start, end = doc.to_utf16(a), doc.to_utf16(b)
        return dict(start=start, end=end, old=doc.text[a:b],
                    left=asdict(doc.anchor(start)), right=asdict(doc.anchor(end, 'left')),
                    proof=_digest([pieces, origins]), guard=self.guard(a, b))

    def locate(self, item, label):
        start, end = (self.doc.locate(Anchor(**item[k])) for k in ('left', 'right'))
        if start is None or end is None or start >= end:
            raise ValueError(f'{label}的原片段已失效')
        current = self.capture(start, end)
        if any(current[k] != item[k] for k in ('old', 'left', 'right', 'proof', 'guard')):
            raise ValueError(f'{label}、來源或保護狀態已變更')
        return start, end


def _revision(doc, revision):
    rows = [r for r in doc.history if r.id == revision]
    if len(rows) != 1:
        raise ValueError('找不到唯一的工作區稿件')
    row = rows[0]
    originals = [o for o in doc.originals if o.unit == row.unit]
    if len(originals) != 1 or originals[0].status != 'selected':
        raise ValueError('限有選稿且只含一個原段的工作單元')
    o = originals[0]
    spans = doc.targets_for(o.source.block)
    if (len(spans) != 1 or doc.sources_for(*spans[0]) != (o.source,) or
            json.loads(o.mapping) or not row.text.strip() or MARKER.search(row.text) or
            any(c in row.text for c in ('\n', '\r', LINE))):
        raise ValueError('工作區稿件含格式、分段或無法精確對應現稿')
    start, end = spans[0]
    # 原段級來源會跟著切片保留。剩一截仍指向完整原段，須另核對匯入的整份選稿。
    target = normalize(o.raw_target) if o.raw_target is not None else None
    if target and o.text.endswith('\n'):
        target = target.removesuffix('\n')  # TXT 顯示層排除實體行尾
    if doc.text[doc.to_codepoint(start):doc.to_codepoint(end)] != target:
        raise ValueError('無法核對工作單元的完整選稿，請先比較現稿')
    return dict(start=start, end=end, replacement=normalize(row.text))


def workspace(doc, revision, *, manual=()):
    """只取已匯入的歷史稿，禁止由回覆另附一份同名內容。"""
    return make(doc, 'workspace', [_revision(doc, revision)], manual=manual, revision=revision)


def _form(doc, start, end, old):
    a, b = doc.to_codepoint(start), doc.to_codepoint(end)
    # 授權須逐處給定。字面檢查僅用於額外排除其他稱呼，不能推定身分。
    if (not complete_name(doc.text, old, a) or HONORIFIC.match(doc.text, b) or
            doc.text.startswith(('老師', '學長', '學姐', '同學', '太太', '姐姐', '哥哥'), b) or
            a and doc.text[a-1] in '小阿老' or old == '老人' and doc.text.startswith('家', b)):
        return '其他稱謂'
    return ''


def terms(doc, old, replacement, allowed, *, authority, manual=(), exceptions=()):
    """僅在預覽階段列出同字，allowed 是逐處核准的完整選文，不接受整段通配。"""
    old, replacement = normalize(old), normalize(replacement)
    if any(not s.strip() or '\n' in s or LINE in s or MARKER.search(s)
           for s in (old, replacement)) or old == replacement:
        raise ValueError('請指定要變更的完整稱呼及譯名')
    manual = tuple(manual)
    scope = _Scope(doc, manual)
    approved = {(doc.to_codepoint(x), doc.to_codepoint(y)) for x, y in allowed}
    excluded = [sorted(map(doc.to_codepoint, pair)) for pair in exceptions]
    targets, skipped = [], []
    for hit in re.finditer('(?=' + re.escape(old) + ')', doc.text):
        a, b = hit.start(), hit.start() + len(old)
        left, right = doc._edge(a, 'left'), doc._edge(b, 'right')
        start, end = doc.to_utf16(left), doc.to_utf16(right)
        reason = ('不完整字素' if (left, right) != (a, b) else
                  '人工例外' if any(_touches(a, b, x, y) for x, y in excluded) else
                  scope.guard(a, b) or _form(doc, start, end, old) or
                  ('未授權' if (a, b) not in approved else ''))
        if reason:
            skipped.append(dict(start=start, end=end, old=doc.text[left:right], reason=reason))
        else:
            targets.append(dict(start=start, end=end, old=old, replacement=replacement))
    return make(doc, 'terms', targets, authority=authority, manual=manual, exceptions=skipped)


_FIELDS = ('book', 'chapter', 'version', 'actor', 'targets', 'context', 'authority',
           'revision', 'exceptions')


def make(doc, actor, targets, *, context=(), authority=None, manual=(), revision=None,
         exceptions=()):
    """建立請求快照。context 為實際讀過的區間，authority 只含本次用到的詞條授權。"""
    if actor not in ('model', 'workspace', 'terms'):
        raise ValueError('未知的稿件來源')
    if actor == 'terms' and not authority:
        raise ValueError('批次稱呼缺少詞條授權')
    scope = _Scope(doc, manual)
    rows = []
    for t in targets:
        item = scope.capture(t['start'], t['end'])
        if t.get('old', item['old']) != item['old']:
            raise ValueError('選文與現稿不符')
        value = t.get('replacement')
        item['replacement'] = normalize(value) if value is not None else None
        rows.append(item)
    if not rows and actor != 'terms':
        raise ValueError('缺少要修改的選文')
    spans = sorted((r['start'], r['end']) for r in rows)
    if any(x[1] > y[0] for x, y in zip(spans, spans[1:])):
        raise ValueError('選文不可重疊')
    proposal = dict(book=doc.book, chapter=doc.chapter, version=doc.version, actor=actor,
                    targets=rows, context=[scope.capture(a, b) for a, b in context],
                    authority=authority, revision=revision, exceptions=list(exceptions))
    # 檢出快照在傳遞途中被意外改動。授權只來自存檔交易，不能靠此摘要授權。
    proposal['checksum'] = _digest(proposal)
    return json.loads(_json(proposal))


def _edits(proposal, scope, replacements):
    actor, rows, doc = proposal['actor'], proposal['targets'], scope.doc
    if not rows:
        raise ValueError('沒有可套用的位置')
    if replacements is not None and (actor != 'model' or
            not isinstance(replacements, (list, tuple)) or len(replacements) != len(rows)):
        raise ValueError('回覆與原請求的範圍不符')
    # 共用端點若分開，代表在兩段依賴的接縫另插了內容。只查各段內文會漏掉。
    seams = {}
    for item in proposal['context']:
        for old, now in zip((item['start'], item['end']), scope.locate(item, '上下文')):
            if seams.setdefault(old, now) != now:
                raise ValueError('上下文接縫已變更')
    result = []
    for index, item in enumerate(rows):
        start, end = scope.locate(item, '選文')
        if seams.get(item['start'], start) != start or seams.get(item['end'], end) != end:
            raise ValueError('選文與上下文的接縫已變更')
        if item['guard']:
            raise ValueError('選文受保護，保留' + item['guard'])
        value = item['replacement']
        if replacements is not None:
            if value is not None and replacements[index] != value:
                raise ValueError('候選內容與原紀錄不同')
            value = replacements[index]
        value = normalize(value)
        if not value.strip() or MARKER.search(value) or value == item['old']:
            raise ValueError('候選為空、含格式標記或與選文相同')
        if actor == 'terms' and _form(doc, start, end, item['old']):
            raise ValueError('稱謂已變更，請重新預覽')
        result.append(dict(start=start, end=end, old=item['old'], replacement=value))
    if actor == 'workspace':
        expected = _revision(doc, proposal['revision'])
        if len(result) != 1 or any(result[0][k] != v for k, v in expected.items()):
            raise ValueError('工作區稿件或對應範圍已變更')
    result.sort(key=lambda t: t['start'], reverse=True)
    # 整組先試套。連接符或組合記號不能把選文外的字帶進修改範圍。
    for edit in result:
        a = doc.to_codepoint(edit['start'])
        doc = doc.replace(edit['start'], edit['end'], edit['replacement']).after
        doc.to_utf16(a)
        doc.to_utf16(a + len(edit['replacement']))
    return result


def resolve(proposal, doc, *, manual=(), authority=None, confirmed=False, pending=False,
            replacements=None):
    """回傳同一筆 R03 操作的編輯清單。未確認、過期或任一處無法套用均不傳編輯。"""
    try:
        if (not isinstance(proposal, dict) or not all(k in proposal for k in _FIELDS)
                or proposal.get('checksum') != _digest({k: proposal[k] for k in _FIELDS})):
            raise ValueError('請求紀錄不完整')
        if (proposal['book'], proposal['chapter']) != (doc.book, doc.chapter) or (
                proposal['version'] > doc.version):
            raise ValueError('書籍、章節或版本不符')
        if pending:
            raise ValueError('有尚未提交的暫存')
        if _json(authority) != _json(proposal['authority']):
            raise ValueError('詞條授權已變更')
        edits = _edits(proposal, _Scope(doc, manual), replacements)
    except ValueError as error:
        return dict(status='candidate', version=doc.version, edits=[], blocked=[str(error)])
    if proposal['actor'] == 'terms' and confirmed is not True:
        return dict(status='confirm', version=doc.version, edits=[], blocked=['請確認批次修改'])
    return dict(status='ready', version=doc.version, edits=edits, blocked=[])
