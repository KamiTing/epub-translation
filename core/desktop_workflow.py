"""Read-only desktop decisions. Commands use the same planners again at execution."""
import json

import book_pipeline
import chapter_routes
import dispatch_state
import hierarchy
import model_routes
import progress_cache
import reuse_plan
import review_state
import session_schema
import volume_handoff
import work_obligations
import workflow_policy
from planning_inputs import BookInputs
from reuse_evidence import fingerprint
from store import Conflict, dumps


def _action(reason=None, body=None):
    return dict(enabled=not reason, reason=reason, body=None if reason else body)


def _profiles(values):
    if not isinstance(values, dict):
        raise ValueError('模型設定無效')
    result = {}
    if set(values) - {'translation','understanding','audit','reference','workflow'}:
        raise ValueError('請以本次勾選範圍和語言預覽工作')
    for role in ('translation', 'understanding', 'audit'):
        if role in values:
            if (not isinstance(values[role], dict) or
                    set(values[role]) - session_schema.PROFILE - {'api_key'}):
                raise ValueError('模型設定無效')
            result[role] = book_pipeline.safe_config(values[role])
    session_schema.validate('setup', dict(profiles=result))
    return result


def _ready(store, bid, targets, *, pipeline):
    states = ('running', 'pausing', 'paused') if pipeline else ('running', 'pausing')
    if store.db.execute("""SELECT 1 FROM book_pipelines WHERE book=?
            AND state IN (SELECT value FROM json_each(?))""", (bid, dumps(states))).fetchone():
        raise Conflict('請先暫停、續跑或結束原工作')
    if store.db.execute("SELECT 1 FROM jobs WHERE book=? AND state IN ('running','queued','paused')",
                        (bid,)).fetchone():
        raise Conflict('這本書已有工作')
    _check_delivery(store, bid, targets)


def _check_delivery(store, bid, targets):
    # Also check unfinished work started independently of the current pipeline.
    if not targets:
        return
    for row in store.rows(f"""SELECT DISTINCT r.snapshot,r.unit FROM request_dispatches d
            JOIN requests r ON r.id=d.request JOIN jobs j ON j.id=r.job
            WHERE j.book=? AND d.state IN {dispatch_state.OPEN} AND r.receipt IS NULL""", (bid,)):
        if targets & dispatch_state.targets(json.loads(row['snapshot']), row['unit']):
            raise Conflict('此範圍有派送結果未知或待驗證，請先查詢原請求')


def _selection(store, bid, body):
    """Translate-only commands always bind the exact hierarchy revision."""
    scope = body['scope']
    if scope == 'hierarchy':
        return body['selection']
    work = hierarchy.tree(store, bid)
    revision = work['works'][0]['revision']
    if scope == 'book':
        return dict(revision=revision, all=True)
    if scope not in ('chapter','selected'):
        raise ValueError('只翻譯請明確選擇章段或全書')
    chapters = body.get('chapters')
    if (not isinstance(chapters, list) or not chapters or any(type(n) is not int for n in chapters)
            or len(set(chapters)) != len(chapters) or (scope == 'chapter' and len(chapters) != 1)):
        raise ValueError('請選擇有效章節')
    ids = [c['id'] for v in work['volumes'] for c in v['chapters'] if c['number'] in chapters]
    if len(ids) != len(chapters):
        raise Conflict('章節已變更，請重新選取')
    return dict(revision=revision, chapters=ids)


