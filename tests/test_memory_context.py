import json,sqlite3,unittest
from types import SimpleNamespace
from store import dumps
from book_pipeline import memory
from memory_context import select,relevant_view

def record(chapter,name='レイ',padding=''):
 return {'chapter':chapter,'graph':{'entities':[{'id':'e1','canonical_source':name,'target':'雷','description':padding}],'aliases':[],'relations':[]},'status':'合成測試'}

class MemoryContextTests(unittest.TestCase):
 def test_large_chapter_projects_related_alias_with_complete_identity_evidence(self):
  from test_entity_contract_v3 import fixture
  from entity_contract_v3 import normalize
  import fact_memory,copy
  value,sources=fixture();sources['u3']='千夜は眠った。'
  value['evidence'].append({'id':'ev3','unit_id':'u3','start_cp':0,'end_cp':len(sources['u3']),'quote':sources['u3']})
  value['claims'].append({'id':'c3','kind':'identity','subject':'e2','object':'千夜','statement':'人物名為千夜','certainty':'explicit','evidence_refs':['ev3']})
  value['entities'].append({'id':'e2','kind':'person','canonical_source':'千夜','target':'千夜','description':'字'*5000,'claim_refs':['c3'],'evidence':{'unit_id':'u3','quote':sources['u3']}})
  graph,facts=normalize(value,sources);graph['claims']=copy.deepcopy(facts['claims'])
  db=sqlite3.connect(':memory:');store=SimpleNamespace(db=db)
  try:
   fact_memory.save(store,'r','b',facts);fact_memory.activate(store,'r',{'c1','c2','c3'})
   item={'review_id':'r','chapter':0,'graph':graph,'facts':fact_memory.active(store,'r'),'status':'測試'}
   original=copy.deepcopy(item)
   self.assertGreater(len(dumps([item]).encode('utf8')),12000)
   view=relevant_view(store,item,'涼は歩いた。')
   self.assertEqual([e['id'] for e in view['graph']['entities']],['e1'])
   self.assertEqual({c['id'] for c in view['facts']['claims']},{'c1','c2'})
   self.assertEqual({e['id'] for e in view['facts']['evidence']},{'ev1','ev2'})
   self.assertEqual(view['graph']['aliases'][0]['source'],'涼')
   selected,coverage=select([view],'涼は歩いた。')
   self.assertEqual(len(selected),1);self.assertEqual(coverage['omitted_chapters'],0)
   self.assertEqual(item,original)
   # Required proof must block an invalid projection, never be silently dropped.
   from input_integrity import InputBlocked
   item['facts']['evidence']=[e for e in item['facts']['evidence'] if e['id']!='ev1']
   with self.assertRaises(InputBlocked):relevant_view(store,item,'涼は歩いた。')
  finally:db.close()
 def test_coverage_is_part_of_immutable_render_context(self):
  from review_context import build_context
  chosen,coverage=select([record(0)],'レイ',100)
  rendered=build_context({'draft_chapters':[],'machine_reviewed_context':chosen,'machine_context_coverage':coverage})
  blocks={tuple(b['path']):b['payload'] for b in rendered['blocks']}
  self.assertEqual(blocks[('machine_context_coverage',)],coverage)
  self.assertEqual(coverage['omitted_chapters'],1)
 def test_selection_is_byte_bounded_and_explicitly_partial(self):
  memories=[record(0,padding='字'*10000),record(1,'別人'),record(2,'春人')]
  chosen,coverage=select(memories,'春人は歩いた。',500)
  self.assertEqual(chosen[0]['chapter'],2)
  self.assertLessEqual(len(dumps(chosen).encode('utf-8')),500)
  self.assertEqual(coverage['oversized_chapters'],1)
  self.assertEqual(coverage['omitted_chapters'],len(memories)-len(chosen))
  self.assertEqual(memories[0]['graph']['entities'][0]['description'],'字'*10000)
 def test_internal_memory_has_no_model_size_cutoff_and_latest_empty_wins(self):
  db=sqlite3.connect(':memory:');db.row_factory=sqlite3.Row
  db.executescript('CREATE TABLE pipeline_memory(run TEXT,chapter INTEGER,book TEXT,data TEXT,basis TEXT);CREATE TABLE pipeline_chapters(run TEXT,chapter INTEGER,review TEXT);')
  base={'id':'u','selected':'r','version':1,'source_sha256':'h'}
  store=SimpleNamespace(db=db,unit=lambda _:dict(base),rows=lambda sql,args:[dict(r) for r in db.execute(sql,args)])
  try:
   for chapter in range(12):
    db.execute('INSERT INTO pipeline_memory VALUES(?,?,?,?,?)',(str(chapter),chapter,'b',dumps(record(chapter,padding='字'*13000 if chapter==11 else '')['graph']),dumps([base])))
   rows=memory(store,'b')
   self.assertEqual(len(rows),12);self.assertEqual(rows[0]['chapter'],11)
   empty={'entities':[],'aliases':[],'relations':[]}
   db.execute('INSERT INTO pipeline_memory VALUES(?,?,?,?,?)',('new',11,'b',dumps(empty),dumps([base])))
   rows=memory(store,'b');self.assertEqual(len(rows),12);self.assertEqual(rows[0]['graph'],empty)
   # A stale newest memory cannot resurrect an older approval for that chapter.
   db.execute('INSERT INTO pipeline_memory VALUES(?,?,?,?,?)',('stale',11,'b',dumps(empty),dumps([dict(base,version=99)])))
   self.assertEqual({m['chapter'] for m in memory(store,'b')},set(range(11)))
  finally:db.close()
