import sys, tempfile, unittest
from unittest.mock import patch
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
from store import Store,Conflict,dumps
from test_entity_contract_v3 import fixture
import volume_plan as vp, fact_memory, combined_review, review_context, analysis_windows

class Volumes(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store=Store(tmp.name)
        db=self.db=self.store.db
        self.addCleanup(db.close)
        self.chapters=[dict(id=i,source_section='s'+str(i),title=str(i),parents=[]) for i in range(30)]
        db.execute("INSERT INTO books VALUES('b','Web','ja','',?,1)",(dumps(self.chapters),))
        db.commit()

    def test_source_and_mapping(self):
        a,b,c=self.chapters[:3]
        b['parents']=['第一卷']
        c['parents']=['第十捲']
        self.assertEqual([x['chapters'] for x in vp.expand([a,b,c],vp.source_plan([a,b,c])[0],'b')],[[0,1],[2]])
        self.assertFalse(vp.source_plan(self.chapters)[1])
        b['parents']=['第一部 第一章']
        c['parents']=['第一部 第二章']
        self.assertTrue(vp.source_plan(self.chapters)[1])
        self.assertEqual(len(vp.source_plan(self.chapters)[0]),1)
        self.assertFalse(vp.source_plan([dict(c,role='illustration' if c['id']<14 else 'body',parents=[]) for c in self.chapters])[1])
        self.chapters[-1]['role']='publication'
        self.assertFalse(vp.source_plan(self.chapters)[1])

    def test_stable_layout_and_conflict(self):
        start=vp.view(self.store,'b')
        changes=[dict(at='s0',title='一'),dict(at='s14',title='二')]
        for bad in [[],changes[1:],changes+changes,changes[::-1],[dict(at='bad',title='一')]]:
            with self.assertRaises(ValueError):vp.save(self.store,'b',dict(revision=start['revision'],starts=bad))
        updated=vp.save(self.store,'b',dict(revision=start['revision'],starts=changes))
        self.assertEqual([i for v in updated['volumes'] for i in v['chapters']],list(range(30)))
        self.assertEqual(start['volumes'][0]['id'],updated['volumes'][0]['id'])
        with self.assertRaises(Conflict):vp.save(self.store,'b',dict(revision=start['revision'],starts=None))
        self.db.execute("UPDATE books SET chapters=?",(dumps(self.chapters[:10]),))
        self.assertTrue(vp.view(self.store,'b')['stale'])

    def snapshot(self):
        value,sources=fixture()
        snap=dict(mode='combined',draft_chapters=[dict(chapter=0,units=[
            dict(unit_id=k,source_text=t,translation=t,editable_translation=t,revision='r',version=1)
            for k,t in sources.items()])],_sources={k:dict(text=t,source_sha256=k) for k,t in sources.items()},
            terms=[],automatic_flags=[],output_contract='rules')
        vp.enable(self.store,'b',snap)
        return snap,value

    def test_prompt_and_optional_contract(self):
        snap,value=self.snapshot()
        review_context.build_context(snap)
        self.assertIn('volume_signal',snap['output_contract'])
        def parse(**fields):
            return combined_review.parse(None,snap,dict(value,**fields))['fact_graph'].get('volume_signal')
        self.assertIsNone(parse())
        self.assertIsNone(parse(volume_signal=dict(opening='new_arc',opening_ref='no')))
        hint=dict(ending='arc_closed',ending_ref='s1')
        self.assertEqual(parse(volume_signal=hint),hint)
        snap['analysis_window']={'version':'analysis_window.v1'}
        self.assertIsNone(parse(volume_signal=hint))
        snap['analysis_window']={'version':'analysis_synthesis.v1','final':True}
        self.assertEqual(parse(volume_signal=hint),hint)
        snap['_reused_units']={'u':{}}
        self.assertIsNone(parse(volume_signal=hint))

    def test_no_extra_window(self):
        snap,_=self.snapshot()
        with patch('stage_windows.fits',side_effect=lambda s,c:s['output_contract']=='rules'):
            packets=analysis_windows.plan(snap,{})
        self.assertEqual(len(packets),1)
        self.assertNotIn('_volume_signal',packets[0])

    def record(self,i,side,tag):
        snap,value=self.snapshot()
        value['volume_signal']={side:tag,side+'_ref':'s1'}
        facts=combined_review.parse(None,snap,value)['fact_graph']
        facts['summary_sentences'][0]['chapter']=i
        rid='review'+str(i)
        # A volume suggestion needs a real review as well as its derived facts.
        history=dict(_book='b',draft_chapters=[dict(chapter=i,units=[])])
        self.db.execute('INSERT INTO chapter_reviews VALUES(?,?,?,?,?,?,?)',
                        (rid,'b',None,dumps(history),dumps(value),None,1))
        fact_memory.save(self.store,rid,'b',facts)
        fact_memory.activate(self.store,rid,{'c1','c2'})
        basis=dict(id=rid,version=1,source_sha256='hash',selected='rev')
        self.db.execute("INSERT INTO units VALUES(?,'b',?,?,?,'rev',1,0)",(rid,i,i,dumps(dict(source_sha256='hash'))))
        self.db.execute("INSERT INTO pipeline_memory VALUES('run',?,'b','{}',?)",(i,dumps([basis])))
        self.db.execute("INSERT INTO pipeline_chapters(run,chapter,stage,state,review) VALUES('run',?,'done','completed',?)",(i,rid))
        self.db.commit()

    def test_only_adjacent_verified_pairs_and_no_translation_writes(self):
        self.record(4,'ending','arc_closed')
        self.record(6,'opening','new_arc')
        self.record(7,'ending','cliffhanger')
        self.record(8,'opening','new_arc')
        def read():return vp.view(self.store,'b')
        self.assertEqual(read()['suggestions'],[])
        self.record(5,'opening','new_arc')
        got=read()
        self.assertEqual([s['at'] for s in got['suggestions']],['s5'])
        before=list(self.db.execute('SELECT * FROM units'))
        saved=vp.save(self.store,'b',dict(revision=got['revision'],starts=[dict(at='s0',title='一'),dict(at='s5',title='二')]))
        self.assertFalse(saved['suggestions'])
        self.assertEqual(before,list(self.db.execute('SELECT * FROM units')))
        self.assertEqual(0,self.db.execute('SELECT count(*) FROM jobs').fetchone()[0])
        self.assertTrue(vp.save(self.store,'b',dict(revision=saved['revision'],starts=None))['suggestions'])
        self.db.execute("UPDATE units SET version=2 WHERE chapter=4")
        self.assertFalse(read()['suggestions'])
        self.db.execute("UPDATE units SET version=1 WHERE chapter=4")
        self.assertTrue(read()['suggestions'])
        fact_memory.reject(self.store,'review5',['c2'])
        self.assertFalse(read()['suggestions'])
