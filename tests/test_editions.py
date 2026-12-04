import pathlib,sys,tempfile,unittest,json
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parent.parent/'core'))
from store import Store,Conflict
import editions
from understanding_fixture import fixture

class EditionTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.s=Store(self.tmp.name);self.bid=self.s.import_book(fixture(),'ja','source');self.options={'request_key':'test-export-001','draft':True}
 def tearDown(self):self.s.db.close();self.tmp.cleanup()
 def test_independent_snapshot_and_idempotent_retry(self):
  e=editions.create(self.s,self.bid,self.options);before=editions.file_bytes(self.s,e['id']);chapter=e['chapters'][0]['id'];page=editions.read(self.s,e['id'],chapter)
  u=self.s.units(self.bid)['items'][0];self.s.edit(u['id'],'人工修改'+u['source_text'],u['version'])
  self.assertEqual(editions.create(self.s,self.bid,self.options)['id'],e['id'])
  self.assertEqual(editions.file_bytes(self.s,e['id']),before);self.assertEqual(editions.read(self.s,e['id'],chapter),page)
  self.assertNotIn(e['id'],[b['id'] for b in self.s.books()])
  with self.assertRaises(ValueError):self.s.unit(page['items'][0]['id'])
  second=editions.create(self.s,self.bid,dict(self.options,request_key='test-export-002'));self.assertNotEqual(second['id'],e['id'])
 def test_failure_retry_uses_frozen_bytes(self):
  with patch.object(editions.os,'replace',side_effect=OSError('測試中斷')):
   with self.assertRaises(OSError):editions.create(self.s,self.bid,self.options)
  r=editions.list_editions(self.s)[0];self.assertEqual(r['state'],'failed');frozen=self.s.db.execute('select data from edition_payloads').fetchone()[0]
  u=self.s.units(self.bid)['items'][0];self.s.edit(u['id'],'新稿'+u['source_text'],u['version'])
  self.s.db.close();self.s=Store(self.tmp.name)
  e=editions.create(self.s,self.bid,self.options);self.assertEqual(editions.file_bytes(self.s,e['id']),frozen)
 def test_conflicting_intent_and_missing_formal_draft(self):
  with self.assertRaises(ValueError):editions.create(self.s,self.bid,dict(self.options,draft=False))
  editions.create(self.s,self.bid,self.options)
  with self.assertRaises(Conflict):editions.create(self.s,self.bid,dict(self.options,title='不同版本'))
 def test_reading_preferences_never_modify_edition(self):
  e=editions.create(self.s,self.bid,self.options);original=editions.file_bytes(self.s,e['id'])
  r=editions.reading_state(self.s,e['id'],{'version':0,'data':{'size':24,'people':True}});self.assertEqual(r['version'],1)
  with self.assertRaises(Conflict):editions.reading_state(self.s,e['id'],{'version':0,'data':{}})
  self.assertEqual(editions.file_bytes(self.s,e['id']),original)
 def test_missing_file_and_foreign_anchor_fail_closed(self):
  e=editions.create(self.s,self.bid,self.options)
  with self.assertRaises(ValueError):editions.read(self.s,e['id'],anchor='foreign')
  editions.path(self.s,e['id']).unlink()
  with self.assertRaises(ValueError):editions.read(self.s,e['id'])
 def test_changed_file_is_not_silently_served_from_index(self):
  e=editions.create(self.s,self.bid,self.options);editions.read(self.s,e['id'])
  editions.path(self.s,e['id']).write_bytes(b'externally changed')
  with self.assertRaisesRegex(ValueError,'已被修改'):editions.read(self.s,e['id'])

 def test_quality_and_number_are_frozen(self):
  first=editions.create(self.s,self.bid,self.options);self.assertEqual(first['edition_number'],1);self.assertTrue(first['source_exists'])
  quality=first['quality'];u=self.s.units(self.bid)['items'][0];self.s.edit(u['id'],'人工修改'+u['source_text'],u['version'])
  self.assertEqual(editions.get(self.s,first['id'])['quality'],quality)
  second=editions.create(self.s,self.bid,dict(self.options,request_key='another-edition'));self.assertEqual(second['edition_number'],2);self.assertNotEqual(first['title'],second['title'])

 def test_export_preview_changes_require_new_confirmation(self):
  import drafts
  before=editions.preview(self.s,self.bid);u=self.s.units(self.bid)['items'][0]
  drafts.save(self.s,u['id'],{'version':0,'data':{'text':'未保存稿','version':u['version']}})
  with self.assertRaises(Conflict):editions.create(self.s,self.bid,dict(self.options,preview_revision=before['revision']))
  current=editions.preview(self.s,self.bid);self.assertEqual(len(current['drafts']),1)
  with self.assertRaises(ValueError):editions.create(self.s,self.bid,dict(self.options,preview_revision=current['revision']))
  e=editions.create(self.s,self.bid,dict(self.options,preview_revision=current['revision'],acknowledge_saved=True))
  self.assertEqual(e['state'],'ready');self.assertIsNotNone(drafts.get(self.s,u['id'])['data'])

 def test_bookmarks_are_edition_scoped_and_legacy_preferences_upgrade(self):
  one=editions.create(self.s,self.bid,self.options);two=editions.create(self.s,self.bid,dict(self.options,request_key='second-reading-copy'))
  mark={'id':'bookmark1','title':'書籤','position':{'chapter':0,'offset':0},'created':123456}
  editions.reading_state(self.s,one['id'],{'version':0,'data':{'prefs':{'bookmarks':[mark],'size':24}}})
  self.assertEqual(editions.reading_state(self.s,two['id'])['data'],{})
  self.s.db.execute('INSERT INTO edition_reading VALUES(?,?,?)',(two['id'],json.dumps({'size':28,'people':True}),1));self.s.db.commit()
  self.assertEqual(editions.reading_state(self.s,two['id'])['data'],{'prefs':{'size':28,'people':True}})
  with self.assertRaises(ValueError):editions.reading_state(self.s,one['id'],{'version':1,'data':{'prefs':{'bookmarks':[dict(mark,position={'url':'https://example.com'})]}}})
