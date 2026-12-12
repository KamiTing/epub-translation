import json,sqlite3,unittest
from types import SimpleNamespace
from unittest.mock import patch
import memory_pages
import threading
from evidence_paging import envelope_bytes
from input_integrity import InputBlocked
from store import Conflict

class MemoryPageTests(unittest.TestCase):
 def setUp(self):
  self.store=SimpleNamespace(db=sqlite3.connect(':memory:'))
  self.memories=[{'chapter':0,'graph':{'entities':[{'canonical_source':'涼','description':'證據文字'*2000}]},'facts':{}}]
  self.snap={'_book':'b','_memory_catalog':memory_pages.pin(self.store,'b',self.memories)}
  self.mock=patch('book_pipeline.memory',return_value=self.memories);self.mock.start()
 def tearDown(self):self.mock.stop();self.store.db.close()
 def test_catalog_reuses_unchanged_chapter_and_reads_old_manifest(self):
  other={'chapter':1,'graph':{'entities':[]}}
  new=memory_pages.pin(self.store,'b',self.memories+[other])
  self.assertEqual(self.store.db.execute('SELECT count(*) FROM memory_chapter_versions').fetchone()[0],2)
  self.assertEqual(memory_pages.catalog(self.store,dict(_book='b',_memory_catalog=new))[1],self.memories+[other])
  self.store.db.execute('INSERT INTO memory_catalogs VALUES(?,?,?)',('legacy','b',json.dumps(self.memories)))
  self.assertEqual(memory_pages.catalog(self.store,dict(_book='b',_memory_catalog={'id':'legacy'}))[1],self.memories)
 def test_pages_are_complete_bounded_and_request_scoped(self):
  first=memory_pages.read(self.store,'r',self.snap,'涼',0)
  self.assertLessEqual(envelope_bytes(first),6144)
  with self.assertRaises(InputBlocked):memory_pages.require_complete(self.store,'r',self.snap)
  memory_pages.require_complete(self.store,'other',self.snap)
  chunks=[first['json_text']];page=first
  while page['next_offset'] is not None:
   page=memory_pages.read(self.store,'r',self.snap,'涼',page['next_offset']);chunks.append(page['json_text'])
   self.assertLessEqual(envelope_bytes(page),6144)
  self.assertEqual(json.loads(''.join(chunks))['matches'],self.memories)
  memory_pages.require_complete(self.store,'r',self.snap)
  with patch('book_pipeline.memory',return_value=[]):
   with self.assertRaises(Conflict):memory_pages.require_complete(self.store,'r',self.snap)
 def test_book_scope_and_missing_catalog_are_rejected(self):
  with self.assertRaises(ValueError):memory_pages.read(self.store,'r',dict(self.snap,_book='other'),'涼')
  with self.assertRaises(ValueError):memory_pages.read(self.store,'r',{'_book':'b'},'涼')
 def test_middle_only_read_does_not_count_as_complete(self):
  memory_pages.read(self.store,'r',self.snap,'涼',100)
  with self.assertRaises(InputBlocked):memory_pages.require_complete(self.store,'r',self.snap)
 def test_compatible_api_can_request_background_before_final_result(self):
  import review_provider
  replies=[{'need_memory':{'query':'涼','offset':0}},{'overview':'已讀背景'}]
  seen=[]
  def model(*args,**kwargs):
   seen.append(args[2]);return {'choices':[{'message':{'content':json.dumps(replies.pop(0),ensure_ascii=False)}}]}
  access=[]
  def lookup(kind,value):
   access.append((kind,value));return {'json_text':'{"matches":[]}','next_offset':None}
  snap={'draft_chapters':[],'max_lookup_calls':3,'output_contract':'合成測試'}
  with patch.object(review_provider,'api_call',side_effect=model):
   result=review_provider.review_api({'backend':'chat','model':'test'},snap,lookup,lambda _:None,threading.Event())
  self.assertEqual(json.loads(result),{'overview':'已讀背景'})
  self.assertEqual(access,[('memory',{'query':'涼','offset':0})])
  self.assertIn('固定工作記憶',seen[1]['messages'][-1]['content'])