def _translation(store, bid, body):
    chosen = hierarchy.for_book(store, bid, body.get('selection'))
    chapters, scope = chosen['chapters'], chosen['unit_scope']
    original = _profiles({'translation': body['config']})['translation']
    if not original.get('backend') or (original.get('local_only') and
                                       original['backend'] in ('codex','external','antigravity')):
        raise ValueError('請確認初譯後端與僅本機端點設定')
    routes = chapter_routes.resolve(store, bid, chapters, body.get('language_overrides', {}))
    if len(set(routes.values())) != 1:
        raise ValueError('只翻譯一次限同一語言，請分章選擇或改完整流程')
    language = next(iter(routes.values()))
    config = chapter_routes.translation(original, language)
    if language not in chapter_routes.LOCAL:
        if config['backend'] == 'convert' or not config.get('model'):
            raise ValueError('請先選擇日文初譯模型')
    if config.get('draft_policy') == 'reunderstand':
        raise ValueError('重新理解需要完整流程，請改選沿用或重翻')
    profiles = dict(translation=config, unit_scope=scope, chapter_languages=routes)
    run = dict(book=bid, config=dumps(profiles))
    inputs = BookInputs(store, bid)
    drafts = dict(translate=[], reuse=[], protected=[])
    actions = dict(new={}, redo={}, reuse={}, protected={})
    blocks, waiting, basis = {}, {}, []
    for chapter in chapters:
        data = inputs.chapter(chapter)
        ids, held, settled = work_obligations.scope(store, run, chapter, inputs=data)
        _, plan, pieces = reuse_plan.drafting(store, bid, chapter, profiles, waiting=held, inputs=data)
        positions = reuse_plan.draft_actions(store, data, scope.get(str(chapter), {}), plan, pieces)
        for group, units in positions.items():
            actions[group].update(units)
        for group, keys in plan.items():
            drafts[group].extend(keys)
        blocks.update(pieces)
        waiting.update(held)
        for key in ids:
            u = data.units[key]
            basis.append((key, u['source_sha256'], u['version'], u['selected'], u['locked'], key in settled))
    counts = dict(paragraphs=chosen['paragraphs'], units=len(basis))
    preview = dict(scope='hierarchy', chapters=chapters, unit_scope=scope, chapter_languages=routes,
                   counts=counts, drafts=drafts, draft_actions=actions, blocks=blocks, waiting_reasons=waiting,
                   draft_counts={k: len(v) for k,v in drafts.items()})
    preview['preview_revision'] = fingerprint([bid, body['selection'], original, preview, basis])
    config = dict(config, task='translate', language=language, _scope='hierarchy', _selected_only=True,
                  _blocks=blocks, chapter_contexts=None)
    return preview, config


def _translation_ready(store, bid, preview):
    ids = preview['drafts']['translate']
    if not ids:
        raise Conflict('所選段落已有譯稿或受保護，沒有待翻譯內容')
    _ready(store, bid, set(ids), pipeline=False)
    return ids


def translation_plan_for_start(store, bid, body):
    """Called by /jobs inside its lock and transaction, before inserting a job."""
    if (body.get('book') != bid or body.get('scope') != 'hierarchy'
            or not isinstance(body.get('config'), dict) or body['config'].get('task','translate') != 'translate'):
        raise ValueError('章段選取僅供本書的初譯工作')
    preview, config = _translation(store, bid, body)
    if body.get('preview_revision') != preview['preview_revision']:
        raise Conflict('範圍、稿件或設定已變更，請重新預覽')
    ids = _translation_ready(store, bid, preview)
    if config['backend'] != 'convert' and body['config'].get('api_key'):
        model_routes.attach_api_key(config, body['config']['api_key'])
    return config, ids, preview['chapter_languages']


def _targets(plan):
    return {row['unit'] for row in plan['obligations']['rows']
            if row['next_action'] not in ('await_human','reuse','done','apply')}


def _new(store, bid, body, result):
    scope = body.get('scope')
    if scope not in ('hierarchy','chapter','selected','book','remaining'):
        raise ValueError('請選擇本次範圍')
    if (scope == 'hierarchy') != ('selection' in body) or ('chapters' in body and scope not in ('chapter','selected')):
        raise ValueError('範圍與勾選內容不符，請重新選取')
    profiles = _profiles(body.get('profiles', {}))
    if 'translation' not in profiles:
        raise ValueError('請先設定初譯方式')
    command = dict(scope=scope, language_overrides=body.get('language_overrides', {}))
    if result['mode'] == 'translate':
        command.update(scope='hierarchy', selection=_selection(store, bid, body), book=bid,
                       config=dict(profiles['translation'], task='translate'))
        result['preview'], _ = _translation(store, bid, command)
        _translation_ready(store, bid, result['preview'])
    else:
        command.update(profiles=profiles, workflow=result['workflow'])
        for key in ('selection','chapters'):
            if key in body:
                command[key] = body[key]
        preview = result['preview'] = review_state.preview(store, bid, command)
        if not preview['chapters']:
            raise ValueError('所選範圍沒有待處理章節')
        targets = set()
        for plan in preview['execution_plan']:
            windows = plan.get('analysis_windows', {})
            if windows.get('status') == 'blocked':
                raise Conflict(windows['note'])
            targets.update(_targets(plan))
        _ready(store, bid, targets, pipeline=True)
    command['preview_revision'] = result['preview']['preview_revision']
    result['actions']['start'] = _action(body=command)


