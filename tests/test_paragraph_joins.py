"""Reader-only paragraph layout in synthetic, disposable libraries."""
import tempfile
import unittest
from unittest.mock import patch

from test_segmentation import legacy_import
from test_source_coverage import book
from store import Conflict, Store, uid
import hierarchy
import paragraph_joins as joins


class ParagraphJoins(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(folder.name)
        self.addCleanup(lambda: self.store.db.close())

    def load(self, markup='<p>第一行。</p><p>第二行。</p><p>第三行。</p>', mode='source', skip=()):
        raw = book(markup)
        self.bid = (legacy_import(self.store, raw) if mode == 'legacy' else
                    self.store.import_book(raw,'ja',mode))
        self.select_work(skip)

    def select_work(self, skip=()):
        for n,u in enumerate(self.store.units(self.bid,0)['items']):
            if n not in skip:
                self.store.edit(u['id'],u['source_text'],u['version'])
        _,units,blocks = hierarchy.blocks(self.store,self.bid,0)
        self.blocks = [b.block for _,b in blocks]
        self.rows = [dict(id=pid,selected=b.revision,version=units[b.unit]['version']) for pid,b in blocks]

    def request(self, action='join', rows=None):
        token = joins.decorate(self.store,self.bid,0,[],[])
        return dict(action=action,chapter=0,joins_revision=token,command_id=uid(),
                    paragraphs=self.rows if rows is None else rows)

    def change(self, body):
        return joins.change(self.store,self.bid,body)

    def work(self):
        return [list(map(tuple,self.store.db.execute('SELECT * FROM '+table+' ORDER BY rowid')))
                for table in ('units','revisions','human_decisions','workspace_drafts','draft_watermarks')]

    def test_join_three_across_units_reopen_replay_partial_split_and_stale_revision(self):
        self.load()
        work = self.work()
        cmd = self.request()
        saved = self.change(cmd)
        self.assertEqual(saved['changed'],2)
        self.assertEqual(saved['paragraphs'],[p['id'] for p in self.rows])
        self.store.db.close()
        self.store = Store(self.store.path)
        self.assertTrue(self.change(cmd)['replayed'])
        self.assertRaises(Conflict,self.change,dict(cmd,action='split'))
        self.assertRaises(Conflict,self.change,dict(cmd,command_id=uid()))
        self.assertEqual(joins.pairs(self.store,self.bid,{1}),[])
        a,b,c = self.blocks
        self.assertEqual(joins.pairs(self.store,self.bid),sorted([(0,a,b),(0,b,c)]))
        for row,status in zip(self.rows,[(False,True),(True,True),(True,False)]):
            item = dict(row)
            token = joins.decorate(self.store,self.bid,0,[item],[])
            self.assertEqual(token,saved['joins_revision'])
            self.assertEqual((item['join_previous'],item['join_next']),status)
        self.assertEqual(self.change(self.request('split',self.rows[1:]))['changed'],1)
        self.assertEqual(joins.pairs(self.store,self.bid),[(0,a,b)])
        self.assertEqual(self.change(self.request('split'))['changed'],1)
        self.assertEqual(joins.pairs(self.store,self.bid),[])
        self.assertRaises(Conflict,self.change,dict(cmd,command_id=uid()))
        self.assertEqual(self.work(),work)

    def test_same_unit_and_legacy_ids(self):
        for mode in ('context','legacy'):
            with self.subTest(mode=mode):
                self.load(mode=mode)
                self.assertEqual(self.change(self.request())['changed'],2)
                self.assertEqual(self.change(self.request())['changed'],0)
                self.assertEqual(self.change(self.request('split'))['changed'],2)

    def test_txt_three_lines_preserve_line_endings_and_selected_revisions(self):
        from series_workshop import Workshop
        from test_series_sources import wait
        path = self.store.path/'段落測試.txt'
        raw = '第一章\r\n　湖边，\r\n　看见了一只鸟，\r\n　飞过天空。\r\n'.encode()
        path.write_bytes(raw)
        workshop = Workshop(self.store)
        batch,entry = wait(workshop,path)
        project = workshop.publish(batch,dict(title='段落測試',request_key=uid(),entries=[dict(id=entry,order=1)]))
        self.bid = project['entries'][0]['book']
        self.select_work()
        work = self.work()
        self.assertEqual(self.change(self.request(rows=self.rows[-3:]))['changed'],2)
        self.assertEqual(self.work(),work)
        self.assertEqual((self.store.path/(self.bid+'.txt')).read_bytes(),raw)

    def test_reject_nonadjacent_untranslated_and_stale_without_receipt(self):
        self.load()
        a,b,c = self.rows
        for rows in ([a,c],[b,a],[a,a],[a],[a,b,dict(c,version=c['version']+1)],
                     [a,b,dict(c,selected=b['selected'])],[a,b,dict(c,version=True)]):
            self.assertRaises(ValueError,self.change,self.request(rows=rows))
        self.assertEqual(joins.pairs(self.store,self.bid),[])
        self.load(skip=[2])
        self.assertRaises(ValueError,self.change,self.request())
        self.assertEqual(self.store.db.execute('SELECT count(*) FROM desktop_commands_v1').fetchone()[0],0)

    def test_reject_headings_empty_lines_separators_and_different_parents(self):
        for source in ('<h1>一</h1><p>二</p>', '<p>甲</p><p><br/></p><p>乙</p>',
                       '<p>甲</p><p>＊＊＊</p><p>乙</p>', '<p>甲</p><hr/><p>乙</p>',
                       '<div><p>甲</p></div><div><p>乙</p></div>'):
            with self.subTest(source=source):
                self.load(source)
                self.assertRaises(ValueError,self.change,self.request())
                self.assertEqual(joins.pairs(self.store,self.bid),[])

    def test_illustration_at_last_boundary_and_transaction_rollback(self):
        self.load()
        cmd = self.request()
        image = dict(placement='before',anchor=self.rows[2]['id'])
        with patch('manuscript.illustrations',return_value=[image]):
            self.assertRaises(Conflict,self.change,cmd)
        with patch.object(joins,'_record',side_effect=Conflict('receipt failed')):
            self.assertRaises(Conflict,self.change,cmd)
        self.assertEqual(joins.pairs(self.store,self.bid),[])
        self.assertEqual(self.change(cmd)['changed'],2)
        items = [dict(row) for row in self.rows]
        joins.decorate(self.store,self.bid,0,items,[image])
        self.assertTrue(items[1]['join_previous'])
        self.assertFalse(items[1]['join_next'] or items[2]['join_previous'])
        self.assertTrue(items[1]['can_split_next'] and items[2]['can_split_previous'])
        with patch('manuscript.illustrations',return_value=[image]):
            self.assertEqual(self.change(self.request('split'))['changed'],2)

    def test_limits_apply_when_joining_two_existing_groups(self):
        self.load(''.join(f'<p>第{i}段。</p>' for i in range(41)),mode='context')
        self.assertRaises(ValueError,self.change,self.request())
        self.assertEqual(self.change(self.request(rows=self.rows[:20]))['changed'],19)
        self.assertEqual(self.change(self.request(rows=self.rows[20:]))['changed'],20)
        self.assertRaises(Conflict,self.change,self.request(rows=self.rows[19:21]))
        self.assertEqual(len(joins.pairs(self.store,self.bid)),39)
        self.change(self.request('split',self.rows[-2:]))
        self.assertEqual(self.change(self.request(rows=self.rows[19:21]))['changed'],1)
