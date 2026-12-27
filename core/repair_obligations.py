"""從受驗版本的回執建立可重播的逐項核對清單。"""
import re
from itertools import islice

import check_targets
import repair_scope
import understanding
from reuse_evidence import fingerprint


CONTRACT = """
另回傳 issue_verdicts 陣列，逐一核對 obligations，每個 issue_id 恰好一次。
{"issue_id":"照抄","verdict":"approved|rejected|uncertain","reason":"說明原文語意與譯文對應","source_quote":"逐字原文","translation_quote":"逐字受驗譯文"}
source_quote 須包含指定 quote，translation_quote 須引用同一段中確實表達該語意的文字。
若有跨段 evidence_quote，完整引句只供理解前後文。兩個引句均限指定 part 的 source 與 translation。
找不到對應時可填空譯文引句並退回。part 為 null 時請填 uncertain 並將兩個引句留空。
changed 只表示該段是否變更。
漏譯段落未改不可核准。每項及整稿均正確才可核准整稿。"""

_QUOTES = re.compile(r'「([^」\n]+)」|『([^』\n]+)』|“([^”\n]+)”|"([^"\n]+)"|‘([^’\n]+)’')
_MISSING = re.compile(r'漏譯|漏掉|漏了|遺漏|未譯|缺譯|漏句|省略|未翻譯|未體現|未呈現|未保留|缺少')
_VERDICTS = ('approved', 'rejected', 'uncertain')
_MAX_MATCHES = 6


def _anchors(vote, source, locate):
    """保留每個明列的缺句，合併理由與證據中指向同一處的引句。"""
    for n, gap in enumerate(vote.get('omissions', [])):
        yield f'omissions.{n}', gap.get('quote', ''), 'omission', locate(gap)
    evidence = vote.get('evidence') or {}
    if isinstance(evidence, str):
        evidence = {'quote': evidence}
    quote = evidence.get('quote', '')
    hits = locate(evidence)
    confined = bool(quote) and (not hits or any(part is None for part, _ in hits))
    reason = vote.get('reason', '')
    extra, included = {}, {}
    unanchored_missing = False
    for sentence in re.split(r'[。！？；\n]|[，,](?=另(?:將|把|外|有)|此外)', reason):
        omission = bool(_MISSING.search(sentence))
        anchored = False
        for match in _QUOTES.finditer(sentence):
            term = match[match.lastindex].strip()
            if not term or term not in source:
                continue
            anchored = True
            group = included if term in quote else extra
            if omission or term not in group:
                group[term] = 'omission' if omission else 'translation'
        unanchored_missing |= omission and not anchored
    if quote or not (extra or vote.get('omissions')):
        missing = 'omission' in included.values() or unanchored_missing
        yield 'evidence', quote, 'omission' if missing else 'translation', hits
    # 單段可分別核對明指的詞句。跨段或失配時，證據內的詞不得另行全域搜尋，
    # 證據外另提的疑點仍保留待確認。
    if not confined and len(included) > 1:
        extra.update((term, kind) for term, kind in included.items() if term != quote)
    for n, (term, kind) in enumerate(extra.items()):
        yield f'reason.{n}', term, kind, [] if confined else locate({'quote':term})


def _part(parts, start, end):
    for n, span in enumerate(parts, 1):
        left, right = span['source_cp']
        if left <= start < end <= right:
            return n


def cross_only(source, parts, quote):
    """失配或舊回執只能據此保留待確認，不能改用其他位置。"""
    return bool(quote and quote in source and
                all(source.find(quote, *p['source_cp']) < 0 for p in parts))


def _locations(uid, source, parts, hint, bounds):
    """先在本片內逐字定位整句，再區分單段與跨段。回傳的座標均相對整個區塊。"""
    quote = hint.get('quote', '')
    if (not quote.strip() or hint.get('unit_id', uid) != uid
            or any(type(hint[k]) is not int for k in ('start_cp', 'end_cp') if k in hint)):
        return
    left, right = bounds
    start = source.find(quote, left, right)
    while start >= 0:
        end = start + len(quote)
        if (hint.get('start_cp', start-left) == start-left
                and hint.get('end_cp', end-left) == end-left):
            yield _part(parts, start, end), [start, end]
        start = source.find(quote, start + 1, right)


def _focus_cp(evidence, left, term):
    offset = evidence.find(term)
    if offset >= 0 and offset == evidence.rfind(term) and any(c.isalnum() for c in term):
        start = left + offset
        return [start, start + len(term)]


