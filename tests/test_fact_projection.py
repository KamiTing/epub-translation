import copy,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
from test_entity_contract_v3 import fixture
from entity_contract_v3 import normalize
from fact_projection import project
from input_integrity import InputBlocked
from store import dumps
import stage_windows,chapter_review

class FactProjectionTests(unittest.TestCase):
    def setUp(self):
        raw,sources=fixture();self.graph,self.facts=normalize(raw,sources)
        self.entities=self.graph['entities']
        self.facts['claims'].append({'id':'unrelated','kind':'event','subject':'scene','object':'other','statement':'別處事件','certainty':'explicit','evidence_refs':['other']})
        self.facts['evidence'].append({'id':'other','unit_id':'u3','start_cp':0,'end_cp':2,'quote':'別處'})
        self.facts['summary_sentences'].append({'id':'other-summary','chapter':0,'text':'別處事件','claim_refs':['unrelated']})
    def test_alias_keeps_both_source_spans_and_identity_dependencies(self):
        before=copy.deepcopy(self.facts)
        view,entities=project(self.facts,[{'kind':'aliases','value':self.graph['aliases'][0]}],self.entities)
        self.assertEqual({c['id'] for c in view['claims']},{'c1','c2'})
        self.assertEqual({e['id'] for e in view['evidence']},{'ev1','ev2'})
        self.assertEqual(entities,self.entities)
        self.assertEqual(view['projection']['omitted_claims'],1)
        self.assertEqual(self.facts,before)
    def test_unit_check_only_gets_related_claims_with_dependency_closure(self):
        view,_=project(self.facts,[{'kind':'unit','unit_id':'u3'}],self.entities)
        self.assertEqual([c['id'] for c in view['claims']],['unrelated'])
        self.assertEqual(view['entity_dependencies'],{})
        self.assertEqual([s['id'] for s in view['summary_sentences']],['other-summary'])
        view,_=project(self.facts,[{'kind':'unit','unit_id':'u2'}],self.entities)
        self.assertEqual({c['id'] for c in view['claims']},{'c1','c2'})
    def test_missing_required_claim_evidence_or_entity_blocks(self):
        item={'kind':'aliases','value':self.graph['aliases'][0]}
        for kind in ('claims','evidence','entity'):
            facts=copy.deepcopy(self.facts);entities=self.entities
            if kind=='claims':facts['claims']=[c for c in facts['claims'] if c['id']!='c1']
            elif kind=='evidence':facts['evidence']=[e for e in facts['evidence'] if e['id']!='ev2']
            else:entities=[]
            with self.assertRaises(InputBlocked):project(facts,[item],entities)
    def test_large_independent_fact_graph_partitions_without_missing_checks(self):
        units=[{'unit_id':str(n),'source_text':'原文。'*20,'translation':'譯文。'*20,'editable_translation':'譯文。'*20,'proposed_translation':'譯文。'*20,'revision':'r'+str(n),'version':1} for n in range(16)]
        facts={'version':'facts.v3','claims':[],'evidence':[],'summary_sentences':[],'entity_dependencies':{},'alias_claims':{},'relation_claims':{},'alias_dependencies':[],'relation_dependencies':[]}
        checks=[]
        for u in units:
            key=u['unit_id'];ev={'id':'ev'+key,'unit_id':key,'start_cp':0,'end_cp':3,'quote':'原文。'}
            claim={'id':'c'+key,'kind':'event','subject':'scene','object':'event','statement':'獨立敘事。'*100,'certainty':'explicit','evidence_refs':[ev['id']]}
            facts['claims'].append(claim);facts['evidence'].append(ev)
            checks.append({'id':'claims:'+claim['id'],'kind':'claims','value':dict(claim,evidence={'unit_id':key,'quote':'原文。'})})
        snap={'check_stage':'audit','draft_chapters':[{'chapter':0,'units':units}],
            '_sources':{u['unit_id']:{'text':u['source_text'],'source_sha256':u['unit_id']} for u in units},
            'fact_context':facts,'_fact_entities':[],'check_items':checks,'terms':[],'output_contract':'逐項核對','automatic_flags':[]}
        config={'max_source_chars':5000}
        self.assertFalse(stage_windows.fits(snap,config))
        packets=stage_windows.plan(snap,config)
        self.assertGreater(len(packets),1)
        self.assertEqual([i['id'] for p in packets for i in p['check_items']],[i['id'] for i in checks])
        for packet in packets:
            self.assertTrue(stage_windows.fits(packet,config))
            self.assertLess(len(packet['fact_context']['claims']),len(facts['claims']))
            needed={e['unit_id'] for e in packet['fact_context']['evidence']}
            available={u['unit_id'] for c in packet['readonly_context'] for u in c['units']}|set(chapter_review.units(packet))
            self.assertTrue(needed<=available)

if __name__=='__main__':unittest.main()
