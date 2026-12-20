"""0.32.1-E: two independent SQLite connections and per-item rollback."""
import json
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from test_core import make_epub
import drafts
from store import Store, Conflict


class BatchRename(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.a=Store(tmp.name)
        self.addCleanup(self.a.db.close)
        self.bid=self.a.import_book(make_epub(),'zh-Hans','source')
        self.b=Store(tmp.name)
        self.addCleanup(self.b.db.close)
        self.b.db.execute('PRAGMA busy_timeout=10')
        self.keys=[u['id'] for u in self.a.units(self.bid)['items'][1:3]]
        self.first,self.second=self.keys
        self.base=[self.a.revision(self.a.unit(k),'小春看著星星。','機器',select=True,expected=0) for k in self.keys]
        self.cid=self.a.preview_change(self.bid,'小春','春人')['id']

    def record(self):
        row=self.b.db.execute('SELECT state,result FROM changes WHERE id=?',(self.cid,)).fetchone()
        return row['state'],json.loads(row['result'])

    def test_other_window_edited_before_apply(self):
        newer=self.b.edit(self.first,'另一個視窗的新稿。',1)
        result=self.a.apply_change(self.cid,self.keys)
        self.assertEqual([r['status'] for r in result],['conflict','applied'])
        self.assertEqual(self.record(),('applied',result))
        self.assertEqual(self.b.unit(self.first)['selected'],newer)
        self.assertEqual(len(self.b.revisions(self.first)),2)
        self.assertEqual(self.b.unit(self.second)['selected'],result[1]['result'])
        self.assertEqual(self.b.unit(self.second)['version'],result[1]['result_version'])
        self.assertEqual(self.b.revisions(self.second)[0]['text'],'春人看著星星。')
        with self.assertRaises(Conflict):
            self.b.apply_change(self.cid,self.keys)
        undone=self.b.undo_change(self.cid)
        self.assertEqual([r['status'] for r in undone],['conflict','reverted'])
        self.assertEqual(self.a.unit(self.second)['selected'],self.base[1])
        self.assertEqual(self.a.unit(self.first)['selected'],newer)

    def test_other_writer_cannot_enter_after_validation(self):
        unit=self.a.unit
        attempts=[]
        def interleaved(key):
            value=unit(key)
            if key==self.first and not attempts:
                with self.assertRaisesRegex(sqlite3.OperationalError,'locked'):
                    self.b.edit(key,'競爭寫入。',1)
                attempts.append(key)
            return value
        with patch.object(self.a,'unit',interleaved):
            result=self.a.apply_change(self.cid,[self.first])
        self.assertEqual(attempts,[self.first])
        with self.assertRaises(Conflict):
            self.b.edit(self.first,'舊版重試。',1)
        self.assertEqual(self.record(),('applied',result))
        self.assertEqual(self.b.unit(self.first)['selected'],result[0]['result'])
        self.assertEqual(len(self.b.revisions(self.first)),2)

    def test_ignored_update_rolls_back_only_its_revision(self):
        self.a.db.execute("""CREATE TEMP TRIGGER ignore_selection BEFORE UPDATE OF selected ON units
            WHEN OLD.id='%s' BEGIN SELECT RAISE(IGNORE); END""" % self.first)
        result=self.a.apply_change(self.cid,self.keys)
        self.assertEqual([r['status'] for r in result],['conflict','applied'])
        self.assertEqual([len(self.b.revisions(k)) for k in self.keys],[1,2])
        self.assertEqual(self.record(),('applied',result))

    def test_record_failure_rolls_back_entire_batch(self):
        self.a.db.execute("""CREATE TEMP TRIGGER ignore_result BEFORE UPDATE ON changes
            BEGIN SELECT RAISE(IGNORE); END""")
        with self.assertRaises(Conflict):
            self.a.apply_change(self.cid,self.keys)
        self.assertEqual(self.record(),('preview',[]))
        self.assertEqual([len(self.b.revisions(k)) for k in self.keys],[1,1])
        self.assertEqual([self.b.unit(k)['selected'] for k in self.keys],self.base)

    def test_draft_and_original_selection_are_both_checked(self):
        drafts.save(self.b,self.first,dict(version=drafts.get(self.b,self.first)['version'],data=dict(text='尚未保存。',version=1)))
        with self.b.atomic_write():
            self.b.db.execute('UPDATE units SET selected=NULL WHERE id=?',(self.second,))
        result=self.a.apply_change(self.cid,self.keys)
        self.assertEqual([r['status'] for r in result],['conflict','conflict'])
        self.assertEqual(self.record(),('conflict',result))
        self.assertEqual([len(self.b.revisions(k)) for k in self.keys],[1,1])
        self.assertEqual(drafts.get(self.a,self.first)['data']['text'],'尚未保存。')
        with self.assertRaises(Conflict):
            self.b.undo_change(self.cid)

    def test_draft_after_apply_blocks_undo(self):
        result=self.a.apply_change(self.cid,[self.first])
        drafts.save(self.b,self.first,dict(version=drafts.get(self.b,self.first)['version'],data=dict(text='後來編輯。',version=2)))
        self.assertEqual(self.a.undo_change(self.cid)[0]['status'],'conflict')
        self.assertEqual(self.b.unit(self.first)['selected'],result[0]['result'])

    def test_reject_unknown_selection(self):
        with self.assertRaises(ValueError):
            self.a.apply_change(self.cid,self.keys+['unknown'])
        self.assertEqual(self.record(),('preview',[]))