def _focus(parts, reason, evidence, cp):
    """只用理由裡逐字引出的唯一詞句，且只在這次證據內找它。"""
    terms = {m[m.lastindex] for m in _QUOTES.finditer(reason) if m[m.lastindex] in evidence}
    if len(terms) != 1:
        return
    term, = terms
    position = _focus_cp(evidence, cp[0], term)
    if not position:
        return
    part = _part(parts, *position)
    if part is not None:
        return dict(part=part, quote=term, source_cp=position,
                    evidence_quote=evidence, evidence_cp=cp)


def _valid_range(cp, text):
    return (isinstance(cp, list) and len(cp) == 2 and all(type(n) is int for n in cp)
            and isinstance(text, str) and 0 <= cp[0] < cp[1] and cp[1] - cp[0] == len(text))


def _evidence_cp(item):
    if 'evidence_quote' not in item and 'evidence_cp' not in item:
        return
    cp, quote = item.get('evidence_cp'), item.get('evidence_quote')
    if (not _valid_range(cp, quote) or not _valid_range(item['source_cp'], item['quote'])
            or type(item['part']) is not int or item['part'] < 1
            or item['source_cp'] != _focus_cp(quote, cp[0], item['quote'])):
        raise ValueError('跨段證據與疑點範圍不符')
    return cp


def check_anchor(item, source, parts):
    """局修與逐項核對共用原始疑點，避免同詞在別段出現時改錯位置。"""
    if item.get('issue_id') != fingerprint({k:v for k,v in item.items() if k != 'issue_id'})[:24]:
        raise ValueError('疑點內容與編號不符')
    cp = _evidence_cp(item)
    if cp is None:
        return
    if (item.get('stale') or source[slice(*cp)] != item['evidence_quote']
            or _part(parts, *cp) is not None):
        raise ValueError('跨段證據與原文不符')
    focus = _focus(parts, item['reason'], item['evidence_quote'], cp)
    if not focus or any(item.get(k) != v for k,v in focus.items()):
        raise ValueError('跨段疑點無法對回指定原文')


def build(unit, context):
    uid = unit['id']
    source = understanding.plain(unit)
    base = context['current_translation']
    targets = {fingerprint(t): repair_scope._parts(unit, t, source)
               for t in (context.get('candidate'), base) if t is not None}
    current_parts = targets[fingerprint(base)]
    items = []

    def collect(stage, vote, path, stale=False, bounds=(0, len(source)), editable=(0, len(base))):
        if vote.get('verdict') == 'approved':
            return
        fragment = re.fullmatch(r'part:([^:]+):(\d+)-(\d+):(\d+)-(\d+)', vote.get('id',''))
        if fragment:
            outer = bounds
            bounds = int(fragment[2]), int(fragment[3])
            stale |= fragment[1] != uid or not outer[0] <= bounds[0] < bounds[1] <= outer[1]
            # part 的後一組座標屬於現稿，即使受驗稿是長度不同的候選亦同。
            a, b = int(fragment[4]), int(fragment[5])
            editable = (a, b) if editable and editable[0] <= a <= b <= editable[1] else None
        elif vote.get('id', key) != key:
            stale = True
        children = vote.get('fragment_decisions', [])
        for n, child in enumerate(children):
            collect(stage, child, f'{path}.fragment_decisions.{n}', stale, bounds, editable)
        # 分片合併回執會複製最嚴重的一筆，避免重複派送。
        if any(all(child.get(k) == vote.get(k) for k in ('evidence','reason','verdict','omissions'))
               for child in children):
            return

        def locate(hint):
            return list(islice(_locations(uid, source, parts, hint, bounds), _MAX_MATCHES+1))

        for field, quote, kind, hits in _anchors(vote, source[slice(*bounds)], locate):
            cross = (any(part is None for part, _ in hits)
                     or not hits and field == 'evidence' and cross_only(source, parts, quote))
            focus = None
            if field == 'evidence' and cross and len(hits) == 1 and not stale and editable:
                focus = _focus(parts, vote.get('reason',''), quote, hits[0][1])
                if focus:
                    a, b = repair_scope.editable_part(unit, base, current_parts, focus['part'])
                    if not editable[0] <= a <= b <= editable[1]:
                        focus = None
            if stale or not hits or cross or len(hits) > _MAX_MATCHES:
                hits = [(None, None)]
            for part, cp in hits:
                item = dict(unit_id=uid, stage=stage, path=f'{path}.{field}',
                            version=vote.get('target_version'), target_hash=digest,
                            receipt_hash=vote.get('target_hash'), stale=stale,
                            part=part, source_cp=cp, quote=quote,
                            kind=kind, reason=vote.get('reason',''))
                if focus:
                    item.update(focus)
                elif cross:
                    item['blocked_cross'] = True
                items.append(dict(item, issue_id=fingerprint(item)[:24]))

    for stage, votes in sorted(context.get('prior_checks', {}).items()):
        key = 'unit:'+uid
        versions = {fingerprint(t):check_targets.version(stage, key, t, unit.get('source_sha256'))
                    for t in (context.get('candidate'), base) if t is not None}
        for n, vote in enumerate(votes):
            # Only an exact versioned receipt may switch the reference to the draft.
            digest = next((h for h,v in versions.items() if vote.get('target_hash')==h
                           and vote.get('target_version')==v),next(iter(versions)))
            version, parts = versions[digest], targets[digest]
            stale = (vote.get('target_hash', digest) != digest or vote.get('id', key) != key
                     or vote.get('target_version', version) != version)
            collect(stage, vote, str(n), stale)
    return items


