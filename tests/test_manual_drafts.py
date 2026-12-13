from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
import drafts
from store import Store,Conflict
from test_segmentation import fixture


class DraftTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)
        self.store=Store(self.path)
        self.addCleanup(lambda:self.store.db.close())
        self.book=self.store.import_book(fixture(),'ja','source')
        self.unit=self.store.units(self.book)['items'][0]['id']

    def restart(self):
        self.store.db.close()
        self.store=Store(self.path)

    def save(self,text='初稿',version=0,base=0,**more):
        return drafts.save(self.store,self.unit,dict(version=version,data=dict(text=text,version=base),**more))

    def test_each_failure_rolls_back_including_cleanup_and_event(self):
        self.save()
        for event in ('INSERT ON revisions','UPDATE OF selected ON units','INSERT ON events',
                      'UPDATE ON draft_watermarks','DELETE ON workspace_drafts'):
            with self.subTest(event=event):
                self.store.db.execute("CREATE TEMP TRIGGER fail AFTER "+event+" BEGIN SELECT RAISE(ABORT,'fault'); END")
                with self.assertRaisesRegex(sqlite3.IntegrityError,'fault'):
                    self.store.edit(self.unit,'初稿',0)
                self.restart()
                self.assertEqual(self.store.revisions(self.unit),[])
                u=self.store.unit(self.unit)
                self.assertEqual((u['selected'],u['locked'],u['version']),(None,0,0))
                self.assertEqual(drafts.get(self.store,self.unit)['version'],1)
                self.assertEqual(drafts.get(self.store,self.unit)['data']['text'],'初稿')
                self.assertFalse(self.store.rows("SELECT * FROM events WHERE type='candidate.saved'"))
        with patch.object(drafts,'clear_saved',side_effect=RuntimeError('halt')),self.assertRaises(RuntimeError):
            self.store.edit(self.unit,'初稿',0)
        self.restart()
        self.assertEqual(self.store.revisions(self.unit),[])

    def test_watermark_survives_restart_discard_selection_and_old_identical_post(self):
        self.save()
        self.store.edit(self.unit,'初稿',0,draft_version=1)
        self.restart()
        self.assertEqual(drafts.get(self.store,self.unit)['version'],2)
        self.assertTrue(self.save()['already_saved'])
        self.assertIsNone(drafts.get(self.store,self.unit)['data'])
        self.assertFalse(drafts.copies(self.store,self.book))
        self.save('下次',2,1)
        drafts.discard(self.store,self.unit,dict(version=3))
        self.restart()
        self.assertEqual(drafts.get(self.store,self.unit)['version'],4)
        self.assertIn('recovery',self.save('延遲',2,1))
        uid=self.store.revision(self.store.unit(self.unit),'模型稿','模型')
        self.store.select(self.unit,uid,1,True)
        self.assertEqual(drafts.get(self.store,self.unit)['version'],5)
        self.assertIn('recovery',self.save('取得新代次但使用舊選稿',5,1))
        self.assertIsNone(drafts.get(self.store,self.unit)['data'])
        self.assertEqual(len(drafts.copies(self.store,self.book)),2)

    def test_second_window_distinct_copy_does_not_replace_active_or_selected(self):
        other=Store(self.path)
        self.addCleanup(other.db.close)
        seen=drafts.get(other,self.unit)
        self.save()
        other_save=drafts.save(other,self.unit,dict(version=seen['version'],data=dict(text='另一稿',version=seen['base'])))
        copy=other_save['recovery']
        self.assertEqual(drafts.get(self.store,self.unit)['data']['text'],'初稿')
        with self.assertRaises(Conflict):
            other.edit(self.unit,'另一稿',0,draft_version=0)
        self.store.edit(self.unit,'初稿',0,draft_version=1)
        self.restart()
        self.assertEqual(drafts.comparison(self.store,self.unit,copy['id'])['copy']['text'],'另一稿')
        updated=self.save('另一稿改',1,0,recovery=copy)['recovery']
        with self.assertRaises(Conflict):
            self.store.edit(self.unit,'另一稿',1,recovery=copy)
        self.assertEqual(len(self.store.revisions(self.unit)),1)
        self.store.edit(self.unit,'另一稿改',1,draft_version=2,recovery=updated)
        self.assertEqual(drafts.copies(self.store,self.book),[])
        u=self.store.unit(self.unit)
        self.assertEqual((u['locked'],u['version']),(1,2))

    def test_fresh_writer_does_not_destroy_previous_selection_draft(self):
        self.save('上次沒寫完的文字')
        self.store.edit(self.unit,'已選定的人工稿',0)
        mark=drafts.get(self.store,self.unit)
        new=self.save('繼續修改中',mark['version'],mark['base'])
        saved=new['archived_copy']
        self.restart()
        self.assertEqual(drafts.get(self.store,self.unit)['data']['text'],'繼續修改中')
        self.assertEqual(drafts.comparison(self.store,self.unit,saved['id'])['copy']['text'],'上次沒寫完的文字')
        self.assertEqual(self.store.revisions(self.unit)[0]['text'],'已選定的人工稿')

    def test_upgrade_pre_journal_database_backs_up_before_protecting_returned_requests(self):
        key=self.store.edit(self.unit,'人工鎖定',0)
        with self.store.db:
            db=self.store.db
            db.execute('UPDATE library_migrations SET version=3')
            for name in ('dispatch_context','dispatch_answers','dispatch_decisions','dispatch_access',
                         'draft_copies','draft_watermarks'):
                db.execute('DROP TABLE '+name)
            db.execute("""INSERT INTO jobs(id,book,config,state,total,created)
                          VALUES('old',?,'{}','running',1,0)""",(self.book,))
            db.execute("INSERT INTO requests VALUES('r','old',0,?,'{}',NULL)",(self.unit,))
            db.execute("INSERT INTO request_dispatches VALUES('a','r','returned',0,0)")
        self.restart()
        self.restart()
        backups=list((self.path/'backups').glob('before-reliability-*.sqlite'))
        self.assertEqual(len(backups),1)
        db=self.store.db
        self.assertEqual(db.execute('SELECT max(version) FROM library_migrations').fetchone()[0],__import__('migrations').SCHEMA)
        self.assertEqual(db.execute('SELECT state FROM request_dispatches').fetchone()[0],'started')
        self.assertEqual(self.store.unit(self.unit)['selected'],key)
        source=sqlite3.connect(backups[0])
        try:
            self.assertEqual(source.execute('SELECT max(version) FROM library_migrations').fetchone()[0],3)
            self.assertEqual(source.execute('SELECT selected,locked FROM units WHERE id=?',(self.unit,)).fetchone(),(key,1))
            self.assertEqual(source.execute('SELECT state FROM request_dispatches').fetchone()[0],'returned')
        finally:
            source.close()

    def test_nested_owner_and_legacy_identical_draft(self):
        self.save()
        with self.assertRaises(RuntimeError),self.store.atomic_write():
            self.store.edit(self.unit,'初稿',0)
            raise RuntimeError('outer failed')
        self.restart()
        self.assertEqual(len(self.store.revisions(self.unit)),0)
        # Simulate a previous build in which the selected text and draft coexisted.
        self.store.revision(self.store.unit(self.unit),'初稿','人工',select=True)
        self.restart()
        self.assertTrue(drafts.list_book(self.store,self.book)[0]['matches'])
        self.assertEqual(drafts.copies(self.store,self.book)[0]['id'],'active')
        drafts.discard(self.store,self.unit,{'version':1})
        self.assertFalse(drafts.copies(self.store,self.book))
        self.assertEqual(len(self.store.revisions(self.unit)),1)
