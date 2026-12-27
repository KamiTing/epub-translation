"""Read-only WPF work search and live series citation inspection."""
from collections import Counter
import json

import chapter_routes
import context_positions
import desktop_contract
import finalization
import hierarchy
import language_signals
import paragraph_drafts
import reference_delivery as delivery
import reference_examples
import series_memory
import source_catalog
import source_visibility
import volume_plan
from store import Conflict


PAGE = 40


def _search_rows(store, bid, chapters, numbers, query):
    # Scan only the visible, current revision. Resolve physical source positions
    # separately for the chosen hit, before opening any reference.
    for number in numbers:
        chapter = chapters[number]
        section = volume_plan.anchor(chapter)
        order = 0
        for row in store.db.execute("""SELECT u.id,u.data,u.selected,u.version,r.text AS selected_text
            FROM units u LEFT JOIN revisions r ON r.id=u.selected AND r.unit=u.id
            WHERE u.book=? AND u.chapter=? AND NOT EXISTS
            (SELECT 1 FROM unit_groups g WHERE g.member=u.id) ORDER BY u.ordinal""", (bid, number)):
            unit = json.loads(row['data'])
            unit.update(dict(row))
            partial = paragraph_drafts.current(store, unit)
            for part, draft in zip(unit.get('parts') or [unit], context_positions.selected_parts(unit), strict=True):
                block = paragraph_drafts.block_id(part)
                source = context_positions.inline_text(part['source_text'], part['mapping'])[0]
                if not source.strip():
                    continue
                order += 1
                raw = partial[block][0] if block in partial else draft[1] if draft else ''
                target = context_positions.inline_text(raw, part['mapping'])[0]
                side = '原文' if query in source else '現稿' if query in target else None
                if not side:
                    continue
                text = source if side == '原文' else target
                start = max(0, text.index(query) - 24)
                snippet = ('…' if start else '') + text[start:start + 110]
                yield dict(chapter=number, title=chapter['title'], order=order, unit=unit['id'],
                           paragraph=hierarchy.paragraph_id(bid, section, block), side=side, snippet=snippet)


def _search(store, bid, body):
    desktop_contract.fields(body, (), ('action', 'query', 'volume', 'offset', 'chapter', 'paragraph'))
    query, offset = body.get('query', ''), body.get('offset', 0)
    chapter, anchor = body.get('chapter'), body.get('paragraph')
    if not isinstance(query, str) or len(query) > 256 or type(offset) is not int or offset < 0:
        raise ValueError('請確認關鍵字和頁次')
    if ((chapter is not None and type(chapter) is not int) or
            (anchor is not None and (not isinstance(anchor, str) or chapter is None))):
        raise ValueError('請確認章節與段落')
    row = store.db.execute('SELECT chapters FROM books WHERE id=?', (bid,)).fetchone()
    if not row:
        raise ValueError('找不到作品')
    chapters = json.loads(row[0])
    volumes = volume_plan.view(store, bid, chapters=chapters, include_signals=False)
    chosen = next((v for v in volumes if (not body.get('volume') or body['volume'] == v['id'])
                   and (chapter is None or chapter in v['chapters'])), None)
    if not chosen:
        raise Conflict('分卷已變更，請重新選卷')
    items, focus, total = [], None, 0
    # Keep one page, including when the caller wants to centre on an editor anchor.
    for index, item in enumerate(_search_rows(store, bid, chapters, chosen['chapters'], query.strip())):
        total += 1
        if chapter is not None and focus is None and index % PAGE == 0:
            offset, items = index, []
        if (focus is None and chapter == item['chapter'] and
                (not anchor or anchor in (item['paragraph'], item['unit']))):
            focus, offset = item['paragraph'], index // PAGE * PAGE
        if offset <= index < offset + PAGE:
            items.append(item)
    if anchor and not focus:
        raise Conflict('原段落已變更，請重新搜尋')
    return dict(volumes=[dict(id=v['id'], title=v['title']) for v in volumes], volume=chosen['id'],
                items=items, total=total, offset=offset, focus=focus, page_size=PAGE)


def _language(store, bid, chapter, text):
    number = str(chapter)
    saved = chapter_routes._saved(store, bid)
    if saved.get(number) in chapter_routes.LANGUAGES:
        return saved[number], '已確認的章節設定'
    verdict = language_signals.scan([text])
    if verdict['confidence'] == 'high':
        return verdict['detected'], '段落文字'
    info = chapter_routes._index(store, bid)[chapter]
    if info['confidence'] == 'high':
        return info['detected'], '章節文字'
    if info['declared'] in chapter_routes.LANGUAGES:
        return info['declared'], '來源標記，正式工作仍須確認'
    return None, '來源未明，請先確認章節語言'


