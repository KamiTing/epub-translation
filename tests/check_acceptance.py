"""Offline pre-D04 comparison. Output contains counts only, no titles or requests.
EPUB_APP_ROOT may point at a source tree with a standalone core identity.
"""
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(os.environ.get('EPUB_APP_ROOT',Path(__file__).resolve().parents[1])).resolve()


def delivery():
    import book_pipeline
    import chapter_review
    import review_transport
    from store import dumps
    from test_independent_checks import Projection,record
    from test_model_roles import sample,JA
    p=Projection()
    try:
        p.setUp()
        s=p.store
        rows=[]
        for scenario in ('ordinary','long','repeated'):
            if scenario=='ordinary':
                packet=p.audit
            else:
                unique=scenario!='repeated'
                source=['同じ日の夕暮れだった。'*68+(str(i) if unique else '') for i in range(6)]
                target=['那是同一天的傍晚。'*68+(str(i) if unique else '') for i in range(6)]
                bid=s.import_book(sample('</p><p>'.join(source),JA),'ja','source')
                ids=[u['id'] for u in s.units(bid,0)['items']]
                assert len(ids)==6
                for k,text in zip(ids,target):
                    s.revision(s.unit(k),text,'模型',select=True,expected=0)
                snap=chapter_review.prepare(s,bid,[0],80000,[],mode='combined')
                data=dict(candidates=[],entity_graph=dict(entities=[],aliases=[],relations=[]))
                packet=book_pipeline.check_snapshot(s,record(s,bid,snap,data),'audit')
            public=chapter_review.public(packet)
            units=chapter_review.units(public)
            full=chapter_review.units(packet)
            assert list(units)==list(full)
            for key,row in units.items():
                assert row['source_text']==full[key]['source_text']
                assert row['proposed_translation']==full[key]['proposed_translation']
                if packet.get('_text_projection'):
                    import check_projection
                    assert check_projection.current(row)==full[key]['editable_translation']
                else:
                    assert row['editable_translation']==full[key]['editable_translation']
            for mode in ('direct','json','markdown'):
                if mode=='direct':
                    messages=[dict(role='user',content=packet['output_contract']+'\n'+json.dumps(public,ensure_ascii=False))]
                    pages=None
                else:
                    prepared=review_transport.prepare(packet,dict(input_presentation=mode))
                    messages=review_transport.messages(prepared,'')
                    pages=len(prepared['_render']['pages'])
                rows.append(dict(scene=scenario,presentation=mode,units=len(units),obligations=len(public['check_items']),
                                 message_bytes=len(dumps(messages).encode()),pages=pages))
        return rows
    finally:
        p.doCleanups()


def routing(term):
    import test_machine_resolution
    from test_model_roles import sample,JA
    from store import dumps
    t=test_machine_resolution.MachineResolutionTests()
    t.setUp()
    try:
        t.configure()
        t.reject_units=False
        t.bid=t.store.import_book(sample(('ルナは海を見ていた。' if term else '空は青く澄み渡っていた。')
                    +'今日はとても良いお天気だと思いました。こんな日には何があるだろう。',JA),'ja','source')
        key=t.store.units(t.bid,0)['items'][0]['id']
        t.chapters=[0]
        if term:
            t.store.save_term(t.bid,dict(source='ルナ',target='露娜',kind='人物'))
        before,after=('ルナ','露娜') if term else ('當時','那時')
        draft=before+('眺望著大海。' if term else '天空水藍。')
        t.store.revision(t.store.unit(key),draft,'模型',select=True,expected=0)
        base=t.model

        def reply(url,route,payload,*args,**kw):
            response=base(url,route,payload,*args,**kw)
            packet=json.loads(payload['messages'][-1]['content'].rsplit('\n',1)[-1])
            msg=response['choices'][0]['message']
            value=json.loads(msg['content'])
            if not term and packet.get('check_stage'):
                decision=value['decisions'][0]
                decision['verdict']='rejected'
                if (ROOT/'core/repair_routing.py').exists():
                    decision['repair_span']=dict(kind='wording',before=before,start_cp=0,end_cp=2)
            if packet.get('resolution_phase')=='judge':
                value['spans']=[dict(before=before,instruction='修正指定用語')]
            if packet.get('resolution_phase')=='repair':
                value['replacements']=[dict(before=before,after=after)]
            msg['content']=dumps(value)
            return response

        t.model=reply
        result=t.run_one()
        assert result['state']=='completed', (result['state'],result['error'])
        saved=t.store.db.execute('SELECT text FROM revisions WHERE id=?',(t.store.unit(key)['selected'],)).fetchone()[0]
        assert saved==draft.replace(before,after)
        stages=[s[0] for s in t.steps]
        assert stages[-2:]==['verify','verify']
        return dict(case='registered_name' if term else 'same_location',calls=len(stages),
                    steps=stages,expected_selected=True)
    finally:
        t.tearDown()


def main():
    sys.path[:0]=[str(ROOT/'tests'),str(ROOT/'core')]
    import build_identity
    core = build_identity.build_core(ROOT)
    with tempfile.TemporaryDirectory() as tmp:
        os.environ['EPUB_DATA_DIR']=tmp
        import server
        try:
            result=dict(version=core['core_version'],core_build_id=core['core_build_id'],
                        provider='offline fixtures',live_calls=0,reported_tokens=None,delivery=delivery(),
                        routing=[routing(term) for term in (True,False)])
        finally:
            server.store.db.close()
            server._session.close()
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