def _resume(store, run, saved, result):
    key = run['id']
    book_pipeline.validate_resume(store, key, saved)
    rows = store.rows('SELECT chapter,stage,state FROM pipeline_chapters WHERE run=? ORDER BY chapter', (key,))
    handoff = volume_handoff.describe(store, dict(run, chapters=rows)) or {}
    if handoff.get('error'):
        raise Conflict(handoff['error'])
    preview = result['preview'] = dict(chapters=rows, handoff=handoff, unit_scope=saved.get('unit_scope', {}),
                                       chapter_languages=saved.get('chapter_languages'), execution_plan=[])
    inputs = BookInputs(store, run['book'])
    targets = set()
    for row in rows:
        chapter, stage = row['chapter'], row['stage']
        if stage == 'done':
            continue
        if stage in ('translate','understand'):
            plan = reuse_plan.build(store, run, chapter, book_inputs=inputs)
            item = reuse_plan.public(plan)
            targets.update(_targets(item))
            if stage == 'translate' and plan['drafts']['translate']:
                item['next_stage'] = 'translate'
        else:
            # An in-progress check resumes its own receipt windows. Re-planning
            # as a new chapter would falsely advertise a new translation.
            ids, waiting, settled = work_obligations.scope(store, run, chapter, whole=True,
                                                           inputs=inputs.chapter(chapter))
            item = dict(chapter=chapter, next_stage=stage, waiting_reasons=waiting,
                        protected=list(settled), pending=[k for k in ids if k not in waiting and k not in settled])
            if stage != 'apply':
                targets.update(item['pending'])
        preview['execution_plan'].append(item)
    _check_delivery(store, run['book'], targets)
    result['actions']['resume'] = _action(body=dict(action='resume', profiles=saved,
                                                    volume_confirmation=handoff.get('confirmation')))


def decide(store, bid, body):
    """A run pins its own scope and profiles. Only review_mode requests a policy preview."""
    if not isinstance(body, dict) or set(body) - {'run','mode','scope','selection','chapters','profiles',
                                                 'language_overrides','workflow','review_mode'}:
        raise ValueError('工作預覽欄位無效')
    with progress_cache.snapshot(store):
        if not store.db.execute('SELECT 1 FROM books WHERE id=?', (bid,)).fetchone():
            raise ValueError('書籍不存在')
        key = body.get('run')
        if 'run' in body and (not isinstance(key, str) or not key):
            raise ValueError('工作識別碼無效')
        mode = 'pipeline' if key else body.get('mode', 'pipeline')
        if mode not in ('translate','pipeline'):
            raise ValueError('工作模式無效')
        if key:
            row = store.db.execute('SELECT * FROM book_pipelines WHERE id=? AND book=?', (key, bid)).fetchone()
            if not row:
                raise ValueError('工作不屬於本書')
            saved = json.loads(row['config'])
            roles = _profiles({k:v for k,v in saved.items() if k in ('translation','understanding','audit')})
            policy = workflow_policy.normalize(saved.get('workflow'))
            saved = dict(roles, workflow=policy, **{k:saved[k] for k in ('chapter_languages','unit_scope') if k in saved})
        else:
            settings = body.get('profiles', {})
            if not isinstance(settings, dict):
                raise ValueError('模型設定無效')
            policy = workflow_policy.normalize(body.get('workflow', settings.get('workflow')))
        proposed = workflow_policy.switch(policy, body.get('review_mode', policy['review_mode']))
        actions = dict(start=_action('接續工作不可另行啟動'), resume=_action('尚未指定可續跑工作'),
                       change_policy=_action('請指定暫停工作和新的審查方式'))
        result = dict(mode=mode, run=key, workflow=proposed, human_workflow=workflow_policy.switch(proposed,'human'),
                      preview=None, actions=actions)
        action = 'start'
        try:
            if not key:
                _new(store, bid, body, result)
            elif proposed != policy:
                action = 'change_policy'
                actions['resume'] = _action('請先取消或儲存審查方式預覽')
                command = dict(workflow=proposed)
                result['preview'] = book_pipeline.change_policy(store, key, command)
                command.update(apply=True, preview_revision=result['preview']['preview_revision'])
                actions[action] = _action(body=command)
            else:
                action = 'resume'
                _resume(store, dict(row), saved, result)
        except ValueError as exc:
            actions[action] = _action(str(exc))
        return result
