import copy,json,sqlite3,sys,unittest
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
from test_entity_contract_v3 import fixture
from entity_contract_v3 import normalize
from person_context import project,translation_rules
import fact_memory,name_rules
from store import dumps

class NameRuleTests(unittest.TestCase):
    def setUp(self):
        value,sources=fixture();graph,facts=normalize(value,sources);graph['claims']=facts['claims']
        self.units={k:{'id':k,'unit_id':k,'book':'b','chapter':0,'ordinal':i+1,'source_sha256':'hash-'+k,'source_text':v,'mapping':{}} for i,(k,v) in enumerate(sources.items())}
        for key,chapter,ordinal in [('before',0,0),('after',0,3),('other',1,4)]:
            self.units[key]={'id':key,'unit_id':key,'book':'b','chapter':chapter,'ordinal':ordinal,'source_sha256':'hash-'+key,'source_text':'涼は歩いた。','mapping':{}}
        self.store=SimpleNamespace(db=sqlite3.connect(':memory:'),unit=lambda key:self.units[key])
        self.store.db.executescript('CREATE TABLE chapter_reviews(id TEXT,created INTEGER,book TEXT,snapshot TEXT);CREATE TABLE pipeline_chapters(run TEXT,chapter INTEGER,review TEXT);CREATE TABLE pipeline_memory(run TEXT,chapter INTEGER,data TEXT);')
        self.result={'entity_graph':graph,'fact_graph':facts}
        self.snapshot={'_sources':{k:{'text':v,'source_sha256':'hash-'+k} for k,v in sources.items()}}
        self.save('r',1)
    def tearDown(self):self.store.db.close()
    def save(self,review,created):
        self.store.db.execute('INSERT INTO chapter_reviews VALUES(?,?,?,?)',(review,created,'b',dumps(self.snapshot)))
        name_rules.save(self.store,review,'b',self.result,self.snapshot)
        fact_memory.save(self.store,review,'b',self.result['fact_graph'])
    def approve(self,review='r'):
        fact_memory.activate(self.store,review,{'c1','c2'})
        self.store.db.execute('INSERT INTO pipeline_chapters VALUES(?,0,?)',(review,review))
        self.store.db.execute('INSERT INTO pipeline_memory VALUES(?,0,?)',(review,dumps(self.result['entity_graph'])))
    def rules(self,key):return name_rules.effective(self.store,'b',[self.units[key]])
    def test_pending_not_promoted_and_approved_form_only_after_reveal(self):
        self.assertEqual(self.rules('after'),[]);self.approve()
        self.assertEqual(self.rules('before'),[]);self.assertEqual(self.rules('other'),[])
        rules=self.rules('after');self.assertEqual([r['source'] for r in rules],['涼'])
        view=project([],[self.units['after']],'translate',machine_rules=rules)
        self.assertEqual(view['name_forms'][0]['target'],'涼')
        self.assertEqual(view['name_forms'][0]['approval'],'machine_checked')
        self.assertNotIn('三原',str(view))
        self.assertEqual(translation_rules({'person_context':view},self.units['after']['source_text'])[0]['target'],'涼')
    def test_approval_from_prior_quote_is_not_a_blanket_name_permission(self):
        self.approve()
        self.assertTrue(self.rules('after'))
        self.snapshot['_reference_pins']=[dict(claim='private')]
        self.store.db.execute('UPDATE chapter_reviews SET snapshot=? WHERE id=?',(dumps(self.snapshot),'r'))
        self.assertEqual(self.rules('after'),[])

    def test_rejection_or_source_change_revokes_effective_rule(self):
        self.approve();self.assertTrue(self.rules('after'))
        fact_memory.reject(self.store,'r',{'c2'});self.assertEqual(self.rules('after'),[])
        fact_memory.activate(self.store,'r',{'c1','c2'})
        self.units['u1']['source_sha256']='new';self.assertEqual(self.rules('after'),[])
    def test_newer_pending_does_not_fall_back_to_old_approval(self):
        self.approve();self.save('new',2)
        self.assertEqual(self.rules('after'),[])
    def test_same_name_people_never_choose_first_rule_or_fall_back(self):
        self.approve();self.assertTrue(self.rules('after'));self.save('new',2);self.approve('new')
        raw=self.store.db.execute("SELECT data FROM machine_name_rules WHERE review='new' AND source='涼'").fetchone()[0]
        rule=json.loads(raw);rule.update(id='other-form',entity_ref='different-person',local_entity='e2')
        self.store.db.execute('INSERT INTO machine_name_rules VALUES(?,?,?,?,?,?)',('new',rule['id'],'b',0,'涼',dumps(rule)))
        self.assertEqual(self.rules('after'),[])
        # Same target spelling does not prove shared identity either.
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM machine_name_rules WHERE review='new' AND source='涼'").fetchone()[0],2)
    def test_human_form_wins_and_checkpoint_preserves_identity(self):
        self.approve();rules=self.rules('after')
        terms=[{'id':'human','version':1,'kind':'人物','source':'涼','target':'小涼'}]
        view=project(terms,[self.units['after']],'translate',machine_rules=rules)
        self.assertEqual([f['target'] for f in view['name_forms']],['小涼'])
        self.store.db.execute('INSERT INTO chapter_reviews VALUES(?,2,?,?)',('copy','b',dumps(self.snapshot)))
        name_rules.clone(self.store,'r','copy')
        old=self.store.db.execute('SELECT id FROM machine_name_rules WHERE review=? ORDER BY id',('r',)).fetchall()
        new=self.store.db.execute('SELECT id FROM machine_name_rules WHERE review=? ORDER BY id',('copy',)).fetchall()
        self.assertEqual(old,new)
    def test_mixed_reveal_chunk_is_not_flattened_into_global_mapping(self):
        self.approve();rules=self.rules('after');unit=dict(self.units['after'],source_text='涼。涼。')
        rules[0]['eligible_mentions'][0]['minimum_cp']=2
        initial=project([],[unit],'translate',machine_rules=rules)
        audit=project([],[unit],'audit',machine_rules=rules)
        self.assertEqual(initial['name_forms'],[])
        self.assertEqual([m['start_cp'] for m in audit['mentions']],[2])
    def test_normalized_reveal_boundary_maps_over_format_tokens(self):
        unit={'source_text':'A[[12345678:0]]B[[12345678:1]]C','mapping':{'[[12345678:0]]':'<span>','[[12345678:1]]':'<br/>'}}
        self.assertEqual(name_rules.raw_boundary(unit,2),unit['source_text'].index('B')+1)
        self.assertEqual(name_rules.raw_boundary(unit,3),unit['source_text'].index('C'))

if __name__=='__main__':unittest.main()
