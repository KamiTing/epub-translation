"""C04. Windows preserve scene boundaries and decisions across restarts."""
import copy
import json
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import analysis_planning, analysis_windows as windows, chapter_review, combined_review
from input_integrity import InputBlocked
from store import Conflict, dumps
import review_reuse, scene_analysis as scenes, scene_evidence as ledger, stage_windows
from test_entity_contract_v3 import fixture


def packet(lines):
    rows=[dict(unit_id='u'+str(i),source_text=t,translation=t,editable_translation=t,
               revision='r'+str(i),version=1) for i,t in enumerate(lines,1)]
    snap=dict(task=chapter_review.TASK,mode='combined',draft_chapters=[dict(chapter=0,units=rows)],
              _sources={u['unit_id']:dict(text=u['source_text'],source_sha256=u['unit_id']) for u in rows},
              terms=[],automatic_flags=[],output_contract='v3',_transport_limits={'version':'bounded_legacy.1'})
    scenes.prepare(None,snap)
    return snap


def layout(snap,count):
    with patch.object(stage_windows,'fits',side_effect=lambda p,c:len(chapter_review.units(p))<=count):
        return windows.plan(snap,{})


def owned(packets):
    return [list(chapter_review.units(p)) for p in packets]


def temporary(snap):
    db=sqlite3.connect(':memory:')
    db.row_factory=sqlite3.Row
    db.execute('CREATE TABLE chapter_reviews(id TEXT,data TEXT)')
    db.execute('CREATE TABLE review_access(request TEXT,kind TEXT,key TEXT,data TEXT)')
    current={key:dict(source_sha256=key,selected=u['revision'],version=1)
             for key,u in chapter_review.units(snap).items()}
    return SimpleNamespace(db=db,unit=lambda k:current[k],
                           rows=lambda sql,args:[dict(r) for r in db.execute(sql,args)])


