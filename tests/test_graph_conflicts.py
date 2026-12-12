import copy,unittest
from graph_conflicts import filter_graph
from book_pipeline import items

class GraphConflictTests(unittest.TestCase):
 def setUp(self):
  self.graph={'entities':[{'id':'e1','canonical_source':'レイ','target':'雷'},{'id':'e2','canonical_source':'ハル','target':'春'},{'id':'e3','canonical_source':'ユキ','target':'雪'}],
   'aliases':[{'entity_id':'e1','source':'先生','target':'老師'},{'entity_id':'e2','source':'ハル君','target':'小春'}],
   'relations':[{'subject_id':'e1','object_id':'e2','predicate':'teacher_of'},{'subject_id':'e2','object_id':'e3','predicate':'ally_of'}],'claims':[]}
 def test_only_conflicting_identity_and_dependents_are_held_with_original_ids(self):
  original=copy.deepcopy(self.graph)
  result,held=filter_graph(self.graph,items(self.graph),[],[{'kind':'人物','source':'レイ','target':'蕾'}])
  self.assertEqual([e['id'] for e in result['entities']],['e2','e3'])
  self.assertEqual([a['source'] for a in result['aliases']],['ハル君'])
  self.assertEqual(result['relations'],[self.graph['relations'][1]])
  self.assertEqual({i['id'] for i in held},{'entities:0','aliases:0','relations:0'})
  self.assertEqual(self.graph,original)
 def test_alias_conflict_does_not_remove_identity_or_unrelated_relationship(self):
  result,held=filter_graph(self.graph,items(self.graph),[],[{'kind':'人物','source':'ハル','target':'春','name_forms':[{'source':'ハル君','target':'春君'}]}])
  self.assertEqual(result['entities'],self.graph['entities']);self.assertEqual(result['relations'],self.graph['relations'])
  self.assertEqual([i['id'] for i in held],['aliases:1'])
 def test_disagreement_in_history_is_not_hidden_by_last_row(self):
  memories=[{'graph':{'entities':[{'canonical_source':'レイ','target':target}],'aliases':[]}} for target in ('蕾','雷')]
  for ordered in (memories,list(reversed(memories))):
   result,held=filter_graph(self.graph,items(self.graph),ordered,[])
   self.assertNotIn('e1',[e['id'] for e in result['entities']]);self.assertTrue(held)
  result,held=filter_graph(self.graph,items(self.graph),memories,[{'kind':'人物','source':'レイ','target':'雷'}])
  self.assertEqual(result,self.graph);self.assertEqual(held,[])
 def test_filtered_graph_preserves_claims_until_dependency_validation(self):
  graph=dict(self.graph,claims=[{'id':'c1'}])
  result,held=filter_graph(graph,items(graph),[],[{'kind':'人物','source':'レイ','target':'蕾'}])
  self.assertEqual(result['claims'],[{'id':'c1'}])
  self.assertEqual(held[0]['id'],'entities:0')
 def test_fact_dependency_filter_removes_only_affected_claims_and_relations(self):
  import fact_memory
  graph=copy.deepcopy(self.graph)
  graph['claims']=[{'id':'c1','subject':'e1','object':'レイ','certainty':'explicit'},
                   {'id':'c2','subject':'e2','object':'ハル','certainty':'explicit'},
                   {'id':'c3','subject':'e3','object':'ユキ','certainty':'explicit'},
                   {'id':'r1','subject':'e1','object':'e2','certainty':'explicit'},
                   {'id':'r2','subject':'e2','object':'e3','certainty':'explicit'}]
  from store import dumps
  facts={'entity_dependencies':{'e1':['c1'],'e2':['c2'],'e3':['c3']},'alias_claims':{'先生':'c1','ハル君':'c2'},
         'relation_claims':{dumps(['e1','teacher_of','e2']):'r1',dumps(['e2','ally_of','e3']):'r2'}}
  result,held=filter_graph(graph,items(graph),[],[{'kind':'人物','source':'レイ','target':'蕾'}])
  valid=fact_memory.restrict(result,facts,held)
  self.assertEqual(valid,{'c2','c3','r2'})
  self.assertEqual([e['id'] for e in result['entities']],['e2','e3'])
  self.assertEqual(result['relations'],[graph['relations'][1]])
