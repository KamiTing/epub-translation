"""R04 單章工作稿的沿用判定。所有畫面座標為 UTF-16，原文座標為碼點。

seed 接受已驗證的固定回執，每筆必填 id、stage、start、end。dependencies
是本章另行讀過的譯文區間，externalUnits 是同書其他章的譯文依賴單元。
boundaries 是實際依賴的段界位置（可含預期無段界
的位置）。sourceOnly 僅供原文理解。這裡不簽發定案、不接收模型輸入。
每次 advance 產生獨立、可持久化的狀態，復原直接取回當時狀態。
"""
from collections import defaultdict
from contextlib import closing
from copy import deepcopy
from dataclasses import asdict, replace
from hashlib import sha256
from itertools import groupby
import json
from pathlib import Path
import re
import sqlite3

from reader_document import LINE, OBJECT

_STAGES = ('understanding', 'audit', 'recheck', 'machine', 'human')
_ACTORS = ('manual', 'workspace', 'model', 'terms', 'revision')
_BREAKS = '\n' + LINE


def _stamp(doc):
    # 同一內容可復原至另一版號，不能用版號當內容識別。
    return [doc.book, doc.chapter, sha256(doc.text.encode()).hexdigest()]


def _verify(doc, state):
    if state['basis'] != _stamp(doc):
        raise ValueError('沿用判定與現稿不符')


def _sources(refs):
    return [asdict(s) for s in refs]


def _range(doc, start, end):
    a, b = doc.to_codepoint(start), doc.to_codepoint(end)
    if a >= b or not doc.text[a:b].replace(OBJECT, '').strip():
        raise ValueError('範圍必須包含正文')
    return [start, end]


def seed(doc, evidence=None):
    checks, seen = [], set()
    units = {o.unit for o in doc.originals}
    for entry in evidence if evidence is not None else ():
        if not isinstance(entry, dict) or set(entry) - {
                'id', 'stage', 'start', 'end', 'precision', 'dependencies',
                'boundaries', 'receipt', 'sourceOnly', 'externalUnits'}:
            raise ValueError('沿用回執欄位無效')
        key, stage = entry.get('id'), entry.get('stage')
        receipt = entry.get('receipt', key)
        precision = entry.get('precision', 'exact')
        source_only = entry.get('sourceOnly', False)
        if (not isinstance(key, str) or not key.strip() or key in seen or stage not in _STAGES
                or precision not in ('block', 'exact', 'group')
                or not isinstance(receipt, str) or not receipt.strip()
                or type(source_only) is not bool or source_only and stage != 'understanding'):
            raise ValueError('沿用回執識別或範圍種類無效')
        seen.add(key)
        start, end = _range(doc, entry.get('start'), entry.get('end'))
        refs = doc.sources_for(start, end)
        if not refs:
            raise ValueError('無法核對回執來源')
        deps = [_range(doc, a, b) for a, b in entry.get('dependencies', ())]
        boundaries = list(entry.get('boundaries', ()))
        for point in boundaries:
            doc.to_codepoint(point)
        external = entry.get('externalUnits', [])
        if (not isinstance(external, list)
                or any(not isinstance(k, str) or not k.strip() or k in units for k in external)
                or len(set(external)) != len(external)):
            raise ValueError('跨章譯文依賴必須是其他章節的不重複單元識別')
        if source_only and (deps or boundaries or external):
            raise ValueError('純原文理解不可依賴譯文或譯文段界')
        checks.append(dict(id=key, stage=stage, start=start, end=end, receipt=receipt,
                           precision=precision, dependencies=deps, boundaries=boundaries,
                           sourceOnly=source_only, sources=_sources(refs), status='reuse', reason=''))
        if external:
            checks[-1]['externalUnits'] = external.copy()
    return dict(basis=_stamp(doc), checks=checks, protected=[], gaps=[], groups=[], layout=[])


def _consolidate(spans):
    """合併相鄰文字，另留刪除點，避免邊界插入繞過保護。"""
    merged, points = [], set()
    for start, end in sorted(spans):
        if start == end:
            points.add(start)
        elif merged and start <= merged[-1][1]:
            merged[-1][1] = max(end, merged[-1][1])
        else:
            merged.append([start, end])
    return sorted(merged + [[p, p] for p in points])


def _trim(change):
    """貼上或工作區選稿常帶回原樣的首尾。只認同位置相同的完整字素。"""
    if change.kind != 'text' or not change.replacement or change.start == change.end:
        return change
    before, after = change.before, change.after
    a, b = sorted(map(before.to_codepoint, (change.start, change.end)))
    old, new = before.text[a:b], change.replacement
    left, right = 0, 0
    limit = min(len(old), len(new))
    while left < limit and old[left] == new[left]:
        left += 1
    while left and (before._edge(a+left, 'left') != a+left or after._edge(a+left, 'left') != a+left):
        left -= 1
    while right < limit-left and old[-1-right] == new[-1-right]:
        right += 1
    while right and (before._edge(b-right, 'right') != b-right or
                     after._edge(a+len(new)-right, 'right') != a+len(new)-right):
        right -= 1
    if not (left or right):
        return change
    start, end = before.to_utf16(a+left), before.to_utf16(b-right)
    return replace(change, start=start, end=end, replacement=new[left:len(new)-right],
                   sources=before.sources_for(start, end) or change.sources)


