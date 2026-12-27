"""Bind the editor and both independent checks to the same EPUB ranges."""
import local_repair
import review_alignment
import understanding
from reuse_evidence import fingerprint
from store import Conflict


class CrossEvidenceConflict(Conflict):
    """跨段證據無法對回唯一可修位置，保留疑點。"""


def _parts(unit, base, source):
    if not unit.get('boundaries'):
        if len(unit.get('parts', [])) > 1:
            raise Conflict('缺少局修段落邊界')
        return [dict(source_cp=[0, len(source)], editable_cp=[0, len(base)])]
    manifest = review_alignment.manifest(unit, base)
    if not manifest:
        raise Conflict('局修段落無法對回現稿')
    return manifest['spans']


def editable_part(unit, base, parts, part):
    """EPUB 段末的邊界標記與段間換行不屬於可改的正文。"""
    if type(part) is not int or not 1 <= part <= len(parts):
        raise Conflict('局修段號無效')
    a, b = parts[part-1]['editable_cp']
    if part < len(parts):
        marker = unit['boundaries'][part-1]
        if not base.endswith(marker, a, b):
            raise Conflict('局修段落邊界與現稿不符')
        b -= len(marker)
    while a < b and base[a] in '\r\n':
        a += 1
    while a < b and base[b-1] in '\r\n':
        b -= 1
    return a, b


def _evidence(uid, source, left, right, hint):
    quote = hint.get('quote')
    if hint.get('unit_id') != uid or not isinstance(quote, str) or not quote.strip():
        raise Conflict('局修缺少本區塊原文依據')
    start = hint.get('start_cp', source.find(quote, left, right))
    if (type(start) is not int or not left <= start < start + len(quote) <= right
            or not source.startswith(quote, start)
            or 'start_cp' not in hint and start != source.rfind(quote, left, right)
            or hint.get('end_cp', start + len(quote)) != start + len(quote)):
        raise Conflict('局修引句未能唯一對回指定原文段落')
    return dict(unit_id=uid, quote=quote, start_cp=start, end_cp=start + len(quote))


def cross_anchors(context, source, parts):
    """Validate the original receipt references before judging or authorizing edits."""
    from repair_obligations import check_anchor, cross_only

    items = context.get('obligations', ())
    if any(i.get('blocked_cross') or i['part'] is None and cross_only(source, parts, i['quote'])
           for i in items):
        raise CrossEvidenceConflict('跨段引句尚未定位，請逐處核對')
    anchors = [i for i in items if 'evidence_quote' in i or 'evidence_cp' in i]
    if anchors:
        targets = {fingerprint(t) for t in (context['current_translation'], context.get('candidate'))
                   if t is not None}
        for item in items:
            try:
                check_anchor(item, source, parts)
                if item['unit_id'] != context['unit_id'] or item['target_hash'] not in targets:
                    raise ValueError
            except (ValueError, KeyError, TypeError, IndexError):
                raise CrossEvidenceConflict('跨段疑點與原文或受驗版本不符') from None
    return anchors


def _cross_focus(context, anchors, source, part, left, right, hint):
    """只允許把原證縮限到已定位的詞句。群組引句不能擴張到背景或別處同詞。"""
    exact = [i for i in anchors if i['evidence_quote'] == hint.get('quote')]
    uid = context['unit_id']
    try:
        if exact:
            # 回執可能用明確起點消歧。判定提供的座標也必須與該處完全一致。
            starts = {i['evidence_cp'][0] for i in exact}
            if 'start_cp' not in hint:
                if len(starts) > 1:
                    raise Conflict('跨段原證有多個位置，無法確認局修範圍')
                hint = dict(hint, start_cp=starts.pop())
            evidence = _evidence(uid, source, 0, len(source), hint)
            cp = [evidence['start_cp'], evidence['end_cp']]
            matches = [i for i in exact if i['evidence_cp'] == cp]
        else:
            evidence = _evidence(uid, source, left, right, hint)
            a, b = evidence['start_cp'], evidence['end_cp']
            covered = [i for i in context['obligations'] if i['part'] == part
                       and i['unit_id'] == uid and not i['stale']
                       and a <= i['source_cp'][0] < i['source_cp'][1] <= b]
            matches = [i for i in covered if 'evidence_quote' in i]
            if not matches and covered:  # 另有獨立的段內疑點與本處引句相符。
                return
    except Conflict as exc:
        raise CrossEvidenceConflict(str(exc)) from exc
    if (len({(tuple(i['source_cp']), tuple(i['evidence_cp'])) for i in matches}) != 1
            or matches[0]['part'] != part):
        raise CrossEvidenceConflict('跨段證據無法唯一對回指定的局修段落')
    return matches[0]


def _trace(item):
    return dict(issue_id=item['issue_id'], evidence_quote=item['evidence_quote'],
                evidence_cp=list(item['evidence_cp']))


def _saved_spans(context):
    return [e['span'] for e in (context.get('merge_plan') or {}).get('edits', ())]


