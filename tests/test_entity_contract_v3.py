import copy,sqlite3,sys,unittest
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
from entity_contract_v3 import normalize
import fact_memory

def fixture():
    sources={'u1':'三原涼は振り向いた。','u2':'「涼！」彼の名を呼んだ。'}
    ev=[{'id':'ev1','unit_id':'u1','start_cp':0,'end_cp':len(sources['u1']),'quote':sources['u1']},
        {'id':'ev2','unit_id':'u2','start_cp':0,'end_cp':len(sources['u2']),'quote':sources['u2']}]
    claims=[{'id':'c1','kind':'identity','subject':'e1','object':'三原涼','statement':'人物名為三原涼','certainty':'explicit','evidence_refs':['ev1']},
            {'id':'c2','kind':'same_person','subject':'e1','object':'涼','statement':'涼為同一人物的簡稱，需核對連續敘事','certainty':'contextual','evidence_refs':['ev1','ev2']}]
    value={'contract_version':'entity-relations-v3','outline':'有人呼喚涼。','chapters':[{'chapter':0,'summary':'有人呼喚涼。'}],
      'entities':[{'id':'e1','kind':'person','canonical_source':'三原涼','target':'三原涼','description':'名為三原涼的人物','evidence':{'unit_id':'u1','quote':sources['u1']},'claim_refs':['c1']}],
      'aliases':[{'entity_id':'e1','source':'涼','target':'涼','form_type':'short_name','scope':'chapter','evidence':{'unit_id':'u2','quote':sources['u2']},'identity_claim_ref':'c2'}],
      'relations':[],'patches':[],'uncertainties':[],'evidence':ev,'claims':claims,
      'summary_sentences':[{'id':'s1','chapter':0,'text':'有人呼喚涼。','claim_refs':['c2']}]}
    return value,sources