def _deletion(change):
    """缺口是提示，不是自動對譯。局部刪字或僅刪標點只影響受驗範圍。"""
    doc = change.before
    a, b = sorted(map(doc.to_codepoint, (change.start, change.end)))
    if change.replacement.strip() or not doc.text[a:b].strip():
        return None
    # 有完整原段或可靠的句對被刪，即便原段已合併、沒有標點也能辨認。
    removed = set(change.sources)
    for left, right, piece in doc._spans():
        if piece.kind == 'text' and (left < a or right > b):
            removed.difference_update(piece.sources)
    if removed:
        return doc.text[a:b]
    # 沒有句對時，確認選文含完整句身。句末符號、引號可留在原位。
    for match in re.finditer(r'[^。！？!?\n\u2028]+', doc.text):
        if match.start() >= b:
            break
        if match.end() <= a:
            continue
        if (re.search(r'\w', match[0]) and not re.search(r'\w', doc.text[match.start():a])
                and not re.search(r'\w', doc.text[b:match.end()])):
            return doc.text[a:b]
    return None


class _Move:
    """同一筆變更中，區間端點須黏著原文字，接縫則向左定位。"""
    def __init__(self, change):
        self.c = change
        self.a, self.b = sorted((change.start, change.end))
        self.left, self.right, old = change.inverse_range()
        # 組字可能跨過原插入點，變成同一字素的鄰字也在受影響範圍。
        self.lo = self.left
        self.hi = self.left + len(old.encode('utf-16-le')) // 2
        self.text = change.kind == 'text'

    def span(self, start, end):
        if start == end:
            return [self.c.map_offset(start, 'left')] * 2
        x = self.c.map_offset(start, 'right' if start >= self.b or not self.text else 'left')
        y = self.c.map_offset(end, 'left' if end <= self.a or not self.text else 'right')
        return [min(x, y), max(x, y)]

    def touched(self, start, end):
        return self.text and start < self.hi and self.lo < end

    @staticmethod
    def _breaks(doc, at):
        i = j = doc.to_codepoint(at)
        while i > 0 and doc.text[i-1] in _BREAKS:
            i -= 1
        while j < len(doc.text) and doc.text[j] in _BREAKS:
            j += 1
        return doc.text[i:j]

    def check(self, item):
        start, end = item['start'], item['end']
        reason = ''
        if self.touched(start, end):
            reason = '受驗文字已變更'
        elif (self.text and self.a == self.b and self.a in (start, end)
              and item['precision'] != 'exact'
              and {s.block for s in self.c.sources} & {s['block'] for s in item['sources']}):
            reason = '受驗區塊首尾增字'
        elif any(self.touched(*dep) for dep in item['dependencies']):
            reason = '依賴的譯文已變更'
        points = []
        for at in item['boundaries']:
            new = self.c.map_offset(at, 'right' if self.text and at == self.b else 'left')
            points.append(new)
            if not reason and self._breaks(self.c.before, at) != self._breaks(self.c.after, new):
                reason = '依賴的段界已變更'
        if reason and not item['sourceOnly'] and item['status'] == 'reuse':
            item.update(status='pending', reason=reason)
        item['start'], item['end'] = self.span(start, end)
        item['dependencies'] = [self.span(*dep) for dep in item['dependencies']]
        item['boundaries'] = points


