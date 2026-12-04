import pathlib,sys,tempfile,unittest,sqlite3
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parent.parent/'core'))
from store import Store,Conflict
from understanding_fixture import fixture
import drafts

class PersistenceTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.store=Store(self.tmp.name);self.bid=self.store.import_book(fixture(),'ja','source');self.u=self.store.units(self.bid)['items'][0]
 def tearDown(self):self.store.db.close();self.tmp.cleanup()
 def data(self,text):return {'text':text,'version':self.u['version'],'bookId':self.bid,'unitId':self.u['id'],'sourceHash':self.u['source_sha256']}
 def test_draft_survives_restart_and_never_selects_revision(self):
  d=self.data('人工草稿');drafts.save(self.store,self.u['id'],{'version':0,'data':d});self.store.db.close();self.store=Store(self.tmp.name)
  self.assertEqual(drafts.get(self.store,self.u['id'])['data'],d);self.assertIsNone(self.store.unit(self.u['id'])['selected'])
  with self.assertRaises(Conflict):drafts.save(self.store,self.u['id'],{'version':0,'data':d})
 def test_saving_revision_clears_only_matching_draft(self):
  drafts.save(self.store,self.u['id'],{'version':0,'data':self.data('新輸入')})
  self.store.edit(self.u['id'],'先前輸入',self.u['version']);self.assertEqual(drafts.get(self.store,self.u['id'])['data']['text'],'新輸入')
  self.store.edit(self.u['id'],'新輸入',self.store.unit(self.u['id'])['version']);self.assertIsNone(drafts.get(self.store,self.u['id'])['data'])
 def test_upgrade_backups_keep_book_ids_and_selected_revision(self):
  rid=self.store.edit(self.u['id'],'已保存內容',self.u['version'])
  self.store.db.execute('DROP TABLE library_migrations');self.store.db.commit();self.store.db.close();self.store=Store(self.tmp.name)
  row=self.store.db.execute('SELECT * FROM library_migrations').fetchone();backup=pathlib.Path(row['backup']);self.assertTrue(backup.is_file())
  connection=sqlite3.connect(backup)
  try:self.assertEqual(connection.execute('SELECT selected FROM units WHERE id=?',(self.u['id'],)).fetchone()[0],rid)
  finally:connection.close()
  self.assertEqual(self.store.unit(self.u['id'])['selected'],rid);self.store.db.close();self.store=Store(self.tmp.name)
  self.assertEqual(len(list(backup.parent.glob('before-hierarchy-*.sqlite'))),1)
 def test_foreign_and_unexpected_fields_rejected(self):
  with self.assertRaises(ValueError):drafts.save(self.store,self.u['id'],{'version':0,'data':dict(self.data('x'),bookId='foreign')})
  with self.assertRaises(ValueError):drafts.save(self.store,self.u['id'],{'version':0,'data':dict(self.data('x'),api_key='secret')})
 def test_candidate_selection_cannot_discard_pending_draft(self):
  candidate=self.store.revision(self.u,'候選文字','模型')
  drafts.save(self.store,self.u['id'],{'version':0,'data':self.data('尚未保存的人工文字')})
  with self.assertRaises(Conflict):self.store.select(self.u['id'],candidate,self.u['version'],True)
  self.assertIsNone(self.store.unit(self.u['id'])['selected'])
  self.assertEqual(drafts.get(self.store,self.u['id'])['data']['text'],'尚未保存的人工文字')
  self.store.edit(self.u['id'],'尚未保存的人工文字',self.u['version'])
  self.store.select(self.u['id'],candidate,self.store.unit(self.u['id'])['version'],True)
  self.assertEqual(len(self.store.revisions(self.u['id'])),2)
