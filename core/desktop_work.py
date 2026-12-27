"""Project-scoped status for native clients. This read never dispatches or resumes work."""
import json
import re

import book_pipeline
import chapter_labels
import dispatch_state
import hierarchy
import paragraph_drafts
import progress_cache
import review_state
from store import Conflict


def _latest(db, book):
    # Do not lose a paused workflow behind a more recent historical job or a
    # job from another book. Pipeline subjobs belong to the workflow itself.
    return db.execute("""
        SELECT *,state IN ('running','queued','pausing','paused') AS active FROM (
          SELECT 'pipeline' AS mode,id,config,state,error,created,0 AS done,0 AS total
            FROM book_pipelines WHERE book=?
          UNION ALL
          SELECT 'translate',id,config,state,error,created,done,total FROM jobs WHERE book=?
            AND json_extract(config,'$._pipeline_id') IS NULL
            AND coalesce(json_extract(config,'$.task'),'translate')='translate'
            AND json_extract(config,'$._desktop_selection') IS NOT NULL
        ) ORDER BY active DESC, created DESC LIMIT 1""", (book, book)).fetchone()


def _scope_stats(store, bid, chapters, scope, overview):
    saved = paragraphs = selected = units = 0
    for chapter in overview['chapters']:
        n = chapter['id']
        if n not in chapters:
            continue
        limit = scope.get(str(n))
        if not limit:
            paragraphs += chapter['paragraphs']
            saved += chapter['translated_paragraphs']
            units += chapter['units']
            selected += chapter['translated']
            continue
        for key in hierarchy.chapter_units(store, bid, n, scope):
            unit = store.unit(key)
            blocks = {paragraph_drafts.block_id(p) for p in unit.get('parts') or [unit]}
            wanted = set(limit['pieces'].get(key, blocks))
            if not wanted <= blocks:
                raise Conflict('原工作段落已變更，請重新選取。')
            units += 1
            selected += bool(unit['selected'])
            paragraphs += len(wanted)
            saved += len(wanted) if unit['selected'] else len(wanted & paragraph_drafts.current(store, unit).keys())
    return dict(saved_paragraphs=saved, paragraphs=paragraphs, selected_units=selected, units=units)


def _deliveries(db, bid, key, pipeline):
    clause = "json_extract(j.config,'$._pipeline_id')=?" if pipeline else "j.id=?"
    return db.execute(f"""SELECT count(*),count(*) FILTER (
             WHERE d.state IN {dispatch_state.OPEN} AND r.receipt IS NULL)
        FROM request_dispatches d JOIN requests r ON r.id=d.request
        JOIN jobs j ON j.id=r.job WHERE j.book=? AND {clause}""", (bid, key)).fetchone()


def current(store, bid, controls):
    with progress_cache.snapshot(store):
        overview = review_state.overview(store, bid)
        unknown = store.db.execute("""SELECT command_id FROM desktop_commands_v1
          WHERE book=? AND json_extract(result,'$.state')='unknown' ORDER BY rowid DESC LIMIT 1""",
                                   (bid,)).fetchone()
        valid = [c for c in overview['chapters'] if c['units']]
        value = dict(mode=None, id=None, state=None, error=None, worker_active=False, safe_to_close=True,
                     done=0, total=0, dispatches=0, unresolved=0, saved_paragraphs=0, paragraphs=0,
                     selected_units=0, units=0, chapters=[], restart_spec=None, config={},
                     unknown_command_id=unknown[0] if unknown else None, book_chapters=len(valid),
                     complete_chapters=sum(bool(c['workflow_complete']) for c in valid))
        work = _latest(store.db, bid)
        if not work:
            return value
        key, state, config = work['id'], work['state'], json.loads(work['config'])
        pipeline = work['mode'] == 'pipeline'
        sent, pending = _deliveries(store.db, bid, key, pipeline)
        error = work['error']
        if pipeline and state == 'paused' and (error or '').startswith('指定停點｜'):
            error = '指定停點｜' + chapter_labels.pause_caption(store, bid, error.split('｜', 1)[1])
        if error and re.search(r'(?i)bearer\s|authorization|api[_ -]?key|token\s*[:=]|https?://|sk-[a-z0-9_-]{10,}', error):
            error = '工作中斷，請檢查模型設定與連線。'
        value.update(id=key, mode=work['mode'], state=state, error=error,
                     dispatches=sent, unresolved=pending)
        if pending and state not in ('cancelled','running','queued','pausing'):
            owner = "json_extract(j.config,'$._pipeline_id')=?" if pipeline else "j.id=?"
            unresolved = store.db.execute(f"""SELECT r.id FROM requests r JOIN jobs j ON j.id=r.job
                JOIN request_dispatches d ON d.request=r.id JOIN dispatch_remote m ON m.attempt=d.id
                WHERE j.book=? AND {owner} AND j.state IN ('failed','interrupted','paused')
                AND j.epoch=r.epoch AND d.state='started' AND r.receipt IS NULL
                AND m.provider='codex' AND json_extract(j.config,'$.backend')='codex'
                ORDER BY d.created LIMIT 1""",(bid,key)).fetchone()
            if unresolved:
                value['codex_lookup'] = unresolved[0]
        if pipeline:
            runtime = book_pipeline.RUNTIME.get(key)
            active = bool(runtime and runtime['thread'].is_alive())
            rows = store.rows("""SELECT chapter,state,stage FROM pipeline_chapters
                                 WHERE run=? ORDER BY chapter""", (key,))
            chapters = {r['chapter'] for r in rows}
            scope = config.get('unit_scope', {})
            safe = {role: book_pipeline.safe_config(config[role])
                    for role in ('translation', 'understanding', 'audit') if role in config}
            for name in ('workflow', 'chapter_languages'):
                if name in config:
                    safe[name] = config[name]
            # Single-paragraph projects may have a complete pipeline record
            # even though no full unit was available to the long-context stages.
            only_pieces = bool(chapters) and all(
                str(n) in scope and scope[str(n)].get('units') and
                set(scope[str(n)]['units']) == set(scope[str(n)]['pieces']) for n in chapters)
            value.update(chapters=rows, paragraph_only=only_pieces,
                         done=sum(r['stage']=='done' for r in rows), total=len(rows),
                         config=safe, worker_active=active,
                         safe_to_close=not active and state not in ('running','pausing'))
        else:
            control = controls.get(key)
            active = bool(control and not control.get('finished'))
            boundary = (state == 'paused' and active and control['pause'].is_set()
                        and control.get('at_boundary') is True)
            languages = config['_desktop_languages']
            chapters = {int(n) for n in languages}
            value.update(config=dict(translation=book_pipeline.safe_config(config), chapter_languages=languages),
                         done=work['done'], total=work['total'], worker_active=active,
                         safe_to_close=not active or boundary,
                         chapters=[dict(chapter=n, state=state, stage='translate') for n in sorted(chapters)])
            selection = config['_desktop_selection']
            try:
                scope = hierarchy.for_book(store, bid, selection)['unit_scope']
            except (ValueError, Conflict):
                value['error'] = '原範圍已改變，請重新選取。'
                return value
            if state == 'interrupted' and not pending and not unknown:
                original = book_pipeline.safe_config(config['_desktop_profile'])
                original['draft_policy'] = 'reuse'
                value['restart_spec'] = dict(mode='translate', scope='hierarchy', selection=selection,
                    profiles=dict(translation=original), language_overrides=languages)
        value.update(_scope_stats(store, bid, chapters, scope, overview))
        return value
