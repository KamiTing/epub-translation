"""Synthetic shelves only. Check both frozen editions and direct downloads."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'core'))
import editions
import epub
import hierarchy
import joined_publication
import native_reader
import paragraph_joins
import volume_plan
from series_workshop import Workshop
from store import Conflict, Store, uid
from test_segmentation import legacy_import
from test_series_sources import wait
from test_source_coverage import book, read


BODY = ('<p id="a">风吹过<em>树梢</em>。</p>\n'
        '<p id="b">云挡住了阳光。</p>\n'
        '<p id="c">雨落在<a href="#b">门前</a>。</p>'
        '<p>旅人离开了村庄。</p>')


def paragraphs(data):
    return read(data).xpath('.//*[local-name()="p"]')


class JoinedPublication(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(folder.name)
        self.addCleanup(self.store.db.close)

    def fill(self, bid, limit=None):
        for unit in self.store.units(bid)['items'][:limit]:
            value = unit['source_text'].translate(str.maketrans('风过树云挡阳门离开庄','風過樹雲擋陽門離開莊'))
            self.store.edit(unit['id'], value, unit['version'])

    def change(self, bid, start=0, count=3, action='join', chapter=0):
        _, units, blocks = hierarchy.blocks(self.store, bid, chapter)
        rows = [dict(id=pid, selected=b.revision, version=units[b.unit]['version'])
                for pid,b in blocks[start:start+count]]
        revision = paragraph_joins.decorate(self.store, bid, chapter, [], [])
        paragraph_joins.change(self.store, bid, dict(action=action, chapter=chapter,
            joins_revision=revision, paragraphs=rows, command_id=uid()))

    def publish(self, bid, preview=None, **options):
        preview = preview or editions.preview(self.store, bid)
        return editions.create(self.store, bid, dict(request_key=uid(), acknowledge_saved=True,
            volume=preview['volume'], preview_revision=preview['revision'], **options))['id']

    def test_cross_unit_chain_immutable_formal_edition_and_bilingual(self):
        bid = self.store.import_book(book(BODY), 'zh-Hans', 'source')
        self.fill(bid)
        before = self.publish(bid)
        old = editions.file_bytes(self.store, before)
        preview = editions.preview(self.store, bid)
        self.change(bid)
        with self.assertRaises(Conflict):
            self.publish(bid, preview)
        edition = self.publish(bid)
        data = editions.file_bytes(self.store, edition)
        first, last = paragraphs(data)
        self.assertEqual(''.join(first.itertext()), '風吹過樹梢。雲擋住了陽光。雨落在門前。')
        self.assertEqual(last.text, '旅人離開了村莊。')
        self.assertEqual(first.xpath('.//*[local-name()="em"]/text()'), ['樹梢'])
        href, = first.xpath('.//*[local-name()="a"]/@href')
        self.assertIn(href.split('#')[1], first.xpath('.//@id'))
        frozen = json.loads(editions.row(self.store, edition)['manifest'])
        self.assertEqual(len(frozen['publication']['basis']['paragraph_joins']), 2)
        self.assertEqual(editions.read(self.store, edition)['total'], 2)
        dual = self.publish(bid, bilingual=True)
        self.assertEqual(len(paragraphs(editions.file_bytes(self.store, dual))), 8)
        self.change(bid, action='split')
        self.assertEqual(len(paragraphs(self.store.export(bid, False, False)[0])), 4)
        self.assertEqual(editions.file_bytes(self.store, edition), data)
        self.assertEqual(editions.file_bytes(self.store, before), old)

    def test_grouped_partial_draft_and_legacy_keep_their_checks(self):
        for legacy in (False, True):
            raw = book(BODY)
            bid = legacy_import(self.store, raw) if legacy else self.store.import_book(raw, 'zh-Hans')
            self.fill(bid, 3)
            self.change(bid)
            data, missing = self.store.export(bid, False, True)
            first, last = paragraphs(data)
            self.assertEqual(''.join(first.itertext()), '風吹過樹梢。雲擋住了陽光。雨落在門前。')
            if legacy:
                self.assertEqual(first.xpath('.//@id'), ['a','b','c'])
                self.assertTrue(missing)
                self.assertEqual(last.text, '旅人离开了村庄。')
                with self.assertRaises(epub.EpubError):
                    self.store.export(bid, False, False)
            else:
                self.assertIn('parts', self.store.units(bid)['items'][0])

    def test_volume_preview_excludes_other_chapters(self):
        bid = self.store.import_book(book('<h1>第一章</h1>'+BODY+'<h1>第二章</h1>'
            '<p>风吹过树梢。</p><p>云挡住了阳光。</p>'), 'zh-Hans', 'source')
        self.fill(bid)
        plan = volume_plan.view(self.store, bid)
        volume_plan.save(self.store, bid, dict(revision=plan['revision'], starts=[
            dict(at=plan['anchors'][0], title='上卷'), dict(at=plan['anchors'][1], title='下卷')]))
        upper, lower = editions.preview(self.store, bid)['volumes']
        preview = editions.preview(self.store, bid, upper['id'])
        self.change(bid, start=1, count=2, chapter=1)
        self.assertEqual(preview['revision'], editions.preview(self.store, bid, upper['id'])['revision'])
        bottom = self.publish(bid, editions.preview(self.store, bid, lower['id']), draft=True)
        self.assertEqual(len(paragraphs(editions.file_bytes(self.store, bottom))), 1)

    def test_refuse_missing_edge_illustration_and_non_whitespace_tail(self):
        rows = [(0, 'u', key, '') for key in 'abc']
        with self.assertRaises(Conflict):
            list(joined_publication.grouped(rows, [(0,'a','c')]))
        for middle in ('<figure><img src="i.png"/></figure>', '正文', '<p/>'):
            root = epub.xml(('<body><p>前文</p>'+middle+'<p>後文</p></body>').encode())
            original = epub.inner(root)
            with self.assertRaises(epub.EpubError):
                joined_publication.apply(root, [['a','b']], dict(a=root[0], b=root[-1]))
            self.assertEqual(epub.inner(root), original)

    def test_line_ending_is_only_hidden_at_the_join(self):
        bid = self.store.import_book(book('<p>风吹过<em>树梢。\n</em></p><p>　云挡住了阳光。\n</p>'),
                                     'zh-Hans', 'source')
        self.fill(bid)
        self.change(bid, count=2)
        edition = self.publish(bid, draft=True)
        first, = paragraphs(editions.file_bytes(self.store, edition))
        self.assertEqual(''.join(first.itertext()), '風吹過樹梢。\n　雲擋住了陽光。\n')
        item, = editions.read(self.store, edition)['items']
        self.assertEqual(native_reader._visible(item['source']), '風吹過樹梢。\n　雲擋住了陽光。\n')
        self.assertEqual(native_reader._visible(item['display']), '風吹過樹梢。　雲擋住了陽光。\n')

    def test_txt_keeps_physical_offsets_and_freezes_join_for_lookup(self):
        path = self.store.path/'測試.txt'
        raw = '第一卷 第一章\r\n　风吹过树梢。\r\n　云挡住了阳光。\r\n'.encode()
        path.write_bytes(raw)
        workshop = Workshop(self.store)
        batch, entry = wait(workshop, path)
        result = workshop.publish(batch, dict(title='測試', request_key=uid(), entries=[dict(id=entry, order=1)]))
        bid = result['entries'][0]['book']
        self.fill(bid)
        self.change(bid, start=1, count=2)
        edition = self.publish(bid, draft=True)
        page = native_reader.handle(self.store, 'editions', edition, dict(action='page', chapter=0))
        item = page['items'][1]
        self.assertEqual(item['target'], '　風吹過樹梢。　雲擋住了陽光。\n')
        self.change(bid, start=1, count=2, action='split')
        linked = native_reader.handle(self.store, 'editions', edition,
                                      dict(action='locate', chapter=0, anchor=item['id']))
        self.assertTrue(linked['available'] and linked['changed'])
        self.assertEqual(linked['id'], hierarchy.blocks(self.store, bid, 0)[2][1][0])
        self.assertEqual((self.store.path/(bid+'.txt')).read_bytes(), raw)


if __name__ == '__main__':
    unittest.main()