def project(unit, context, proposed):
    """核對者只看本次原文、譯文與核對位置。"""
    if not context.get('obligations'):
        return []
    source = understanding.plain(unit)
    previous = {fingerprint(t):(repair_scope._parts(unit,t,source),understanding.plain(dict(unit,source_text=t)))
                for t in (context.get('candidate'),context['current_translation']) if t is not None}
    after = repair_scope._parts(unit, proposed, source)
    plain = understanding.plain(dict(unit, source_text=proposed))
    result = []
    for item in context['obligations']:
        if item['target_hash'] not in previous or item['unit_id'] != unit['id']:
            raise ValueError('待核對疑點與受驗版本不符')
        before, old = previous[item['target_hash']]
        check_anchor(item, source, after)
        row = {k:item[k] for k in ('issue_id','unit_id','part','source_cp','quote','kind')}
        if 'evidence_quote' in item:
            row.update(evidence_quote=item['evidence_quote'], evidence_cp=list(item['evidence_cp']),
                       source_cp=list(item['source_cp']))
        row.update(source='', translation='', changed=None)
        if item['part'] is not None:
            i = item['part'] - 1
            left, right = after[i]['source_cp']
            a, b = item['source_cp']
            if not left <= a < b <= right or source[a:b] != item['quote']:
                raise ValueError('疑點位置與原文不符')
            text = plain[slice(*after[i].get('draft_cp', (0,len(plain))))].strip()
            prior = old[slice(*before[i].get('draft_cp', (0,len(old))))].strip()
            row.update(source=source[left:right].strip(), translation=text, changed=text != prior)
        result.append(row)
    return result


def validate(items, vote):
    rows = vote.get('issue_verdicts')
    expected = {item['issue_id']:item for item in items}
    if (not isinstance(rows, list) or len(rows) != len(items) or len(expected) != len(items)
            or vote.get('verdict') not in _VERDICTS):
        raise ValueError('既有疑點須逐項核對')
    for row in rows:
        if (not isinstance(row, dict)
                or set(row) != {'issue_id','verdict','reason','source_quote','translation_quote'}
                or not all(isinstance(v,str) for v in row.values())
                or row['issue_id'] not in expected or row['verdict'] not in _VERDICTS
                or not 0 < len(row['reason'].strip()) <= 1000):
            raise ValueError('疑點核對欄位不完整、重複或編號錯誤')
        item = expected.pop(row['issue_id'])
        _evidence_cp(item)
        ok = row['verdict'] == 'approved'
        if not ok and vote['verdict'] == 'approved':
            raise ValueError('尚有疑點未解，不可核准整稿')
        s, t = row['source_quote'], row['translation_quote']
        if item['part'] is None:
            if row['verdict'] != 'uncertain' or s or t:
                raise ValueError('未定位疑點須保留待確認，引句留空')
            continue
        if (not s.strip() or item['quote'] not in s or s not in item['source']
                or t not in item['translation'] or (ok and not any(c.isalnum() for c in t))):
            raise ValueError('核對引句須逐字對應指定原文及同段受驗譯文')
        if ok and item['kind'] == 'omission' and not item['changed']:
            raise ValueError('缺譯段落未修正，仍須保留疑點')


def remaining(items, checks, stages):
    if not stages:
        return list(items)
    pending = set()
    for stage in stages:
        vote = checks.get(stage)
        if not isinstance(vote, dict):
            return list(items)
        try:
            validate(items, vote)
        except ValueError:
            return list(items)
        pending.update(row['issue_id'] for row in vote['issue_verdicts'] if row['verdict'] != 'approved')
    return [item for item in items if item['issue_id'] in pending]