class SceneWindows(unittest.TestCase):
    def test_pack_scenes_first_then_avoid_splitting_question_and_answer(self):
        snap=packet(['雨が降った。','彼は座った。','一方、港は静かだ。','「誰？」','「私だ」','翌朝、港を発つ。'])
        self.assertEqual([v['count'] for v in scenes.describe(snap)],[2,3,1])
        self.assertEqual(owned(layout(snap,4)),[['u1','u2'],['u3','u4','u5','u6']])
        self.assertEqual(len(layout(snap,6)),1)
        packets=layout(snap,2)
        self.assertEqual(owned(packets),[['u1','u2'],['u3'],['u4','u5'],['u6']])
        self.assertEqual(packets[0]['_scene_read'],['u1','u2'])
        self.assertNotIn('u6',packets[2]['_scene_read'])
        self.assertRaises(ValueError,chapter_review.lookup,None,'r',packets[2],'u6')
        self.assertNotIn('_scene_index',chapter_review.public(packets[0]))
        self.assertRaises(InputBlocked,scenes.coverage,snap,[*packets,packets[0]])
        self.assertRaises(InputBlocked,scenes.coverage,snap,packets[1:])

    def test_breaks_inside_a_group_use_the_same_verified_cut_in_all_three_texts(self):
        import analysis_fragments as parts
        lines=['夏の港。','舟が着く。','翌朝、船出。','「誰？」','「僕だ」']
        snap=packet([''.join(lines)])
        source=snap['_sources']['u1']
        pos=[len(''.join(lines[:i])) for i in range(len(lines)+1)]
        spans=[{k:[a,b] for k in parts.KEYS} for a,b in zip(pos,pos[1:])]
        source['part_alignment']=dict(spans=spans)
        snap['_scene_index']=scenes.index(snap)
        scenes.project(snap)
        self.assertEqual([s['source_cp'] for s in scenes.describe(snap)],[[0,pos[2]],[pos[2],pos[5]]])
        def fits(p,c):
            return len(chapter_review.units(p)['u1']['translation'])<=pos[4]
        with patch.object(stage_windows,'fits',side_effect=fits):
            windows_=windows.plan(snap,{})
        self.assertEqual([w['_analysis_fragment']['source_cp'] for w in windows_],[[0,pos[2]],[pos[2],pos[5]]])
        self.assertEqual([scenes.describe(w)[0]['scene'] for w in windows_],[1,2])
        self.assertEqual(len(scenes.describe(windows_[0])),1)
        old=windows_[1]['_analysis_fragment']
        split=parts.packets(windows.scope(snap,['u1']), 'u1', {},bisect_range=old)
        self.assertEqual([p['_analysis_fragment']['source_cp'] for p in split],
                         [[pos[2],pos[3]],[pos[3],pos[5]]])
        scenes.coverage(snap,[windows_[0],*split])

    def test_standalone_heading_and_marker_do_not_license_cross_scene_reads(self):
        snap=packet(['小標','「どうした？」','◇','「大丈夫」'])
        snap['_book']='b'
        store=SimpleNamespace(rows=lambda *_:[dict(id='u1',chapter=0,kind='heading',tag='p')])
        snap['_scene_index']=scenes.index(snap,store)
        self.assertEqual([g['count'] for g in scenes.describe(snap)],[1,1,1,1])
        self.assertEqual(windows.scope(snap,['u2'])['_scene_read'],['u2'])

    def test_retry_keeps_only_safe_neighbours_and_publishes_no_summary(self):
        snap=packet(['過去の秘密。','◆','港に着いた。','「今か？」','「うん」','翌朝、出発した。'])
        snap=review_reuse.scope(snap,{k:{} for k in snap['_sources'] if k!='u4'})
        snap['_scene_index']=scenes.index(snap)
        scenes.project(snap)
        self.assertEqual(snap['_scene_read'],['u3','u4','u5'])
        self.assertEqual(snap['scene_context']['scope'],'local')
        self.assertNotIn('過去の秘密',dumps(chapter_review.public(snap)))
        self.assertNotIn('翌朝',dumps(chapter_review.public(snap)))
        result=dict(fact_graph=dict(summary_sentences=[dict(text='舊摘要')],volume_signal=dict(kind='boundary')))
        ledger.finalize(snap,result)
        self.assertEqual(result['analysis_scope'],dict(local=True,processed=1,windows=1,reused=5))
        self.assertNotIn('volume_signal',result['fact_graph'])
        self.assertEqual(result['fact_graph']['summary_sentences'],[])

    def test_optional_quotes_are_dropped_before_splitting_and_pins_follow_ownership(self):
        snap=packet(['星月','月島'])
        snap.update(_reference_pins=[dict(unit=k) for k in ('u1','u2')],
                    prior_examples=dict(instruction='讀取',items=[dict(match=k) for k in ('星月','月島')]))
        with patch.object(stage_windows,'fits',side_effect=lambda p,c:len(p.get('_reference_pins',[]))<2):
            [whole]=windows.plan(snap,{})
        self.assertEqual(len(whole['_reference_pins']),1)
        self.assertEqual(len(snap['prior_examples']['items']),2)
        child=windows.scope(snap,['u2'])
        self.assertEqual(child['_reference_pins'],[dict(unit='u2')])
        self.assertEqual(child['prior_examples']['items'],[dict(match='月島')])
        with patch.object(stage_windows,'fits',side_effect=lambda p,c:not p.get('_reference_pins')):
            [whole]=windows.plan(snap,{})
        self.assertNotIn('prior_examples',whole)
        self.assertNotIn('_reference_pins',whole)

    def test_replan_in_reading_order_and_cues_from_saved_predecessor_only(self):
        snap=packet(['塔','門','一方、町','店','翌朝、市場','夜'])
        store=temporary(snap)
        self.addCleanup(store.db.close)
        with patch.object(windows,'plan',return_value=layout(snap,2)):
            pid=windows.create(store,'run',0,snap,{})
        result=dict(context=dict(uncertainties='誰拿走了鑰匙？'),fact_graph=dict(claims=[]))
        store.db.execute('INSERT INTO fragment_reviews VALUES(?,?)',('saved',dumps(result)))
        store.db.execute("UPDATE stage_tasks SET state='completed',result=? WHERE ordinal=0",
                         (dumps(dict(review_id='saved')),))
        with patch.object(stage_windows,'fits',return_value=True):
            task=windows.next_task(store,pid,{})
            self.assertIn('誰拿走了鑰匙',task['snapshot'])
            self.assertTrue(windows.split_failed(store,pid,1))
            task=windows.next_task(store,pid,{})
            self.assertEqual(owned([json.loads(task['snapshot'])]),[['u3']])
            self.assertFalse(windows.split_failed(store,pid,0))
            self.assertFalse(windows.split_failed(store,pid,1))
            self.assertEqual(windows.next_task(store,pid,{})['snapshot'],task['snapshot'])
        self.assertEqual(store.db.execute("SELECT count(*) FROM stage_tasks WHERE state='completed'").fetchone()[0],1)

    def test_prior_citation_never_crosses_a_disclosure_boundary_as_a_lead(self):
        snap=packet(['塔','翌朝、町'])
        store=temporary(snap)
        self.addCleanup(store.db.close)
        packets=layout(snap,1)
        packets[0]['_reference_pins']=[dict(unit='u1')]
        with patch.object(windows,'plan',return_value=packets):
            pid=windows.create(store,'run',0,snap,{})
        store.db.execute("UPDATE stage_tasks SET state='completed',result=? WHERE ordinal=0",
                         (dumps(dict(review_id='saved')),))
        self.assertNotIn('leads',json.loads(windows.next_task(store,pid,{})['snapshot'])['scene_context'])