def advance(state, change, *, actor='manual'):
    _verify(change.before, state)
    if actor not in _ACTORS:
        raise ValueError('不支援此修改來源')
    out = deepcopy(state)
    if change.kind == 'noop':
        return out
    if actor == 'revision':
        # 採用修訂解除整段定案時，段內未改的文字也不能交給背景作業覆寫。
        start, end = sorted((change.start, change.end))
        doc = change.before
        for mark in doc.protected:
            if mark.whole and mark.kind in ('定案稿', '待核對定案稿'):
                a, b = doc.to_utf16(mark.start), doc.to_utf16(mark.end)
                if start < b and a < end or start == end and a <= start <= b:
                    out['protected'].append([a, b])
    change = _trim(change)
    move = _Move(change)
    out['basis'] = _stamp(change.after)
    for item in out['checks']:
        move.check(item)
    for group in out['groups']:
        group['start'], group['end'] = move.span(group['start'], group['end'])
    for gap in out['gaps']:
        gap['start'], gap['end'] = move.span(gap['start'], gap['end'])
        if gap['status'] == 'merged':
            if move.touched(*gap['coverage']):
                gap.update(status='missing', reason='合譯文字已變更，請重新核對', coverage=None)
            else:
                gap['coverage'] = move.span(*gap['coverage'])
    protected = [move.span(*p) for p in out['protected']]
    layout = [move.span(*p) for p in out['layout']]
    if change.before.layout_version != change.after.layout_version:
        layout.append([move.left, move.right])
    if move.text:
        if actor != 'model':
            protected.append([move.left, move.right])
        deleted = _deletion(change)
        if deleted:
            # 沒有句界證據時只標示可能缺譯，不能假造逐句原文範圍。
            at = change.map_offset(move.a, 'left')
            protected.append([at, at])
            out['gaps'].append(dict(id=f"gap-{len(out['gaps'])+1}", start=at, end=at,
                                    deleted=deleted, actor=actor,
                                    sources=_sources(change.sources), status='missing',
                                    reason='正文已刪除，可能缺譯', coverage=None))
        elif len(change.sources) > 1 and change.replacement.strip():
            out['groups'].append(dict(start=move.left, end=move.right, actor=actor,
                                      sources=_sources(change.sources), status='pending',
                                      precision='group', reason='須按整組原文核對完整性'))
    out.update(protected=_consolidate(protected), layout=_consolidate(layout))
    return out


def resolve_gap(doc, state, gap_id, status, *, reason, start=None, end=None):
    """由版本核對入口保存明確的人工解釋，不將說明轉為審核通過。"""
    _verify(doc, state)
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError('請填寫核對依據')
    out = deepcopy(state)
    gap = next((g for g in out['gaps'] if g['id'] == gap_id), None)
    if gap is None:
        raise ValueError('找不到指定的來源缺口')
    if status == 'merged':
        coverage = _range(doc, start, end)
        if not doc.sources_for(start, end):
            raise ValueError('無法核對合譯正文')
        out['protected'] = _consolidate(out['protected'] + [coverage])
    elif status in ('omitted', 'missing') and start is None and end is None:
        coverage = None
    else:
        raise ValueError('缺口處理方式與核對範圍不符')
    gap.update(status=status, coverage=coverage, reason=reason.strip())
    return out


def protected_ranges(doc, state):
    _verify(doc, state)
    return [tuple(p) for p in state['protected']]


def plan(doc, state):
    """僅列出具備證據的判定。缺少回執的階段不可解讀為已完成。"""
    _verify(doc, state)
    statuses = defaultdict(set)
    for gap in state['gaps']:
        for ref in gap['sources']:
            statuses[ref['block']].add(gap['status'])
    for group in state['groups']:
        for ref in group['sources']:
            statuses[ref['block']].add('pending')
    initial = []
    for original in doc.originals:
        block = original.source.block
        flags = statuses[block]
        if original.status == 'missing':
            flags.add('missing')
        elif original.status != 'selected':
            flags.add('pending')
        status = next((k for k in ('missing', 'pending', 'merged', 'omitted') if k in flags), 'retain')
        initial.append(dict(block=block, unit=original.unit, status=status))
    return dict(version=doc.version, initial=initial, dispatches=0,
                **{k: deepcopy(state[k]) for k in ('checks', 'protected', 'layout', 'gaps', 'groups')})


def _unit_content(doc):
    owners = {o.source.block: o.unit for o in doc.originals}
    content = defaultdict(list)
    for original in doc.originals:
        content[original.unit].append(original.source)
    # 先忽略換行再串回相同來源的連續文字，避免片段分割誤報。跨單元的
    # 成組翻譯保留整組來源，不能因字面相同就當成分別對譯。
    prose = (p for p in doc.pieces if p.kind == 'text')
    for refs, pieces in groupby(prose, key=lambda p: p.sources):
        item = (refs, ''.join(p.text for p in pieces))
        for key in {owners[ref.block] for ref in refs}:
            content[key].append(item)
    return content


def changed_units(base_doc, current_doc) -> set[str]:
    """比對同章兩版的正文與原文對照，與修改次數、片段名稱、畫面分段無關。"""
    if (base_doc.book, base_doc.chapter) != (current_doc.book, current_doc.chapter):
        raise ValueError('跨章依賴必須比對同書同章的版本')
    before, after = _unit_content(base_doc), _unit_content(current_doc)
    return {key for key in before.keys() | after.keys() if before.get(key) != after.get(key)}


def _unit_spans(doc):
    """同一翻譯區塊跨多個原段時，只能形成一筆區塊證據。"""
    owners = {o.source.block: o.unit for o in doc.originals}
    spans = {}
    for a, b, piece in doc._spans():
        if piece.kind == 'text':
            for source in piece.sources:
                key = owners[source.block]
                spans.setdefault(key, [doc.to_utf16(doc._edge(a, 'left')), None])[1] = (
                    doc.to_utf16(doc._edge(b, 'right')))
    return spans


