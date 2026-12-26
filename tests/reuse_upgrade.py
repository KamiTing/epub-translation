"""E01f. Create a paused work file in an older build, then resume it in this build.

Run python -B tests/reuse_upgrade.py <trusted previous project root>.
Both subprocesses use one new, isolated library. No external models or books.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch


def phase(app, before):
    sys.path[:0]=[str(app/'tests'), str(app/'core')]
    import build_identity
    core = build_identity.build_core(app)
    import server
    import book_pipeline as flow
    import chapter_review
    import review_provider
    import test_book_pipeline
    from store import dumps
    from test_model_roles import sample, JA

    case=test_book_pipeline.PipelineTests()
    case.store=s=server.store
    case.calls=[]
    case.uncertain_entities=case.reject_units=case.fail_once=False
    flow.recover(s)
    if before:
        case.bid=s.import_book(sample('潮が満ちた。</p><p>橋は沈んだ。</p><p>舟で帰ろう。',JA),'ja','source')
        case.profiles=dict(translation=dict(backend='chat',model='local-fixture'),
                           understanding=dict(backend='chat',model='review-fixture',max_source_chars=80000))
        run=flow.create(s,case.bid,case.profiles,[0])
    else:
        run,case.bid,cfg=s.db.execute("SELECT id,book,config FROM book_pipelines WHERE state='paused'").fetchone()
        case.profiles=json.loads(cfg)
    keys=[u['id'] for u in s.units(case.bid,0)['items']]
    drafts = dict(zip(keys, ('漲潮了。', '橋淹沒了。', '搭船回家吧。'), strict=True))
    def translate(cfg, snap):
        case.calls.append(('translate', snap['unit_id']))
        return dumps(dict(text=drafts[snap['unit_id']]))
    calls=[]
    def review(base,route,payload,*a,**kw):
        packet=json.loads(payload['messages'][-1]['content'].rsplit('\n',1)[-1])
        stage=packet.get('check_stage','understand')
        res=case.model(base,route,payload,*a,**kw)
        if stage=='understand':
            units=chapter_review.units(packet)
        else:
            units=[i['unit_id'] for i in packet['check_items']]
        calls.append([stage,[keys.index(k)+1 for k in units]])
        if before and stage=='audit':
            msg=res['choices'][0]['message']
            votes=json.loads(msg['content'])['decisions']
            msg['content']=dumps(dict(decisions=votes[:1],remaining_ids=[d['id'] for d in votes[1:]]))
            flow.action(s,run,'pause')
        return res

    with patch.object(server,'translate_api',side_effect=translate),patch.object(review_provider,'api_call',side_effect=review):
        flow.launch(s,run,case.profiles,server.pipeline_execute)
        state=case.wait(run)
        new=sum(stage=='translate' for stage,_ in case.calls)
        if before:
            assert state['state']=='paused' and new==3 and calls==[['understand',[1,2,3]],['audit',[1,2,3]]],state['error']
            assert state['chapters'][0]['progress']['windows']['check_completed']==1
        else:
            assert state['state']=='completed' and not new and calls==[['audit',[2,3]],['recheck',[1,2,3]]],(state['state'],state['error'],calls)
            saved=[s.unit(k)['selected'] for k in keys]
            assert all(saved)
            assert [s.db.execute('SELECT text FROM revisions WHERE id=?',(k,)).fetchone()[0]
                    for k in saved] == list(drafts.values())
            case.calls.clear()
            assert case.wait(case.launch([0]))['state']=='completed'
            assert not case.calls and [s.unit(k)['selected'] for k in keys]==saved
    s.db.close()
    print(json.dumps(dict(version=core['core_version'],core_build_id=core['core_build_id'],
                     status=state['state'],draft_requests=new,review_targets=calls,
                     repeat_requests=None if before else len(case.calls))))


if __name__=='__main__':
    if len(sys.argv)==2:
        with tempfile.TemporaryDirectory() as temp:
            for op,app in [('create',Path(sys.argv[1]).resolve()), ('continue',Path(__file__).resolve().parents[1])]:
                subprocess.run([sys.executable,'-B','-X','utf8',__file__,op,str(app)],check=True,
                               env=dict(os.environ,EPUB_DATA_DIR=temp))
    elif len(sys.argv)==3 and os.environ.get('EPUB_DATA_DIR') and sys.argv[1] in ('create','continue'):
        phase(Path(sys.argv[2]),sys.argv[1]=='create')
    else:
        raise SystemExit(__doc__)
