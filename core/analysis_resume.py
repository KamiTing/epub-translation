"""Continue receipted analysis leaves across cancelled jobs, never replay an entire chapter.

A finished analysis is handled by scope_checkpoint. Before synthesis there is no
unit-level review to project, so keep the original partition and prove the same
working basis (including the scope of any lookup) before using even one leaf.
"""
import json

import chapter_review
import hierarchy_context
import reference_examples
from store import Conflict


def _basis(packet):
    return [(k, packet['_sources'][k]['source_sha256'], row['revision'], row['version'],
             row['editable_translation'])
            for k, row in chapter_review.units(packet).items()]


def _same_context(old, new):
    return (_basis(old) == _basis(new)
            and {k: r['source_sha256'] for k, r in old['_sources'].items()} ==
                {k: r['source_sha256'] for k, r in new['_sources'].items()}
            and all(old.get(name) == new.get(name) for name in (
                '_limited_scope', '_volume_grant', 'source_language', 'target_language',
                'mode', 'book_guidance', 'human_checked_context', 'machine_reviewed_context',
                '_occurrence_choices', '_scene_index', '_reused_units')))


def previous(store, chapter, snapshot, config, run=None):
    """Read-only and newest-first. Never use cancelled or incomplete votes as approvals."""
    book = snapshot.get('_book')
    if not book or not store.db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='analysis_plans'").fetchone():
        return None
    if not store.db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='book_pipelines'").fetchone():
        return None
    row = store.db.execute("""SELECT a.id,a.parent,a.result,p.data,b.state FROM analysis_plans a
        JOIN stage_window_plans p ON p.id=a.id JOIN book_pipelines b ON b.id=a.run
        WHERE b.book=? AND a.chapter=? AND a.run!=? ORDER BY b.created DESC,a.rowid DESC LIMIT 1""",
        (book, chapter, run or '')).fetchone()
    if not row or row[2] or row[4] != 'cancelled':
        return None
    pid, old, meta = row[0], json.loads(row[1]), json.loads(row[3])
    if not _same_context(old, snapshot):
        return None
    tasks = {r['ordinal']:r for r in store.rows('SELECT * FROM stage_tasks WHERE plan=?', (pid,))}
    order = meta.get('source_ordinals', list(range(meta['windows'])))
    if len(order) < 2 or not all(n in tasks for n in order):
        return None
    packets, saved = [], {}
    try:
        import receipt_scope
        receipt_scope.pin_lookups(store, None, old, plan=pid)
        chapter_review.verify(store, old)
        reference_examples.guard_destination(store, book, old, config)
        hierarchy_context.verify(store, old, config)
    except (ValueError, OSError):
        # A changed grant or version cannot be carried forward. Replanning
        # uses the current permissions and does not repair the old receipt.
        return None
    for index, ordinal in enumerate(order):
        task = tasks[ordinal]
        packet = json.loads(task['snapshot'])
        if packet.get('_analysis_plan') or not packet.get('_analysis_intermediate'):
            return None
        try:
            chapter_review.verify(store,packet)
        except (ValueError,OSError):
            return None
        packets.append(packet)
        if task['state'] != 'completed':
            continue
        receipt = json.loads(task['result'] or '{}')
        if not receipt.get('saved') or not receipt.get('partial_window') or not receipt.get('review_id'):
            raise Conflict('找不到完整的長篇分窗回執，請先檢查工作紀錄')
        origin = store.db.execute("""SELECT r.id,r.receipt FROM requests r JOIN jobs j ON j.id=r.job
            JOIN fragment_reviews f ON f.id=json_extract(r.receipt,'$.review_id')
            WHERE r.job=? AND j.book=? AND f.id=?""",
            (task['job'],book,receipt['review_id'])).fetchone()
        if not origin or json.loads(origin[1]) != receipt:
            raise Conflict('長篇分窗回執與原任務不符，已停止接續')
        saved[index] = dict(job=task['job'], result=task['result'], request=origin[0])
    if not saved:
        return None
    result = dict(packets=packets,saved=saved,prior=pid)
    if old.get('_memory_catalog'):
        result['_memory_catalog'] = old['_memory_catalog']
    return result