def _run_checks(store, doc, run, spans):
    """按照舊核心對回執的定義反查譯文依賴。純原文查閱不等於讀過鄰段譯文。"""
    import chapter_review
    import receipt_scope
    row = store.db.execute("""SELECT p.audit,p.recheck,p.result,r.snapshot
        FROM pipeline_chapters p JOIN book_pipelines b ON b.id=p.run
        LEFT JOIN chapter_reviews r ON r.id=p.review AND r.book=b.book
        WHERE p.run=? AND p.chapter=? AND b.book=?""", (run, doc.chapter, doc.book)).fetchone()
    votes, deps, external = {}, defaultdict(list), defaultdict(list)
    if row and row['snapshot']:
        snap = json.loads(row['snapshot'])
        receipt = json.loads(row['result'] or '{}').get('obligations', {}).get('dependencies', {})
        targets = set(chapter_review.units(snap))
        reads = targets | {u['unit_id'] for c in snap.get('readonly_context', ()) for u in c['units']}
        for group in receipt.get('groups', ()):
            reads.update(group.get('draft_context', ()))
        remote = {r[0] for r in store.db.execute("""SELECT id FROM units
            WHERE book=? AND chapter<>? AND id IN (SELECT value FROM json_each(?))""",
            (doc.book, doc.chapter, json.dumps(sorted(reads - spans.keys()))))}
        for key in sorted((reads & spans.keys()) | remote):
            for other in receipt_scope.affected(snap, receipt, set(), drafts={key}) - {key}:
                if key in remote:
                    external[other].append(key)
                else:
                    deps[other].append(spans[key])
        for stage in ('audit', 'recheck'):
            for vote in json.loads(row[stage] or '{}').get('decisions', ()):
                if vote['id'].startswith('unit:'):
                    votes[stage, vote['id'][5:]] = vote
    return votes, deps, external


def read_evidence(path, doc):
    """從已關閉的隔離副本取得可沿用的區塊回執。禁止遷移、寫回和派送。

    採舊核心的雙重核對要求，不採用待選候選、抽查豁免、警告或尚待確認的
    判定。人工定案、機器裁決和每一階段的實際受驗稿分開查核。
    """
    import check_targets
    from planning_inputs import BookInputs
    from reader_document_sqlite import _Snapshot, _closed, read_snapshot
    import review_reuse
    from store import Store

    class ReadOnly(_Snapshot):
        unit = Store.unit
        units = Store.units
        books = Store.books
        revisions = Store.revisions
        visible_unit_id = Store.visible_unit_id

    path = Path(path).resolve(strict=True)
    if path.is_dir():
        path = (path / 'library.sqlite').resolve(strict=True)
    if read_snapshot(path, doc.book, doc.chapter) != doc:
        raise ValueError('回執與匯入原稿不符')
    _closed(path)
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA query_only=ON')
        store = ReadOnly(db, path.parent)
        inputs = BookInputs(store, doc.book).chapter(doc.chapter)
        request = dict(id='', book=doc.book, config='{"translation":{"draft_policy":"reuse"}}')
        reused = review_reuse.prepare(store, request, doc.chapter, inputs=inputs)
        spans, cache, evidence = _unit_spans(doc), {}, []
        for key, entry in reused.items():
            if (key not in spans or entry.get('warning') or entry.get('pending_candidate')
                    or entry.get('waiver') or entry.get('personal_required')
                    or inputs.status(key)['state'] in ('reopened', 'stale')):
                continue
            start, end = spans[key]
            item = dict(start=start, end=end, precision='block')
            if entry['completion_basis'] == 'human_verified':
                for decision in entry['decision_ids']:
                    evidence.append(dict(item, stage='human', receipt=decision, id='human:'+decision))
                continue
            run = entry.get('from_run')
            if not run or entry['completion_basis'] != 'machine_verified':
                continue
            if run not in cache:
                cache[run] = _run_checks(store, doc, run, spans)
            votes, deps, external = cache[run]
            item.update(dependencies=deps[key])
            if external[key]:
                item.update(externalUnits=external[key])
            if entry.get('machine_evidence'):
                decision = entry['machine_evidence']
                evidence.append(dict(item, stage='machine', receipt=decision, id='machine:'+decision))
            for stage in ('audit', 'recheck'):
                vote = votes.get((stage, key), {})
                if vote.get('verdict') == 'approved' and check_targets.matches(
                        vote, stage, 'unit:'+key, inputs.texts[key], inputs.units[key]['source_sha256']):
                    evidence.append(dict(item, stage=stage, receipt=run, id=f'{stage}:{run}:{key}'))
        _closed(path)
        return evidence
