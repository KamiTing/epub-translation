"""Synthetic review result for the off-screen desktop acceptance."""
from pathlib import Path
import sys
import time
import shutil
from test_reference_examples import Bilingual,local
import analysis_planning
import chapter_review
import reference_delivery
from store import uid,dumps


def seed(case):
    case.bind(case.approved,include_example=True)
    s=case.s
    import project_state
    from test_model_roles import profiles
    setup=project_state.get(s,case.book,'setup')
    project_state.save(s,case.book,'setup',dict(version=setup['version'],data=dict(setup['data'],profiles=profiles())))
    config=dict(local(),profile_role='understanding',task='review_chapters')
    with s.atomic_write():
        for unit in s.rows('SELECT id FROM units WHERE book=?',(case.book,)):
            u=s.unit(unit['id'])
            text=u['source_text'].replace('月島ひかりは月を見上げた。','月島光抬頭望月。')
            key=s._revision(u,text,'test')
            s.db.execute('UPDATE units SET selected=?,version=1 WHERE id=?',(key,u['id']))
    return publish(case,config)


def publish(case,config,reused=None):
    s=case.s
    with s.atomic_write():
        snap=analysis_planning.prepare(s,case.book,[0],config,reused)
        a=case.unit['id']
        text=snap['_sources'][a]['text']
        def quote(k,value):
            start=text.index(value)
            return dict(id=k,unit_id=a,start_cp=start,end_cp=start+len(value),quote=value)
        statements=[dict(id='s1',kind='event',subject='光',object='月',statement='光抬頭望月。',
                         certainty='explicit',evidence_refs=['e1']),
                    dict(id='s2',kind='event',subject='光',object='月',statement='光可能在找人。',
                         certainty='hypothesis',evidence_refs=['e2'])]
        response=dict(contract_version='entity-relations-v3',outline='光抬頭望月。',
                      chapters=[dict(chapter=0,summary='光抬頭望月。')],entities=[],aliases=[],relations=[],
                      patches=[],uncertainties=[],claims=statements,
                      evidence=[quote('e1',text),quote('e2','月島ひかり'),quote('e3','月を見上げた')],
                      counter_evidence=[dict(claim_id='s2',reason='目光投向月亮，動機尚不明。',evidence_refs=['e3'])],
                      summary_sentences=[dict(id='s',chapter=0,text='光抬頭望月。',claim_refs=['s1'])])
        job,rid=uid(),uid()
        s.db.execute("INSERT INTO jobs VALUES(?,?,?,'completed',0,0,1,NULL,?)",
                     (job,case.book,dumps(config),time.time()))
        s.db.execute('INSERT INTO requests VALUES(?,?,0,?,?,NULL)',(rid,job,a,dumps(snap)))
        reference_delivery.record(s,rid,case.book,a,snap)
        chapter_review.save_result(s,dict(id=rid),dict(id=job,book=case.book,config=dumps(config)),
                                   snap,dumps(response),'synthetic')
    result=chapter_review.list_results(s,case.book)[0]
    assert result['data']['scene_evidence'][1]['counter'][0]['quote']=='月を見上げた'
    return result


if __name__=='__main__':
    c=Bilingual()
    c.setUp()
    try:
        seed(c)
        c.s.db.close()
        shutil.copytree(c.root/'shelf',Path(sys.argv[1]),dirs_exist_ok=True)
    finally:
        c.doCleanups()