def _exceptions(store, series, unit, language, remote, at, text, included):
    """Explain exclusions without turning the inspection into a second grant.

    Return counts only. Never expose a spelling from revoked or hidden proof.
    """
    reasons = Counter()
    rows = delivery._bindings(store, unit['book'])
    manual = delivery._bindings(store, unit['book'], lookup=True)
    inactive = store.db.execute('SELECT count(*) FROM current_series_bindings WHERE book=?',
                                (unit['book'],)).fetchone()[0] - len(rows) - len(manual)
    if inactive:
        reasons['引用已撤回、已改版或核准已失效'] = inactive
    if not rows and not inactive and not manual:
        reasons['此工作尚未指定系列引用位置'] = 1
    excluded = sum((r['claim'], r['claim_revision']) not in included for r in manual)
    if excluded:
        reasons['前卷中文僅供本機查閱，須另行指定本段譯法'] = excluded
    if reference_examples.mode(store, unit['book'])['mode'] == 'off':
        return {'本書已停用系列引用': 1}
    cache = {}
    for row in rows:
        if (row['claim'], row['claim_revision']) in included:
            continue
        item = json.loads(row['item'])
        if item['kind'] not in ('name', 'address', 'term'):
            continue
        try:
            rule = json.loads(row['data'])
            check = dict(id=row['rule'], revision=row['rule_revision'], remote=remote,
                         usage='term' if rule['mode'] == 'term' else 'plot')
            state = source_visibility.check(store, series, dict(check, at=at))
            if not state['eligible']:
                reasons[state['reason']] += 1
                continue
            claim = series_memory.get(store, series, dict(id=row['claim'], revision=row['claim_revision']))
            data, item = series_memory.checked(store, series, claim, cache)
            if delivery._grant(data, item, remote) != language:
                reasons['核准的語言與本次預覽不同'] += 1
                continue
            if rule.get('until'):
                pos = list(context_positions.cluster_edges(text))[-2]
                state = source_visibility.check(store, series, dict(check, at=dict(at, offset=pos)))
                if not state['eligible']:
                    reasons[state['reason']] += 1
                    continue
            if not delivery._matches(item, language, text):
                reasons['本段沒有符合的原文表記'] += 1
            else:
                reasons['未採用，請核對本書優先設定、同名衝突或重複表記'] += 1
        except ValueError as exc:
            reasons[str(exc)] += 1
        except OSError:
            reasons['無法核對來源檔案'] += 1
    return dict(reasons)


def _locations(store, series, rows, text):
    # Proof locations stay in this human view. Never add proof text to a
    # compact spelling grant, or present a neighbouring hit as a local match.
    for row in rows:
        claim = series_memory.get(store, series, dict(id=row['claim'], revision=row['revision']))
        row['locations'] = [dict(edition=p['edition'], volume=p['volume'], paragraph=p['number'])
                            for p in series_memory.proofs(store, claim)]
        row['in_paragraph'] = row['term']['source'] in text


def _preview(store, bid, body):
    desktop_contract.fields(body, ('action', 'chapter', 'paragraph', 'unit'), ('language', 'remote'))
    remote = source_catalog.flag(body.get('remote', False))
    override = body.get('language')
    if override not in (None, 'ja', 'zh-Hans'):
        raise ValueError('請選擇日文或簡中模擬')
    chapter = body['chapter']
    section, units, blocks = hierarchy.blocks(store, bid, chapter)
    block = next((b for pid, b in blocks if pid == body['paragraph'] and b.unit == body['unit']), None)
    if not block:
        raise Conflict('所選段落或工作區塊已變更，請重新搜尋')
    unit = units[block.unit]
    piece = paragraph_drafts.current(store, unit).get(block.block)
    target = context_positions.inline_text(piece[0], unit['mapping'])[0] if piece else block.target
    source, basis = _language(store, bid, chapter, block.text)
    language = override or source
    group = [b for _, b in blocks if b.unit == block.unit]
    result = dict(source=block.text, target=target, protection=block.protection, partial=bool(piece),
                  source_language=source, basis=basis, language=language, simulated=language != source,
                  remote=remote, dispatched=False, grouped=len(group), items=[], paragraph_items=[], near=[],
                  examples=[], exceptions={}, message='')
    parent = hierarchy.parent_series(store, bid)
    if parent['standalone']:
        return dict(result, message='此單書未加入系列，沒有跨卷引用。')
    if language not in ('ja', 'zh-Hans'):
        return dict(result, message='繁中保留原文，無初譯引用。' if language == 'zh-Hant' else basis)
    if unit['locked']:
        return dict(result, message='工作區塊已鎖定，不會送入新初譯。')
    series = parent['id']
    try:
        finalization.guard_model_edit(store, unit)
        work = source_catalog.work(store, series, bid)
        at = dict(book=bid, version=work['version'], section=section, block=block.block, offset=0)
        whole = delivery.preview(store, series, dict(at=at, language=language, remote=remote))
        if whole['unit'] != block.unit:
            raise Conflict('工作位置不一致，請重新搜尋')
        items, near = whole['items'], whole['near']
        if len(group) > 1:
            view = paragraph_drafts.project(unit, [block.block])
            near = []
            matches = delivery._rules(store, view, language, remote, store.terms(bid), near=near)
            items = [delivery.preview_mapping(m) for m in matches]
        reasons = _exceptions(store, series, unit, language, remote, at, block.text,
                              {(m['claim'], m['revision']) for m in items})
        _locations(store, series, whole['items'], block.text)
        if len(group) > 1:
            _locations(store, series, items, block.text)
            if any(m['claim'] not in {w['claim'] for w in whole['items']} for m in items):
                reasons['本段符合，但合併區塊未通過整體範圍或用語檢查'] = 1
        if len(group) > 1 and language == 'zh-Hans':
            items = []  # Partial convert jobs skip reference_delivery.attach.
            result['message'] = '簡中局部轉換不附系列譯名，請另查整個區塊。'
        draft = whole['draft_examples']
        if language == 'ja':
            result['examples'] = [d['example'] for d in draft['items']]
            for reason in draft['omissions']:
                reasons[reason] = reasons.get(reason, 0) + 1
        result.update(items=whole['items'], paragraph_items=items, near=near, exceptions=reasons)
    except ValueError as exc:
        result['message'] = str(exc)
    except OSError:
        result['message'] = '無法核對原書，已停止引用預覽。'
    return result


@source_visibility.read_scope
def handle(store, bid, body):
    if isinstance(body, dict):
        if body.get('action', 'search') == 'search':
            return _search(store, bid, body)
        if body.get('action') == 'preview':
            return _preview(store, bid, body)
        if body.get('action') == 'reference_search':
            import manual_reference
            return manual_reference.search(store, bid, body)
    raise ValueError('不支援這項卷內查詢')
