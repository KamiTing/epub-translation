"""按已採用的稱呼批次撤回。只使用原實際寫入的片段，絕不搜尋同字替換。"""
import json

from reader_history import HistoryConflict, _request
from reader_impact import protected_ranges
from reader_proposals import _Scope, _digest, _form, term_context
from reader_workflow import _mapped_position
from reader_revisions import edit_document


def _plan(workflow, expected, version):
    h, key = workflow.h, workflow.key
    workflow._clear()
    current = workflow._current(expected)
    if type(version) is not int or not 0 < version <= expected:
        raise HistoryConflict('請選取已套用的稱呼修改。')
    event = h._event(*key, version)
    request = json.loads(event['request'])
    if request.get('actor') != 'terms' or not request.get('offer'):
        raise HistoryConflict('這個版本沒有已採用的稱呼。')
    row = workflow._offer(request['offer'])
    original = json.loads(row['request'])
    if (row['applied'] != event['command'] or row['actor'] != 'terms' or
            original['proposal']['authority'] != workflow._authority(original['scope'])):
        raise HistoryConflict('無法核對原批次的授權或採用紀錄。')

    applied = h._load(*key, version)
    old_scope = _Scope(applied, protected_ranges(applied, h._impact(applied)))
    live_scope = _Scope(current, protected_ranges(current, h._impact(current)))
    delta = 0
    hits, skipped = [], []
    # The original write ran from the end back to the beginning. Compute each
    # selected range as it stood immediately AFTER all replacements.
    for edit in sorted(request['edits'], key=lambda x: x['start']):
        word = edit['replacement']
        start = edit['start'] + delta
        end = start + len(word.encode('utf-16-le')) // 2
        delta = end - edit['end']
        base = old_scope.capture(start, end)
        if base['old'] != word:
            raise HistoryConflict('找不到原批次的修改位置。')
        try:
            a, b = live_scope.locate(base, '原稱呼')
            if base['guard'] not in ('', '人工稿') or _form(current, a, b, word):
                raise ValueError('稱謂或保護範圍已變更')
            change = dict(start=a, end=b, old=word, replacement=edit['old'])
            edit_document(current, change, 'withdraw-check')
        except ValueError:
            skipped.append(term_context(applied, start, end))
            continue
        hits.append(dict(change, context=term_context(current, a, b)))
    view = dict(version=expected, batch=version, current=hits, skipped=skipped)
    view['token'] = _digest([*key, event['command'], view])
    return current, view


def preview(workflow, expected, version):
    with workflow.h._transaction():
        return _plan(workflow, expected, version)[1]


def commit(workflow, expected, version, token, command, confirmed):
    h, key = workflow.h, workflow.key
    with h._transaction(True):
        current, plan = _plan(workflow, expected, version)
        if confirmed is not True or token != plan['token'] or not plan['current']:
            raise HistoryConflict('撤回範圍已變更，請重新確認。')
        if expected == version and not plan['skipped']:
            # Immediate undo can recover the original evidence and protections too.
            request = _request(*key, command, expected, None, 'undo', None, None, None)
        else:
            edits = [{k: row[k] for k in ('start','end','old','replacement')}
                     for row in reversed(plan['current'])]
            before = h.position(*key)
            after = _mapped_position(current, edits, before)
            request = _request(*key, command, expected, edits, 'edit', None, before, after)
            request['actor'] = 'terms'
        request['withdrawn'] = version
        receipt, changed = h._commit(request)
    h._cache = changed
    return receipt
