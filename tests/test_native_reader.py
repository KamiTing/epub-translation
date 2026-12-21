"""Native reader integration against isolated synthetic shelves, without a server."""
import base64
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'core'))
import desktop_correction
import drafts
import editions
import native_reader
import paragraph_drafts
import volume_plan
from store import Store, Conflict, uid, dumps
from series_workshop import Workshop
from test_reader_images import image_book, PNG
from test_series_sources import wait
from test_series_workshop import fixture
from test_source_coverage import book


class ReaderTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.s = Store(folder.name)
        self.addCleanup(self.s.db.close)

    def work(self, bid, action='page', **kwargs):
        return native_reader.handle(self.s, 'books', bid, dict(action=action, **kwargs))

    def read(self, eid, action='page', **kwargs):
        return native_reader.handle(self.s, 'editions', eid, dict(action=action, **kwargs))

    def publish(self, bid, volume=None, draft=False, bilingual=False):
        preview = editions.preview(self.s, bid, volume)
        return editions.create(self.s, bid, dict(request_key=uid(), volume=volume,
            draft=draft, bilingual=bilingual, preview_revision=preview['revision'], acknowledge_saved=True))['id']

    def test_paragraph_window_missing_partial_and_selection_contract(self):
        bid = self.s.import_book(book('<p>𠀀<ruby>森<rp>（</rp><rt>もり</rt><rp>）</rp></ruby>へ。</p>'
                                      '<p>次の町。</p><p>海辺。</p>'), 'ja')
        unit, = self.s.units(bid)['items']
        parts = unit['parts']
        block = paragraph_drafts.block_id(parts[1])
        snap = paragraph_drafts.snapshot(self.s, unit, [block], dict(language='ja', backend='convert'), [])
        req = uid()
        with self.s.db:
            self.s.db.execute('INSERT INTO requests VALUES(?,?,?,?,?,?)',
                              (req, uid(), 0, unit['id'], dumps(snap), '{}'))
            self.assertIsNone(paragraph_drafts.assemble(self.s, unit, snap, '下一個鎮。', req))
        toc = self.work(bid, 'toc')
        self.assertEqual(toc['chapters'][0]['total'], 3)
        a, b = self.work(bid, chapter=0, limit=2)['items']
        self.assertEqual((a['source'], a['status'], a['target']), ('𠀀森へ。', 'fallback', None))
        self.assertTrue(a['reason'])
        self.assertIn('もり', dumps(a['source_nodes']))
        self.assertEqual((b['status'], b['target'], b['editable']), ('partial', '下一個鎮。', False))
        self.assertEqual(a['unit'], b['unit'])
        c, = self.work(bid, chapter=0, offset=2, limit=2)['items']
        self.assertEqual(self.work(bid, 'missing', chapter=0, anchor=a['id'])['id'], c['id'])
        self.assertEqual(self.work(bid, 'missing', chapter=0, anchor=c['id'])['id'], a['id'])
        self.assertEqual(self.work(bid, chapter=0, anchor=b['id'], limit=1)['items'], [b])
        self.s.edit(unit['id'], unit['source_text'].replace('森', '林'), 0)
        item = self.work(bid, chapter=0)['items'][0]
        self.assertEqual((item['id'], item['status'], item['target']), (a['id'], 'selected', '𠀀林へ。'))
        self.assertTrue(item['editable'])
        self.assertIsNone(self.work(bid, 'missing', chapter=0)['id'])
        query = dict(chapter=0, selection=dict(revision=toc['revision'],
                     paragraphs={toc['chapters'][0]['chapter_id']: [a['id']]}))
        spec = dict(query=query, paragraph_id=item['id'], selected=item['selected'], version=item['version'],
                    draft_version=item['draft_version'], range_utf16=[2, 3], before='林', after='樹')
        desktop_correction.plan(self.s, bid, spec)
        drafts.save(self.s, unit['id'], dict(version=item['draft_version'], data=dict(version=1, text='未選用的草稿')))
        updated = self.work(bid, chapter=0)['items'][0]
        self.assertFalse(updated['editable'])
        self.assertEqual(updated['target'], item['target'])
        with self.assertRaises(Conflict):
            desktop_correction.plan(self.s, bid, spec)

    def test_images_are_in_order_scoped_and_independent(self):
        raw = image_book(active=True)
        buf = io.BytesIO(raw)
        with zipfile.ZipFile(buf, 'a') as archive:
            archive.writestr('OEBPS/unused.png', PNG)
        bid = self.s.import_book(buf.getvalue(), 'ja')
        self.assertFalse(self.work(bid, chapter=0, limit=1)['illustrations'])
        page = self.work(bid, chapter=0, limit=1, offset=1)
        item, = page['items']
        self.assertEqual([(i['anchor'], i['placement']) for i in page['illustrations']], [(item['id'], 'before')]*2)
        self.assertEqual(item['source_nodes'][1]['tag'], 'img')
        resource = item['source_nodes'][1]['resource']
        expected = 'data:image/png;base64,' + base64.b64encode(PNG).decode()
        self.assertEqual(self.work(bid, 'image', resource=resource)['data_url'], expected)
        for bad in ('../outside', 'OEBPS/unused.png', 'OEBPS/images/active.svg', 'https://invalid/p.png', 1):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.work(bid, 'image', resource=bad)
        eid = self.publish(bid, draft=True)
        image = self.read(eid, chapter=0, offset=1, limit=1)['illustrations'][0]
        (self.s.path/(bid+'.epub')).write_bytes(b'changed')
        with self.assertRaises(Conflict):
            self.work(bid, 'image', resource=resource)
        self.assertEqual(self.read(eid, 'image', resource=image['resource'])['data_url'], expected)
        with self.assertRaises(ValueError):
            self.read(eid, 'image', resource=resource)

    def test_illustrated_volume_reconciles_its_own_layout(self):
        bid = self.s.import_book(image_book(), 'ja')
        volume = editions.preview(self.s, bid)['volumes'][0]['id']
        eid = self.publish(bid, volume, draft=True, bilingual=True)
        source = self.work(bid, chapter=0)['items'][1]
        frozen = self.read(eid, chapter=0)['items'][1]
        link = self.read(eid, 'locate', chapter=0, anchor=frozen['id'])
        self.assertTrue(link['available'], link)
        self.assertEqual(link['id'], source['id'])

    def test_image_only_chapters_have_no_fake_paragraph(self):
        bid = self.s.import_book(fixture(), 'ja')
        eid = self.publish(bid, draft=True)
        for read, key in ((self.work, bid), (self.read, eid)):
            self.assertEqual(read(key, 'toc')['chapters'][1]['total'], 0)
            page = read(key, chapter=1)
            self.assertEqual((page['items'], page['total']), ([], 0))
            image, = page['illustrations']
            self.assertIsNone(image['anchor'])
            self.assertTrue(read(key, 'image', resource=image['resource'])['data_url'].startswith('data:image/png;'))

    def test_txt_preserves_working_offsets_and_immutable_link(self):
        path = self.s.path/'測試.txt'
        original = '第一卷 第一章\r\n\r\n　湖边看见一只鸟。\r\n　白云轻轻飘过去。\r\n'.encode()
        path.write_bytes(original)
        workshop = Workshop(self.s)
        batch, entry = wait(workshop, path)
        book = workshop.publish(batch, dict(title='測試', request_key=uid(), entries=[dict(id=entry, order=1)]))
        bid = book['entries'][0]['book']
        source = self.work(bid, chapter=0)['items'][1]
        self.assertEqual((source['source'], source['blank_lines_before']), ('　湖边看见一只鸟。\n', 1))
        for u in self.s.units(bid)['items']:
            converted = u['source_text'].replace('湖边看见一只鸟', '湖邊看見一隻鳥').replace('白云轻轻飘过去', '白雲輕輕飄過去')
            self.s.edit(u['id'], converted, 0)
        eid = self.publish(bid, draft=True)
        target = self.read(eid, chapter=0)['items'][1]
        self.assertEqual(target['target'], '　湖邊看見一隻鳥。\n')
        link = self.read(eid, 'locate', chapter=0, anchor=target['id'])
        self.assertEqual(link['id'], source['id'])
        self.assertEqual((self.s.path/(bid+'.txt')).read_bytes(), original)

    def test_volume_renumbering_verified_against_frozen_text_and_terms(self):
        bid = self.s.import_book(book('<div><h1>第一章</h1><p>朝日が昇った。</p><h1>第二章</h1>'
                                      '<p>森の中へ歩いた。</p><h1>第三章</h1><p>森の中へ歩いた。</p></div>'), 'ja')
        plan = volume_plan.view(self.s, bid)
        volume_plan.save(self.s, bid, dict(revision=plan['revision'], starts=[
            dict(at=plan['anchors'][0], title='上卷'), dict(at=plan['anchors'][1], title='下卷')]))
        lower = editions.preview(self.s, bid)['volumes'][1]['id']
        for u in self.s.units(bid)['items']:
            if u['chapter']:
                self.s.edit(u['id'], u['source_text'].replace('森の中へ歩いた', '走進森林'), 0)
        term = self.s.save_term(bid, dict(kind='術語', source='森', target='森林', note='不應外露'))
        self.s.save_term(bid, dict(kind='人物', source='朝日', target='朝日'))
        eid = self.publish(bid, lower)
        self.s.save_term(bid, dict(id=term, version=1, kind='術語', source='森', target='樹林'))
        toc = self.read(eid, 'toc')
        self.assertEqual(toc['terms'], [dict(kind='術語', source='森', target='森林')])
        self.assertEqual(toc['chapters'][0]['volume'], '下卷')
        page = self.read(eid, chapter=0)
        self.assertEqual([i['order'] for i in page['items']], [1, 2, 3, 4])
        self.assertTrue(all(not i['editable'] for i in page['items']))
        last = page['items'][-1]
        args = dict(chapter=0, anchor=last['id'])
        link = self.read(eid, 'locate', **args)
        self.assertTrue(link['available'], link)
        self.assertFalse(link['changed'])
        self.assertEqual(link['chapter'], 2)
        self.assertEqual(link['id'], self.work(bid, chapter=2)['items'][-1]['id'])
        self.s.edit(link['unit'], '走進樹林。', link['version'])
        updated = self.read(eid, 'locate', **args)
        self.assertTrue(updated['changed'])
        self.assertEqual((updated['target'], updated['edition_version'], updated['version']), ('走進樹林。', 1, 2))
        self.assertEqual(self.read(eid, chapter=0), page)
        (self.s.path/(bid+'.epub')).write_bytes(b'changed')
        self.assertFalse(self.read(eid, 'locate', **args)['available'])
        self.assertEqual(self.read(eid, chapter=0), page)
        editions.path(self.s, eid).write_bytes(b'changed')
        with self.assertRaises(ValueError):
            self.read(eid, chapter=0)

    def test_bilingual_draft_missing_and_legacy_link_refusal(self):
        bid = self.s.import_book(book('<p>森の中へ歩いた。</p><p>次の町。</p>'), 'ja', 'source')
        self.s.edit(self.s.units(bid)['items'][0]['id'], '走進森林。', 0)
        eid = self.publish(bid, draft=True, bilingual=True)
        toc = self.read(eid, 'toc')
        self.assertTrue(toc['draft'] and toc['bilingual'])
        a, b, c = self.read(eid, chapter=0)['items']
        self.assertEqual([i['target'] for i in (a, b, c)], ['森の中へ歩いた。', '走進森林。', '次の町。'])
        links = [self.read(eid, 'locate', chapter=0, anchor=i['id']) for i in (a, b, c)]
        self.assertEqual(links[0]['id'], links[1]['id'])
        self.assertIsNone(links[2]['target'])
        manifest = json.loads(editions.row(self.s, eid)['manifest'])
        manifest['publication']['basis']['volume'] = None
        with self.s.db:
            self.s.db.execute('UPDATE editions SET manifest=? WHERE id=?', (dumps(manifest), eid))
        self.assertEqual(self.read(eid, 'toc')['chapters'][0]['volume'], '全卷')
        manifest.pop('publication')
        with self.s.db:
            self.s.db.execute('UPDATE editions SET manifest=? WHERE id=?', (dumps(manifest), eid))
        self.assertEqual(self.read(eid, chapter=0)['items'], [a,b,c])
        self.assertFalse(self.read(eid, 'locate', chapter=0, anchor=b['id'])['available'])

    def test_name_forms_and_layout_version_are_frozen(self):
        bid = self.s.import_book(book('<p>青山は歩いた。</p>'), 'ja')
        tid = self.s.save_term(bid, dict(kind='人物', source='青山', target='青山',
            name_forms=[dict(kind='小名', source='あお', target='小青')], aliases=['未核准的別名']))
        self.s.save_term(bid, dict(kind='記憶', source='設定', target='私有筆記'))
        eid = self.publish(bid, draft=True)
        self.s.save_term(bid, dict(id=tid, version=1, kind='人物', source='青山', target='阿青', name_forms=[]))
        before = self.s.db.total_changes
        self.assertEqual(self.read(eid, 'toc')['terms'], [
            dict(kind='人物', source='青山', target='青山'), dict(kind='人物', source='あお', target='小青')])
        item, = self.read(eid, chapter=0)['items']
        args = dict(chapter=0, anchor=item['id'])
        self.assertTrue(self.read(eid, 'locate', **args)['available'])
        self.assertEqual(self.s.db.total_changes, before)
        with self.s.db:
            self.s.db.execute("""INSERT INTO workshop_layouts
                SELECT book,version+1,settings,created FROM workshop_layouts WHERE book=?""", (bid,))
        self.assertFalse(self.read(eid, 'locate', **args)['available'])
        self.assertEqual(self.read(eid, chapter=0)['items'], [item])

    def test_long_chapter_window_validation_and_cross_book_anchor(self):
        raw = book(''.join(f'<p>文字 {i}</p>' for i in range(105)))
        bid = self.s.import_book(raw, 'ja')
        eid = self.publish(bid, draft=True)
        other = self.s.import_book(raw, 'ja')
        foreign = self.work(other, chapter=0)['items'][0]['id']
        for read, key in ((self.work, bid), (self.read, eid)):
            for invalid in (dict(anchor=foreign), dict(limit=101), dict(limit=False), dict(offset=-1),
                            dict(offset='1'), dict(path='x')):
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    read(key, chapter=0, **invalid)
            with self.assertRaises(ValueError):
                read(key, chapter=False)
            page = read(key, chapter=0, limit=70, offset=32)
            self.assertEqual([p['order'] for p in page['items']], list(range(33, 103)))
            tail = read(key, chapter=0, limit=1, offset=102)['items'][0]
            self.assertEqual(tail['target'] or tail['source'], '文字 102')
            anchored = read(key, chapter=0, limit=20, anchor=page['items'][-1]['id'])
            self.assertEqual([p['order'] for p in anchored['items']], list(range(101, 106)))
        self.assertFalse(self.read(eid, 'locate', chapter=0, anchor=foreign)['available'])
        for kind, key, action in [('books', bid, 'locate'), ('editions', eid, 'missing'), ('books', bid, 'write')]:
            with self.assertRaises(ValueError):
                native_reader.handle(self.s, kind, key, dict(action=action, chapter=0, anchor=foreign))

    def test_merged_work_page_and_frozen_reference_across_page_edge(self):
        bid = self.s.import_book(book(''.join(f'<p>文字 {i}。</p>' for i in range(44))), 'ja', 'source')
        for u in self.s.units(bid)['items']:
            self.s.edit(u['id'], u['source_text'], u['version'])
        source = self.work(bid, chapter=0, limit=60)
        rows = source['items'][38:41]
        spec = dict(chapter=0, paragraphs=[{k:r[k] for k in ('id','version','selected')} for r in rows])
        self.work(bid, 'join', **spec, command_id=uid(), joins_revision=source['joins_revision'])
        first = self.work(bid, chapter=0)
        last = self.work(bid, chapter=0, anchor=rows[-1]['id'])
        self.assertEqual((len(first['items']), last['offset'], last['previous_offset']), (38, 38, 0))
        self.assertEqual([p['join_previous'] for p in last['items'][:3]], [False, True, True])
        self.assertEqual(self.work(bid, chapter=0, offset=43), last)
        self.assertEqual(self.work(bid, chapter=0, offset=40, limit=1)['items'], [last['items'][2]])
        eid = self.publish(bid, draft=True)
        frozen = self.read(eid, chapter=0)['items'][38]
        self.assertEqual(frozen['target'], ''.join(p['target'] for p in rows))
        link = self.read(eid, 'locate', chapter=0, anchor=frozen['id'])
        self.assertEqual((link['id'], link['changed']), (rows[0]['id'], False))
        self.assertEqual(link['target'], frozen['target'])
        with self.assertRaises(ValueError):
            self.read(eid, 'split', **spec, command_id=uid(), joins_revision=last['joins_revision'])
        self.work(bid, 'split', **spec, command_id=uid(), joins_revision=last['joins_revision'])
        after = self.read(eid, 'locate', chapter=0, anchor=frozen['id'])
        self.assertTrue(after['changed'])
        self.assertEqual(after['target'], '\n'.join(p['target'] for p in rows))
        self.assertEqual(self.read(eid, chapter=0)['items'][38], frozen)


if __name__ == '__main__':
    unittest.main()
