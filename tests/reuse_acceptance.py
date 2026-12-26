"""Offline full-check reference run for E01/P4. No real providers or user library.

Usage: python -B tests/reuse_acceptance.py
EPUB_APP_ROOT may identify a second already-installed source tree for comparison.
The JSON carries counts, coordinates and timings only, never a prompt or live IDs.
"""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

FIXTURES = Path(__file__).resolve().parent / 'fixtures'
ROOT = Path(os.environ.get('EPUB_APP_ROOT', FIXTURES.parents[1])).resolve()
STAGES = ('translate', 'understand', 'audit', 'recheck')


def exercise(scene, *, protect=False, reject_at=None):
    import book_pipeline
    import chapter_review
    import review_provider
    import review_state
    import server
    import test_book_pipeline
    from test_model_roles import sample, JA
    from store import dumps

    case = test_book_pipeline.PipelineTests()
    case.setUp()
    try:
        store = case.store
        case.bid = book = store.import_book(sample('</p><p>'.join(x[0] for x in scene['pairs']), JA), 'ja', 'source')
        keys = [u['id'] for u in store.units(book,0)['items']]
        assert len(keys) == len(scene['pairs'])
        expected = dict(zip(keys, (v[1] for v in scene['pairs'])))
        profiles = dict(case.profiles, audit=dict(backend='chat', model='fixture-audit'))
        profiles['workflow'] = dict(audit=True, recheck=True)
        if protect:
            first = keys[0]
            store.edit(first,expected[first],0)
            review_state.verify_unit(store,first,dict(basis=review_state.projection(store,book)['_unit_basis'][first]))
            store.save_term(book, dict(kind='術語',source='灯台守',target='燈塔管理員'))
        def one(reject=None):
            calls = {s:[] for s in STAGES}
            def translation(cfg, snap):
                k = snap['unit_id']
                calls['translate'].append([keys.index(k)+1])
                return dumps({'text':expected[k]})
            def review(base, route, payload, *args, **kw):
                packet = json.loads(payload['messages'][-1]['content'].rsplit('\n',1)[-1])
                stage = packet.get('check_stage','understand')
                calls[stage].append([keys.index(k)+1 for k in chapter_review.units(packet)])
                response = case.model(base,route,payload,*args,**kw)
                if stage == 'recheck' and reject is not None:
                    answer = response['choices'][0]['message']
                    obj = json.loads(answer['content'])
                    for vote in obj['decisions']:
                        if vote['id'] == 'unit:' + keys[reject-1]:
                            vote['verdict'] = 'rejected'
                    answer['content'] = dumps(obj)
                response.pop('usage',None)
                return response
            then = time.perf_counter()
            preview = server.pipeline_preview(book,dict(chapters=[0],profiles=profiles))
            preview_seconds = time.perf_counter()-then
            with patch.object(server, 'translate_api', side_effect=translation), \
                    patch.object(review_provider, 'api_call', side_effect=review):
                rid = book_pipeline.create(store,book,profiles,[0])
                book_pipeline.launch(store,rid,profiles,server.pipeline_execute)
                book_pipeline.RUNTIME[rid]["thread"].join(55)
                report = case.wait(rid)
            timings = {s:0 for s in STAGES}
            for job in report.get('usage', []):
                if job['stage'] in timings:
                    timings[job['stage']] += job['seconds'] or 0
            units = [store.unit(k) for k in keys]
            correct = [i+1 for i,u in enumerate(units) if u['selected'] and store.db.execute(
                'SELECT text FROM revisions WHERE id=?', (u['selected'],)).fetchone()[0] == expected[u['id']]]
            return dict(state=report['state'], calls=calls, selected_positions=correct,
                        preview={k:preview['counts'].get(k) for k in ('processing','waiting','reused')},
                        seconds=round(time.perf_counter()-then,4), preview_seconds=round(preview_seconds,4),
                        stage_seconds={s:round(v,4) if calls[s] and v else None for s,v in timings.items()},
                        requests=sum(map(len,calls.values())))
        first, repeat = one(reject_at), one()
        if reject_at is not None:
            final = one()
            positions = list(range(1,len(keys)+1))
            for stage in STAGES:
                covered = [k for page in first['calls'][stage] for k in page]
                assert sorted(covered) == positions, (stage,covered)
            assert repeat['calls']['translate'] == [], repeat
            assert all(repeat['calls'][s] == [[reject_at]] for s in STAGES[1:]), repeat
            assert repeat['preview']['reused'] == len(keys)-1, repeat
            assert repeat['selected_positions'] == positions and final['requests'] == 0, final
            return dict(rejected_position=reject_at, first=first, repeat=repeat, final=final)
        if not protect or first['preview']['waiting'] is not None:
            want = list(range(2 if protect else 1,len(keys)+1))
            assert first['calls']['translate'] == [[i] for i in want], first
            assert all(first['calls'][s] == [want] for s in STAGES[1:]), first
            assert first['selected_positions'] == list(range(1,len(keys)+1)),first
            assert repeat['requests'] == 0, repeat
        return dict(scene=scene['id'], chars=sum(len(p[0]) for p in scene['pairs']),
                    first=first, repeat=repeat)
    finally:
        case.tearDown()


def main():
    sys.path[:0] = [str(ROOT/'tests'), str(ROOT/'core')]
    import build_identity
    core = build_identity.build_core(ROOT)
    with tempfile.TemporaryDirectory() as isolated:
        os.environ['EPUB_DATA_DIR'] = isolated
        scenes = json.loads((FIXTURES/'review_scenes.json').read_text('utf8'))
        import server
        try:
            report = dict(version=core['core_version'],core_build_id=core['core_build_id'],
                      provider='fixed offline replies', model_requests=0, model_tokens=None, quality=None,
                      full=[exercise(scene) for scene in scenes], protection=exercise(scenes[0],protect=True),
                      localized=exercise(dict(pairs=[(f'旅の記録。今日は{i}日目です。',f'旅行紀錄。今天是第{i}天。')
                                                      for i in range(1,101)]),reject_at=51))
        finally:
            server.store.db.close()
            server._session.close()
        print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__ == '__main__':
    main()