class FactContractTests(unittest.TestCase):
    def test_shared_alias_dependencies_remain_identity_scoped(self):
        from fact_refs import alias_claim
        import fact_projection,analysis_windows
        value,sources=fixture()
        sources['u3']='別の人、田中涼も涼と呼ばれる。'
        value['evidence'].append({'id':'ev3','unit_id':'u3','start_cp':0,'end_cp':len(sources['u3']),'quote':sources['u3']})
        other=copy.deepcopy(value['entities'][0]);other.update(id='e2',canonical_source='田中涼',target='田中涼',description='另一人物',claim_refs=['c3'],evidence={'unit_id':'u3','quote':sources['u3']})
        value['entities'].append(other)
        value['claims'] += [dict(value['claims'][0],id='c3',subject='e2',object='田中涼',evidence_refs=['ev3']),dict(value['claims'][1],id='c4',subject='e2',evidence_refs=['ev3'])]
        value['aliases'].append(dict(value['aliases'][0],entity_id='e2',identity_claim_ref='c4',evidence={'unit_id':'u3','quote':sources['u3']}))
        graph,facts=normalize(value,sources);graph['claims']=copy.deepcopy(facts['claims'])
        self.assertEqual(facts['alias_claims'],{})
        self.assertEqual([alias_claim(facts,a) for a in graph['aliases']],['c2','c4'])
        packet=analysis_windows.report('window',{'draft_chapters':[]},{'entity_graph':graph,'fact_graph':facts,'context':{},'candidates':[]})
        self.assertEqual([a['identity_claim_ref'] for a in packet['aliases']],['window:claim:c2','window:claim:c4'])
        self.assertEqual([a['entity_id'] for a in packet['aliases']],['window:entity:e1','window:entity:e2'])
        items=[{'kind':'aliases','value':graph['aliases'][1]}]
        projected,people=fact_projection.project(facts,items,graph['entities'])
        self.assertEqual(projected['alias_bindings'],[{'entity_id':'e2','source':'涼','claim_ref':'c4'}])
        self.assertEqual({c['id'] for c in projected['claims']},{'c3','c4'})
        held=[{'kind':'aliases','value':graph['aliases'][0]}]
        fact_memory.restrict(graph,facts,held)
        self.assertEqual([a['entity_id'] for a in graph['aliases']],['e2'])
        self.assertEqual(alias_claim({'alias_claims':{'涼':'legacy'}},{'entity_id':'e1','source':'涼'}),'legacy')
        self.assertIsNone(alias_claim(facts,{'entity_id':'missing','source':'涼'}))
        # Duplicate spelling within a single identity is still invalid.
        value['aliases'].append(copy.deepcopy(value['aliases'][0]))
        with self.assertRaises(ValueError):normalize(value,sources)
    def test_distinct_same_name_people_survive_v3_and_combined_parser(self):
        import combined_review,entity_contract_v2
        value,sources=fixture()
        other=copy.deepcopy(value['entities'][0]);other.update(id='e2',description='另一名同名人物',claim_refs=['c3'])
        value['entities'].append(other)
        claim=copy.deepcopy(value['claims'][0]);claim.update(id='c3',subject='e2',statement='另一人物也名為三原涼')
        value['claims'].append(claim)
        graph,facts=normalize(value,sources)
        self.assertEqual([e['id'] for e in graph['entities']],['e1','e2'])
        self.assertEqual(facts['entity_dependencies'],{'e1':['c1'],'e2':['c3']})
        snapshot={'_sources':{k:{'text':v} for k,v in sources.items()},'draft_chapters':[{'chapter':0,'units':[{'unit_id':k,'source_text':v,'translation':v,'editable_translation':v} for k,v in sources.items()]}]}
        result=combined_review.parse(None,snapshot,value)
        self.assertEqual(len(result['entity_graph']['entities']),2)
        legacy={k:v for k,v in graph.items() if k!='chapters'}
        self.assertIn('duplicate entity',entity_contract_v2.validate(legacy,[{'id':k,'source':v} for k,v in sources.items()],cross_alias_evidence=True))
        value['entities'][1]['id']='e1'
        with self.assertRaises(ValueError):normalize(value,sources)
    def test_combined_parser_preserves_facts_for_independent_checks(self):
        import combined_review,book_pipeline
        value,sources=fixture()
        snapshot={'_sources':{k:{'text':v} for k,v in sources.items()},'draft_chapters':[{'chapter':0,'units':[{'unit_id':k,'source_text':v,'translation':v,'editable_translation':v} for k,v in sources.items()]}]}
        result=combined_review.parse(None,snapshot,value)
        ids={i['id'] for i in book_pipeline.items(result['entity_graph'])}
        self.assertIn('claims:c1',ids);self.assertIn('claims:c2',ids)
        self.assertEqual(result['fact_graph']['summary_sentences'][0]['claim_refs'],['c2'])
    def test_cross_span_alias_is_candidate_with_separate_real_quotes(self):
        value,sources=fixture();legacy,facts=normalize(value,sources)
        self.assertEqual(legacy['aliases'][0]['target'],'涼')
        self.assertEqual(len(facts['evidence']),2)
        self.assertEqual(facts['claims'][1]['certainty'],'contextual')
        self.assertNotIn('approved',str(facts))
    def test_fabricated_quotes_and_unbacked_summary_are_rejected(self):
        value,sources=fixture()
        for change in ('quote','summary','identity'):
            bad=copy.deepcopy(value)
            if change=='quote':bad['evidence'][0]['quote']+=sources['u2']
            elif change=='summary':bad['chapters'][0]['summary']='涼自己選擇森林。'
            else:bad['claims'][1]['object']='別人'
            with self.assertRaises(ValueError):normalize(bad,sources)
    def test_malformed_reference_is_validation_error(self):
        value,sources=fixture()
        for field in ('identity_claim_ref','entity_id'):
            bad=copy.deepcopy(value);bad['aliases'][0][field]=['c2']
            with self.assertRaises(ValueError):normalize(bad,sources)
    def test_rejected_fact_deactivates_summary_and_alias_together(self):
        value,sources=fixture();graph,facts=normalize(value,sources)
        store=SimpleNamespace(db=sqlite3.connect(':memory:'))
        fact_memory.save(store,'r','b',facts)
        fact_memory.activate(store,'r',{'c1','c2'})
        self.assertEqual(len(fact_memory.active(store,'r')['summary_sentences']),1)
        fact_memory.reject(store,'r',{'c2'})
        self.assertEqual(fact_memory.active(store,'r')['summary_sentences'],[])
        fact_memory.activate(store,'r',{'c1','c2'})
        fact_memory.reject(store,'r',{'c1'})
        self.assertEqual(fact_memory.active(store,'r')['summary_sentences'],[])
        self.assertEqual(fact_memory.active(store,'r')['claims'],[])
        graph['claims']=[facts['claims'][0]]
        fact_memory.restrict(graph,facts)
        self.assertEqual(graph['aliases'],[]);self.assertEqual(len(graph['entities']),1)
        store.db.close()
    def test_rejected_description_cannot_survive_as_approved_summary_claim(self):
        value,sources=fixture();graph,facts=normalize(value,sources)
        graph['claims']=facts['claims']
        held=[{'kind':'entities','value':graph['entities'][0]}]
        valid=fact_memory.restrict(graph,facts,held)
        self.assertNotIn('c1',valid)
        self.assertNotIn('c2',valid)
        self.assertEqual(graph['entities'],[])

    def test_saved_graph_is_filtered_after_later_fact_rejection(self):
        value,sources=fixture();graph,facts=normalize(value,sources)
        graph['claims']=copy.deepcopy(facts['claims'])
        store=SimpleNamespace(db=sqlite3.connect(':memory:'))
        fact_memory.save(store,'r','b',facts);fact_memory.activate(store,'r',{'c1','c2'})
        fact_memory.reject(store,'r',{'c2'})
        projected=fact_memory.project_graph(store,'r',graph)
        self.assertEqual(projected['aliases'],[])
        self.assertEqual([c['id'] for c in projected['claims']],['c1'])
        self.assertEqual(len(projected['entities']),1)
        self.assertEqual(len(graph['aliases']),1) # Historical result stays intact.
        fact_memory.reject(store,'r',{'c1'})
        self.assertEqual(fact_memory.project_graph(store,'r',graph)['entities'],[])
        store.db.close()

if __name__=='__main__':unittest.main()