class Opposition(unittest.TestCase):
    def setUp(self):
        self.value,src=fixture()
        self.snap=packet(src.values())
        self.result=combined_review.parse(None,self.snap,self.value)
        self.result['fact_graph']['claims'].append(dict(id='question',kind='event',subject='門',
                  object='塔',statement='呼喊的人或許正在找別人',certainty='hypothesis',evidence_refs=['ev1']))
        self.counter=[dict(claim_id='question',reason='原文呼喊的是涼。',evidence_refs=['ev2'])]

    def test_unverified_or_overlapping_evidence_never_becomes_a_fact(self):
        for row in [dict(self.counter[0],evidence_refs=['ev1']),dict(self.counter[0],evidence_refs=['bad']),
                    dict(self.counter[0],claim_id='c1'),dict(self.counter[0],reason=' ')]:
            self.assertRaises(ValueError,ledger.attach,self.result,[row])
        overlap=copy.deepcopy(self.result)
        proof=next(e for e in overlap['fact_graph']['evidence'] if e['id']=='ev1')
        overlap['fact_graph']['evidence'].append(dict(proof,id='nested',end_cp=proof['start_cp']+1,quote=proof['quote'][:1]))
        self.assertRaises(ValueError,ledger.attach,overlap,[dict(self.counter[0],evidence_refs=['nested'])])
        self.assertRaises(ValueError,ledger.extract,dict(contract_version='entity-relations-v2',counter_evidence=self.counter))
        value,rows=ledger.extract(dict(self.value,counter_evidence=self.counter))
        self.assertNotIn('counter_evidence',value)
        ledger.attach(self.result,rows)
        report=windows.report('task0',self.snap,self.result)
        self.assertEqual(report['claims'][-1]['counter_evidence_refs'],['task0:evidence:ev2'])
        self.assertEqual(report['claims'][-1]['counter_reason'],self.counter[0]['reason'])
        snap=windows.synthesis_packet(self.snap,'plan',[report],dict(level=1,final=True))
        decisions=[dict(source_claim_id=c['id'],disposition='carried',claim_refs=['c1'],reason='依證據保留')
                   for c in report['claims']]
        self.assertRaises(ValueError,windows.parse_coverage,snap,dict(value,analysis_coverage=decisions))
        decisions[-1].update(disposition='deferred',claim_refs=[])
        _,accepted=windows.parse_coverage(snap,dict(value,analysis_coverage=decisions))
        final=dict(analysis_coverage=accepted)
        ledger.finalize(self.snap,final,[('0',self.snap,self.result),('final',snap,final)])
        row=next(r for r in final['scene_evidence'] if r['claim']=='question')
        self.assertEqual((row['disposition'],row['support'][0]['unit_id'],row['counter'][0]['unit_id']),
                         ('deferred','u1','u2'))
        self.result['fact_graph']['evidence'][-1]['quote']='未讀過'
        self.assertRaises(Conflict,ledger.finalize,self.snap,self.result)