def _project_trace(context, source, span, evidence):
    """核對者可追溯原證，原證本身不擴大段內的引用範圍。"""
    anchors = [i for i in context.get('obligations', ()) if 'evidence_quote' in i]
    if not {'issue_id', 'evidence_quote', 'evidence_cp'}.intersection(span):
        if not anchors or span in _saved_spans(context):
            return {}
        if _cross_focus(context, anchors, source, span['part'], *span['source_cp'], evidence) is None:
            return {}
        raise CrossEvidenceConflict('局修核對缺少跨段原證')
    item = next((i for i in anchors if i['issue_id'] == span.get('issue_id')), None)
    if item:
        trace = _trace(item)
        start, end = trace['evidence_cp']
        if (item['unit_id'] == context['unit_id'] and item['part'] == span['part']
                and all(span.get(k) == v for k, v in trace.items())
                and 0 <= start < end <= len(source) and source[start:end] == trace['evidence_quote']
                and evidence['quote'] == item['quote']
                and [evidence['start_cp'], evidence['end_cp']] == item['source_cp']):
            return trace
    raise CrossEvidenceConflict('跨段局修的原證或指定位置已變更')


def authorize(unit, context, judged, spans):
    """Retain the actual instruction. Never attribute a group objection to each edit."""
    uid, base = context['unit_id'], context['current_translation']
    if unit['id'] != uid or local_repair.bind(base, spans) != spans:
        raise Conflict('局修位置與現稿版本不符')
    source = understanding.plain(unit)
    parts = _parts(unit, base, source)
    editable = [editable_part(unit, base, parts, n) for n in range(1, len(parts)+1)]
    # 合併時原樣重驗已封存的候選補正。其逐處證據與核准回執由 repair_merge 核對。
    archived = not judged and spans == _saved_spans(context)
    anchors = [] if archived else cross_anchors(context, source, parts)
    result = []
    for span in spans:
        a, b = span['start_cp'], span['end_cp']
        matches = [n for n, (x, y) in enumerate(editable, 1) if x <= a <= b <= y]
        if len(matches) != 1:
            if anchors:
                raise CrossEvidenceConflict('跨段疑點的修正位置超出正文')
            raise Conflict('局修未能對回單一段落')
        part, = matches
        left, right = parts[part-1]['source_cp']
        while left < right and source[left].isspace():
            left += 1
        while left < right and source[right-1].isspace():
            right -= 1
        kind = 'term' if judged.get('route') == 'term' else (
            'wording' if judged.get('route') == 'span' else 'translation')
        hint = span.get('evidence')
        if 'insertion' in span:
            kind = 'omission'
            hint = dict(unit_id=uid, quote=span['insertion']['quote'])
        trace = {}
        if anchors:
            if hint is None:
                hint = judged.get('evidence')
            focus = _cross_focus(context, anchors, source, part, left, right, hint or {})
            if focus:
                x, y = editable[part-1]
                before = span['before']
                if before and base.find(before, x, y) != base.rfind(before, x, y):
                    raise CrossEvidenceConflict('跨段疑點在同段現稿有多個相同片段，請縮小疑點並補足引句')
                start, end = focus['source_cp']
                hint = dict(unit_id=uid, quote=focus['quote'], start_cp=start, end_cp=end)
                trace = _trace(focus)
        if hint is None and (len(spans) == 1 or judged.get('route') == 'term'):
            hint = judged.get('evidence')
            # A repeated group citation is not a per-occurrence anchor.
            # The uniquely bound edit can still be checked against its whole
            # paragraph. Never weaken an explicit per-span citation.
            if (hint and hint.get('unit_id')==uid and hint.get('quote')
                    and source[left:right].count(hint['quote'])>1):
                hint=None
        alignment = 'epub_part' if len(parts) > 1 else 'unit'
        if hint is None:
            # A group-level quote cannot establish word alignment. Supply the
            # actual source paragraph and explicitly label that granularity.
            hint = dict(unit_id=uid, quote=source[left:right], start_cp=left)
        else:
            alignment += '_quote'
        evidence = _evidence(uid, source, left, right, hint)
        result.append(dict(span, part=part, kind=span.get('kind', kind), evidence=evidence,
                           source_cp=[left, right], alignment=alignment, **trace))
    return result


def project(context, source_text):
    """Check the immutable edit set, including all untouched gaps and the suffix."""
    spans, edits = context['authorized_spans'], context.get('verified_edits')
    base, proposed = context['current_translation'], context['proposed_translation']
    if (not spans or not edits or len(spans) != len(edits)
            or local_repair.bind(base, spans) != spans):
        raise Conflict('局修核對缺少指定位置或現稿版本不符')
    result = {}
    cursor = target = 0
    for span, edit in zip(sorted(spans, key=lambda s: (s['start_cp'], s['end_cp'])), edits):
        a, b, after = edit
        if (type(a) is not int or type(b) is not int or (a, b) != (span['start_cp'], span['end_cp'])
                or span['span_id'] in result or not isinstance(after, str) or not after.strip()):
            raise Conflict('局修變動與指定範圍不符')
        start = target + a - cursor
        end = start + len(after)
        if base[cursor:a] != proposed[target:start] or proposed[start:end] != after:
            raise Conflict('局修稿與指定替換不符')
        left, right = span['source_cp']
        if not 0 <= left < right <= len(source_text):
            raise Conflict('局修原文位置無效')
        evidence = _evidence(context['unit_id'], source_text, left, right, span['evidence'])
        item = {k: span[k] for k in ('span_id', 'instruction', 'kind', 'part', 'source_cp', 'alignment', 'before')}
        item.update(_project_trace(context, source_text, span, evidence))
        result[span['span_id']] = dict(item, evidence=evidence, current_cp=[a, b],
                                       target_cp=[start, end], after=after)
        cursor, target = b, end
    if base[cursor:] != proposed[target:]:
        raise Conflict('局修改動了指定範圍外的文字')
    return [result[s['span_id']] for s in spans]
