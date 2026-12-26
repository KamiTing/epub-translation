"""All document tests create a disposable v9 library and synthetic source files."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
import desktop_snapshot
import drafts
import editions
import hierarchy
import manual_review
import native_document
import native_reader
import paragraph_drafts
import paragraph_joins
import review_state
import segmentation
from document_edits import utf16
from series_workshop import Workshop
from store import Conflict, Store, dumps, uid
from test_segmentation import legacy_import
from test_series_sources import wait
from test_source_coverage import book, read


BODY = '<p>風吹過樹梢。</p><p>雲擋住陽光。</p><p>雨落在門前。</p>'


def edit(start, old, replacement):
    return dict(start=start,end=start+utf16(old),old=old,replacement=replacement)


class NativeDocument(unittest.TestCase):
    def setUp(self):
        self.path = self.enterContext(tempfile.TemporaryDirectory())
        self.store = Store(self.path)
        self.addCleanup(lambda: self.store.db.close())

    def load(self, body=BODY, mode='source', skip=()):
        raw = book(body)
        self.bid = (legacy_import(self.store,raw) if mode=='legacy' else
                    self.store.import_book(raw,'zh-Hans',mode))
        self.fill(skip)
        return self.call()

    def fill(self, skip=()):
        for i,u in enumerate(self.store.units(self.bid)['items']):
            if i not in skip:
                self.store.revision(u,u['source_text'],'fixture',select=True)

    def reopen(self):
        self.store.db.close()
        self.store = Store(self.path)
        self.assertEqual(self.store.db.execute('SELECT MAX(version) FROM library_migrations').fetchone()[0],9)
        return self.call()

    def call(self, op='open', bid=None, chapter=0, **body):
        return native_reader.handle(self.store,'books',bid or self.bid,
                                    dict(action='document',chapter=chapter,op=op,**body))

    def commit(self, doc, *edits, command=None):
        return self.call('commit',command=command or uid(),expected=doc['version'],edits=list(edits))

    def step(self, doc, op):
        return self.call(op,command=uid(),expected=doc['version'])

    def snapshot(self):
        return desktop_snapshot.snapshot(self.store,self.bid,dict(chapter=0,include_text=True))

    def stored(self):
        return [list(map(tuple,self.store.db.execute(f'SELECT * FROM {t} ORDER BY rowid')))
                for t in ('units','revisions','human_decisions','workspace_drafts','draft_watermarks')]

    def publish(self, **options):
        preview = editions.preview(self.store,self.bid)
        return editions.create(self.store,self.bid,dict(request_key=uid(),acknowledge_saved=True,
            volume=preview['volume'],preview_revision=preview['revision'],**options))['id']

    def test_layout_only_joins_preserve_approval_reuse_and_frozen_edition(self):
        self.load()
        for card in self.snapshot()['units'][:2]:
            review_state.verify_unit(self.store,card['id'],dict(basis=card['verification_basis']))
        a = self.call()
        prior,state = self.stored(),self.snapshot()
        frozen = self.publish()
        before = editions.file_bytes(self.store,frozen)
        with self.assertRaises(Conflict):
            self.commit(a,edit(0,'風','雨'))
        b = self.commit(a,edit(6,'\n',''))
        self.assertEqual(b['text'],'風吹過樹梢。雲擋住陽光。\n雨落在門前。')
        self.assertEqual(b['spans'][0]['end'],b['spans'][1]['start'])
        self.assertEqual(self.snapshot(),state)
        self.assertEqual(self.stored(),prior)
        eid = self.publish()
        self.assertEqual(editions.read(self.store,eid)['total'],2)
        self.assertEqual(editions.file_bytes(self.store,frozen),before)
        c = self.commit(b,edit(6,'','\n'))
        self.assertEqual(c['text'],a['text'])
        self.assertNotEqual(c['version'],a['version'])
        self.assertEqual(self.step(c,'undo')['text'],b['text'])
        self.assertEqual(self.stored(),prior)

    def test_utf16_chain_single_group_revision_and_no_source_changes(self):
        a = self.load('<p>𠮷野遇到小雪。</p><p>雪落無聲。</p>','context')
        old, = self.store.units(self.bid)['items']
        original = self.store.unit(old['id'])
        self.assertEqual(a['spans'][1]['start'],9)
        b = self.commit(a,edit(2,'野','原野'),edit(10,'雪','霜'),edit(12,'','\r\n忽然\u2028'))
        self.assertEqual(b['text'],'𠮷原野遇到小雪。\n霜落\n忽然\u2028無聲。')
        self.assertEqual(len(self.store.revisions(old['id'])),2)
        current, = self.store.units(self.bid)['items']
        self.assertTrue(current['locked'])
        self.assertEqual(current['author'],'人工')
        for key in ('source_text','source_sha256','parts','boundaries','mapping'):
            self.assertEqual(current[key],original[key])
        self.assertEqual(segmentation.split_parts(current,current['translation']),
                         ['𠮷原野遇到小雪。','霜落\n忽然\u2028無聲。'])
        self.assertEqual([p['target'] for p in self.snapshot()['paragraphs']],
                         ['𠮷原野遇到小雪。','霜落\n忽然\u2028無聲。'])
        self.assertFalse(self.snapshot()['units'][0]['checked'])
        data,missing = self.store.export(self.bid,False,False)
        self.assertFalse(missing)
        node = read(data).xpath('.//*[local-name()="p"]')[1]
        self.assertEqual(node.text,'霜落\n忽然\u2028無聲。')
        self.assertIn('white-space: pre-wrap',node.get('style'))
        self.assertEqual(self.step(b,'undo')['text'],a['text'])
        self.assertFalse(self.store.unit(old['id'])['locked'])

    def test_cross_rewrite_preserves_untouched_parts_and_refuses_ambiguous_split(self):
        a = self.load()
        b = self.commit(a,edit(3,'樹梢。\n雲擋','山林，霧遮'))
        self.assertEqual(b['text'],'風吹過山林，霧遮住陽光。\n雨落在門前。')
        self.assertEqual([p['target'] for p in b['spans']],['風吹過山林，','霧遮住陽光。','雨落在門前。'])
        self.assertEqual(b['spans'][-1]['selected'],a['spans'][-1]['selected'])
        c = self.commit(b,edit(0,b['text'],'風停了。\n雲散了。\n雨停了。'))
        self.assertEqual([p['target'] for p in c['spans']],['風停了。','雲散了。','雨停了。'])
        self.assertFalse(paragraph_joins.pairs(self.store,self.bid))
        d = self.commit(c,edit(0,c['text'],'風停。雲散。雨歇。'))
        self.assertEqual(len(paragraph_joins.pairs(self.store,self.bid)),2)
        self.assertEqual([p['target'] for p in d['spans']],['風停。','雲散。','雨歇。'])
        with self.assertRaisesRegex(Conflict,'逐段對回'):
            self.commit(d,edit(0,d['text'],'晴天'))
        with self.assertRaisesRegex(Conflict,'逐段對回'):
            self.commit(d,edit(0,d['text'],'晴天'+'。'*25000))
        with self.assertRaisesRegex(Conflict,'清空'):
            self.commit(d,edit(0,'風停。',''))
        self.assertEqual(self.call()['version'],d['version'])
        self.assertEqual(self.step(d,'undo')['text'],c['text'])

    def test_read_receipt_replay_history_branch_and_book_isolation(self):
        a = self.load()
        key = uid()
        patch1 = edit(0,'風','雨')
        b = self.commit(a,patch1,command=key)
        count = self.store.db.total_changes
        self.assertEqual(self.commit(a,patch1,command=key),b)
        self.assertEqual(self.call('receipt',command=key),b)
        self.assertEqual(self.store.db.total_changes,count)
        with self.assertRaises(Conflict):
            self.commit(a,edit(0,'風','雪'),command=key)
        with self.assertRaises(Conflict):
            self.call('receipt',chapter=1,command=key)
        before = self.bid
        other = self.load('<p>另一部作品。</p>')
        self.assertEqual(self.call('receipt',command=key)['status'],'missing')
        with self.assertRaises(Conflict):
            self.commit(b,edit(0,'另','替'))
        self.assertFalse(other['can_undo'])
        self.bid = before
        c = self.commit(b,edit(6,'\n',''))
        self.assertEqual(self.call('receipt',command=key)['status'],'superseded')
        self.assertEqual(self.reopen()['version'],c['version'])
        d = self.step(c,'undo')
        self.assertEqual(self.call('receipt',command=d['command']),d)
        e = self.step(d,'undo')
        self.assertEqual((d['origin'],e['origin']),(c['command'],key))
        self.assertEqual((d['text'],e['text']),(b['text'],a['text']))
        self.assertFalse(e['can_undo'])
        f = self.step(self.reopen(),'redo')
        g = self.step(f,'redo')
        self.assertEqual(self.call('receipt',command=g['command']),g)
        self.assertEqual((f['origin'],g['origin']),(key,c['command']))
        self.assertEqual((f['text'],g['text']),(b['text'],c['text']))
        h = self.commit(self.step(g,'undo'),edit(0,'雨','雪'))
        self.assertFalse(h['can_redo'])
        with self.assertRaises(Conflict):
            self.step(h,'redo')
        for result, in self.store.db.execute('SELECT result FROM desktop_commands_v1'):
            self.assertNotIn('吹過樹梢',result)

    def test_failure_rolls_back_revisions_layout_events_and_receipt(self):
        a = self.load()
        before = self.stored()
        key = uid()
        with patch.object(native_document,'_record',side_effect=Conflict('回執寫入失敗')):
            with self.assertRaises(Conflict):
                self.commit(a,edit(0,'風','雪'),edit(6,'\n',''),edit(6,'雲','霧'),command=key)
        self.assertEqual(self.call('receipt',command=key)['status'],'missing')
        self.assertEqual(self.stored(),before)
        self.assertFalse(paragraph_joins.pairs(self.store,self.bid))
        self.assertEqual(self.call(),a)
        self.assertIsNone(self.store.db.execute("SELECT 1 FROM events WHERE type='desktop.document'").fetchone())

    def test_actual_other_writer_active_copy_and_prior_editor_invalidate_history(self):
        a = self.load()
        b = self.commit(a,edit(0,'風','雪'))
        unit = b['spans'][0]
        writer = Store(self.path)
        try:
            drafts.save(writer,unit['unit'],dict(version=unit['draft_version'],
                        data=dict(text='另一個視窗的草稿',version=unit['version'])))
        finally:
            writer.db.close()
        with self.assertRaises(Conflict):
            self.step(b,'undo')
        c = self.call()
        self.assertFalse(c['can_undo'] or c['spans'][0]['editable'])
        with self.assertRaises(Conflict):
            self.commit(c,edit(6,'\n',''))
        self.assertEqual(drafts.get(self.store,unit['unit'])['data']['text'],'另一個視窗的草稿')
        drafts.discard(self.store,unit['unit'],dict(version=c['spans'][0]['draft_version']))
        d = self.commit(self.call(),edit(0,'雪','雨'))
        self.store.edit(unit['unit'],'工作區的修訂。',d['spans'][0]['version'])
        with self.assertRaises(Conflict):
            self.commit(d,edit(0,'雨','雪'))
        self.assertFalse(self.call()['can_undo'])
        self.assertTrue(self.call()['text'].startswith('工作區的修訂。'))

    def test_missing_partial_and_unaligned_do_not_gain_a_translation(self):
        a = self.load(skip=(1,))
        self.assertEqual(a['spans'][1]['status'],'fallback')
        self.assertIn('雲擋住陽光。',a['text'])
        with self.assertRaises(Conflict):
            self.commit(a,edit(0,'風','雪'),edit(7,'雲','霧'))
        self.assertEqual(self.call(),a)
        self.load(mode='context',skip=(0,))
        unit, = self.store.units(self.bid)['items']
        block = paragraph_drafts.block_id(unit['parts'][0])
        packet = paragraph_drafts.snapshot(self.store,unit,[block],dict(backend='convert',language='zh-Hans'),[])
        with self.store.atomic_write():
            self.store.db.execute("INSERT INTO jobs VALUES('j',?,'{}','completed',0,1,1,NULL,1)",(self.bid,))
            self.store.db.execute("INSERT INTO requests VALUES('r','j',0,?,?,?)",
                                  (unit['id'],dumps(packet),dumps(dict(saved=True,partial=True))))
            self.assertIsNone(paragraph_drafts.assemble(self.store,unit,packet,'一小段。','r'))
        partial = self.call()
        self.assertEqual([r['status'] for r in partial['spans']],['partial','fallback','fallback'])
        with self.assertRaises(Conflict):
            self.commit(partial,edit(0,'一','二'))
        with self.store.atomic_write():
            self.store.db.execute("INSERT INTO revisions VALUES('bad',?,'遺失分段標記','fixture',1,NULL)",(unit['id'],))
            self.store.db.execute("UPDATE units SET selected='bad',version=1 WHERE id=?",(unit['id'],))
        broken = self.call()
        self.assertTrue(all(not r['editable'] and r['status']=='fallback' for r in broken['spans']))
        with self.assertRaises(Conflict):
            self.commit(broken,edit(0,'風','雪'))
        self.assertEqual(self.store.unit(unit['id'])['selected'],'bad')

    def test_hold_nonhuman_lock_and_stale_finalization_protect_text(self):
        a = self.load()
        one,two,three = self.snapshot()['units']
        manual_review.save(self.store,one['id'],dict(action='hold',basis=one['verification_basis']))
        self.store.select(two['id'],two['selected'],two['version'],True)
        review_state.verify_unit(self.store,three['id'],dict(basis=three['verification_basis']))
        self.store.save_term(self.bid,dict(kind='術語',source='門前',target='入口'))
        b = self.call()
        self.assertNotEqual(a['version'],b['version'])
        self.assertFalse(any(row['editable'] for row in b['spans']))
        self.assertEqual(self.snapshot()['units'][2]['finalization'],'stale')
        for row in b['spans']:
            with self.assertRaises(Conflict):
                self.commit(b,edit(row['start'],'','新'))

    def test_format_and_image_seams_do_not_lose_anchors(self):
        markup = ('<h1>題名</h1><p>遠<ruby>山<rt>やま</rt></ruby>，<a href="#a">註解</a>。'
                  '<em>紅</em>花<br/>開了。</p><p id="a">雲彩。</p><p>晨光。</p>')
        a = self.load(markup)
        for word in ('題名','山','註解','紅','花開'):
            with self.assertRaises(Conflict):
                self.commit(a,edit(a['text'].index(word),word,'字'))
        b = self.commit(a,edit(3,'遠','西邊的'))
        data = self.store.export(self.bid,False,True)[0]
        root = read(data)
        self.assertEqual(root.xpath('.//*[local-name()="a"]/text()'),['註解'])
        self.assertEqual(root.xpath('.//*[local-name()="em"]/text()'),['紅'])
        self.assertEqual(len(root.xpath('.//*[local-name()="br"]')),1)
        image = dict(placement='before',anchor=b['spans'][-1]['id'],resource='a.png',alt='圖')
        with patch('manuscript.illustrations',return_value=[image]):
            c = self.call()
            self.assertEqual(c['illustrations'],[image])
            with self.assertRaises(Conflict):
                self.commit(c,edit(c['spans'][-2]['end'],'\n',''))
        self.assertEqual(self.call()['version'],b['version'])

    def test_legacy_book_supplementary_combining_and_strict_fields(self):
        a = self.load('<p>𠮷野é。</p><p>星空。</p>','legacy')
        for wrong in (edit(1,'','字'),edit(4,'','字'),edit(2,'別','字'),edit(0,'','\ufffc'),
                      edit(0,'','[[deadbeef:7]]'),edit(0,'','\udc00'),edit(True,'','字'),
                      dict(edit(0,'','字'),unit='other')):
            with self.assertRaises(ValueError):
                self.commit(a,wrong)
        b = self.commit(a,dict(start=5,end=3,old='é',replacement='光'))
        self.assertEqual(b['text'],'𠮷野光。\n星空。')
        self.assertEqual(self.reopen()['version'],b['version'])
        with self.assertRaises(ValueError):
            native_reader.handle(self.store,'editions',self.bid,dict(action='document',op='open',chapter=0))

    def test_long_chapter_page_boundary_whole_reflow_and_size_limit(self):
        a = self.load(''.join(f'<p>第{i}段。</p>' for i in range(1,46)))
        self.assertEqual(len(a['spans']),45)
        before = self.stored()
        left = a['spans'][38]['start']
        old = a['text'][left:]
        b = self.commit(a,edit(left,old,old.replace('\n','')))
        self.assertEqual(len(paragraph_joins.pairs(self.store,self.bid)),6)
        self.assertEqual(self.stored(),before)
        c = self.commit(b,edit(left,'第39段。第40段。','第卅九段。第四十段。'))
        self.assertEqual(c['spans'][39]['target'],'第四十段。')
        with self.assertRaisesRegex(Conflict,'40'):
            self.commit(c,edit(0,c['text'],c['text'].replace('\n','')))
        self.assertEqual(self.call()['version'],c['version'])

    def test_txt_source_physical_line_endings_and_source_positions_are_immutable(self):
        path = self.store.path/'合成.txt'
        raw = '第一卷 第一章\r\n　风吹过树梢。\r\n　云挡住了阳光。\r\n'.encode()
        path.write_bytes(raw)
        workshop = Workshop(self.store)
        batch,entry = wait(workshop,path)
        project = workshop.publish(batch,dict(title='合成',request_key=uid(),entries=[dict(id=entry,order=1)]))
        self.bid = project['entries'][0]['book']
        self.fill()
        a = self.call()
        old = [b.bytes_at for _,b in hierarchy.blocks(self.store,self.bid,0)[2]]
        self.assertEqual(a['text'],'第一卷 第一章\n　风吹过树梢。\n　云挡住了阳光。')
        b = self.commit(a,edit(a['spans'][1]['end'],'\n',''),edit(a['text'].index('树'),'树','樹'))
        self.assertIn('樹梢。　云',b['text'])
        self.assertTrue(b['spans'][1]['target'].endswith('\n'))
        self.assertEqual([p.bytes_at for _,p in hierarchy.blocks(self.store,self.bid,0)[2]],old)
        self.assertEqual((self.store.path/(self.bid+'.txt')).read_bytes(),raw)
        self.assertEqual(self.step(self.reopen(),'undo')['text'],a['text'])


if __name__ == '__main__':
    unittest.main()
