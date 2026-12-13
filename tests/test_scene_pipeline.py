"""Exercise real window planning, storage, restart and reduction with recorded-style v3 replies."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
import test_parallel_memory as base
from test_reference_examples import local
from store import uid,dumps,Store
import analysis_planning,analysis_windows,analysis_execution,chapter_review,reference_delivery
def setup(case):
    case.work('第一巻 序章\n'+''.join(
        ('翌朝、' if n else '')+'光は港に立った。'+str(n+1)+'番の舟だった。'+'光は空を見上げた。'*50+'\n'
        for n in range(10)),'ja')
    s=case.s
    book=case.chapters[0][0][1]['book']
    cfg=dict(local(),profile_role='understanding',task='review_chapters',language='ja')
    with s.atomic_write():
        for u in s.rows('SELECT id FROM units WHERE book=?',(book,)):
            r=s.unit(u['id'])
            s._revision(r,r['source_text'].replace('光は港に立った。','光站在港邊。').replace('光は空を見上げた。','光抬頭望著天空。'),'test',select=True,expected=0)
        snap=analysis_planning.prepare(s,book,[0],cfg)
    return s,book,cfg,snap


def response(packet):
    summary='光來到港口。'
    reports=packet.get('analysis_reports')
    if reports:
        row=reports[0]['evidence'][0]
        ev=dict(row,id='e1')
    else:
        key,text=next((k,u['source_text']) for k,u in chapter_review.units(packet).items()
                      if '光は港に立った。' in u['source_text'])
        def evidence(q,i):
            start=text.index(q)
            return dict(id=i,unit_id=key,start_cp=start,end_cp=start+len(q),quote=q)
        ev=evidence('光は港に立った。','e1')
    content=dict(contract_version='entity-relations-v3',outline=summary,
                 chapters=[dict(chapter=0,summary=summary)],entities=[],aliases=[],relations=[],
                 patches=[],uncertainties=[],evidence=[ev],
                 claims=[dict(id='c1',kind='event',subject='光',object='港口',statement=summary,
                              certainty='explicit',evidence_refs=['e1'])],
                 summary_sentences=[dict(id='s',chapter=0,text=summary,claim_refs=['c1'])])
    if reports:
        content['analysis_coverage']=[
            dict(source_claim_id=c['id'],disposition='deferred' if c['certainty']=='hypothesis' else 'carried',
                 claim_refs=[] if c['certainty']=='hypothesis' else ['c1'],
                 reason='動機未明。' if c['certainty']=='hypothesis' else '核對港口事件。')
            for report in reports for c in report['claims']]
    else:
        content['evidence'].extend([evidence('光は空を見上げた。','e2'),evidence('番の舟だった。','e3')])
        content['claims'].append(dict(id='c2',kind='event',subject='光',object='船',statement='光也許在找船。',
                                      certainty='hypothesis',evidence_refs=['e2']))
        content['counter_evidence']=[dict(claim_id='c2',reason='沒有交代尋船動機。',evidence_refs=['e3'])]
    return content


def replay(case):
    s,book,cfg,snap=setup(case)
    with s.atomic_write():
        pid=analysis_windows.create(s,uid(),0,snap,cfg)
    sequence=[]
    planned=analysis_planning.preview(snap,cfg)
    def worker(job,ids,active,terms):
        rid=uid()
        pkt=active['_analysis_snapshot']
        sequence.append(active['_stage_window']['ordinal'])
        with s.atomic_write():
            s.db.execute('INSERT INTO requests VALUES(?,?,0,?,?,NULL)',(rid,job,ids[0],dumps(pkt)))
            reference_delivery.record(s,rid,book,ids[0],pkt)
            chapter_review.save_result(s,dict(id=rid),dict(id=job,book=book,config=dumps(cfg)),
                                       pkt,dumps(response(pkt)),'synthetic')
            s.db.execute("UPDATE jobs SET state='completed' WHERE id=?",(job,))
    case.assertFalse(analysis_execution.execute(s,pid,book,cfg,worker,{},lambda:len(sequence)==1))
    case.assertEqual(chapter_review.list_results(s,book),[])
    case.assertEqual(s.db.execute('SELECT count(*) FROM understandings').fetchone()[0],0)
    path=s.path
    s.db.close()
    s=case.s=Store(path)
    rid=analysis_execution.execute(s,pid,book,cfg,worker,{},lambda:False)
    rows=chapter_review.list_results(s,book)
    case.assertEqual(len(rows),1)
    case.assertEqual(rows[0]['id'],rid)
    case.assertEqual(s.db.execute('SELECT count(*) FROM understandings').fetchone()[0],1)
    count=planned['source_windows']
    case.assertGreater(count,1)
    case.assertEqual(rows[0]['data']['analysis_scope']['windows'],count)
    case.assertEqual(sequence,list(range(count+1)))
    trail=rows[0]['data']['scene_evidence']
    case.assertEqual(sum(bool(i['counter']) and i['disposition']=='deferred' for i in trail),count)
    case.assertEqual(sum(i['disposition']=='carried' for i in trail),count)
    case.assertEqual(analysis_execution.execute(s,pid,book,cfg,worker,{},lambda:False),rid)
    case.assertEqual(len(sequence),count+1)
    return dict(planned=planned,coverage=rows[0]['data']['analysis_scope'],calls=sequence,
                trace=len(trail),counter=sum(bool(r['counter']) for r in trail))


class SceneExecution(base.Cases):
    def test_stored_restart_and_counters_from_all_windows(self):
        result=replay(self)
        plan=result['planned']
        self.assertEqual(plan['scene_count'],11)
        self.assertEqual(sum(w['source_chars'] for w in plan['windows']),4725)
        self.assertEqual(result['trace'],result['coverage']['windows']*2+1)

    def test_whole_chapter_when_it_fits_and_a_failed_leaf_does_not_publish(self):
        s,book,cfg,snap=setup(self)
        self.assertEqual(analysis_planning.preview(snap,dict(cfg,context_window_tokens=196608))['source_windows'],1)
        from input_integrity import InputBlocked
        with self.assertRaises(InputBlocked):
            analysis_planning.preview(snap,dict(cfg,context_window_tokens=24000))
        self.assertEqual(chapter_review.list_results(s,book),[])
        self.assertEqual(s.db.execute('SELECT count(*) FROM understandings').fetchone()[0],0)
