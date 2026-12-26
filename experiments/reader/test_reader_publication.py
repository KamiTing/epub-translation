"""R06 單章試閱。只使用暫存目錄裡的自寫文字、合成 EPUB 與獨立存檔。"""
from dataclasses import replace
from io import BytesIO
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / 'demo' if (ROOT / 'demo/core').is_dir() else ROOT
sys.path[:0] = [str(RUNTIME / 'core'), str(RUNTIME / 'tests')]

import epub
from reader_document import LINE, OBJECT, ReaderDocument, load_chapter
from reader_history import HistoryConflict, ReaderHistory
import reader_publication as publication
from reader_sample import make_source
from store import Store
from test_reader_images import image_book, PNG
from test_source_coverage import book


def visible(node):
    """從輸出的 XHTML 重讀底字與物件座標，注音另驗。"""
    text = node.text or ''
    for child in node:
        tag = epub.local(child)
        if tag == 'img':
            text += OBJECT
        elif tag == 'br':
            text += LINE
        elif tag not in ('rt', 'rp'):
            text += visible(child)
        text += child.tail or ''
    return text


def paragraphs(body, side):
    return tuple(visible(p) for p in body.findall(f'.//{{*}}p[@class="{side}"]'))


def edit(start, end, old, replacement):
    return dict(start=start, end=end, old=old, replacement=replacement)


class PublicationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.source, self.work = base/'source', base/'work'
        self.folder = self.work/'editions'
        self.h = ReaderHistory(self.work/'reader.sqlite')
        self.addCleanup(self.h.close)
        self.key = 'sample', 0
        self.title = '單章 & 試閱'
        self.resources = None

    def plain(self):
        doc = ReaderDocument.from_paragraphs(['甲乙', '丙丁', '戊己', '庚辛'], ['山', '風', '海', '風'])
        return self.h.init(replace(doc, book=self.key[0]))

    def imported(self, data=None):
        if data is None:
            bid = make_source(self.source)
        else:
            store = Store(self.source)
            try:
                bid = store.import_book(data, 'ja', 'source')
                for unit in store.units(bid, 0)['items']:
                    store.revision(unit, '譯'+unit['source_text'], '試閱驗收', select=True)
            finally:
                store.db.close()
        self.key = bid, 0
        doc = load_chapter(self.source, *self.key)
        digest = publication.freeze_source(self.source, bid, self.work)
        self.resources = self.work/'publication.epub', digest
        return self.h.init(doc)

    def preview(self, version=0, bilingual=False):
        return publication.preview(self.h, *self.key, version, self.title, bilingual, self.resources)

    def export(self, plan):
        return Path(publication.export(self.h, *self.key, plan['version'], self.title,
                                       self.folder, plan['token'], plan['bilingual'], self.resources))

    def read(self, plan):
        files = epub.container(self.export(plan).read_bytes())
        package = epub.xml(files['EPUB/package.opf'])
        self.assertEqual(package.get('version'), '3.0')
        self.assertIn('雙語' if plan['bilingual'] else '單語', package.find('.//{*}title').text)
        self.assertEqual(package.find('.//{*}identifier').text, 'reader-preview-'+plan['token'])
        return epub.xml(files['EPUB/chapter.xhtml']).find('{*}body'), files

    def test_three_to_two_preserves_order_and_repeated_original(self):
        self.plain()
        self.h.commit(*self.key, 'rewrite', 0, [edit(7, 1, '乙\n丙丁\n戊', '新𠀀\n後 & <文>'+LINE)])
        current = self.h.read(*self.key)
        self.assertEqual(current.paragraphs, ('甲新𠀀', '後 & <文>'+LINE+'己', '庚辛'))
        mono, dual = self.preview(1), self.preview(1, True)
        self.assertEqual((dual['originals'], dual['paragraphs']), (4, 3))
        self.assertTrue(any('整組' in warning for warning in dual['warnings']))
        self.assertNotEqual(mono['token'], dual['token'])
        body, _ = self.read(mono)
        self.assertEqual(paragraphs(body, 'source'), ())
        self.assertEqual(paragraphs(body, 'translation'), current.paragraphs)
        body, _ = self.read(dual)
        self.assertEqual(paragraphs(body, 'source'), ('山', '風', '海', '風'))
        self.assertEqual(paragraphs(body, 'translation'), current.paragraphs)
        group, trailing = body.findall('{*}div')
        self.assertEqual([visible(p) for p in group], ['山', '風', '海', *current.paragraphs[:2]])
        self.assertEqual([visible(p) for p in trailing], ['風', '庚辛'])
        self.assertEqual(self.h.read(*self.key), current)

    def test_old_join_applied_once_in_isolated_copy(self):
        doc = self.imported()
        # 修改合成來源，證明預覽與匯出都只讀先前確認的試讀副本。
        (self.source/(doc.book+'.epub')).write_bytes(b'changed')
        plan = self.preview(0, True)
        self.assertEqual((plan['originals'], plan['paragraphs']), (45, 44))
        body, _ = self.read(plan)
        self.assertEqual(paragraphs(body, 'source'), tuple(o.text for o in doc.originals))
        self.assertEqual(paragraphs(body, 'translation'), doc.paragraphs)
        self.assertEqual([visible(p) for p in body[2]],
                         [doc.originals[2].text, doc.originals[3].text, doc.paragraphs[2]])

    def test_deletion_keeps_original_and_blank_without_borrowing_next_paragraph(self):
        self.plain()
        self.h.commit(*self.key, 'delete', 0, [edit(3, 5, '丙丁', '')])
        plan = self.preview(1, True)
        self.assertTrue(any('缺譯' in warning for warning in plan['warnings']))
        body, _ = self.read(plan)
        self.assertEqual(paragraphs(body, 'translation'), ('甲乙', '', '戊己', '庚辛'))
        self.assertEqual(paragraphs(body, 'source'), ('山', '風', '海', '風'))
        self.assertEqual([visible(p) for p in body[1]], ['風'])
        self.assertEqual([visible(p) for p in body[2]], [''])

    def test_old_file_unchanged_even_after_restore_and_name_collision(self):
        original = self.plain()
        first = self.preview()
        with patch.object(publication, 'uuid4') as ident:
            ident.return_value.hex = 'abcdef1234'
            path = self.export(first)
            saved = path.read_bytes()
            with self.assertRaises(FileExistsError):
                self.export(first)
        self.h.commit(*self.key, 'edit', 0, [edit(0, 1, '甲', '新')])
        new = self.h.read(*self.key)
        body, _ = self.read(self.preview(1))
        self.assertEqual(paragraphs(body, 'translation'), new.paragraphs)
        self.h.commit(*self.key, 'restore', 1, kind='restore', target=0)
        self.assertEqual(self.h.read(*self.key).paragraphs, original.paragraphs)
        self.assertEqual(self.h.read(*self.key, 1), new)
        with self.assertRaises(HistoryConflict):
            self.export(dict(first, version=2))
        self.assertEqual(path.read_bytes(), saved)
        self.assertEqual(len(list(self.folder.iterdir())), 2)

    def test_stale_preview_refuses_text_layout_title_and_mode_changes(self):
        self.plain()
        first = self.preview()
        with self.assertRaises(HistoryConflict):
            self.export(dict(first, bilingual=True))
        self.title += '變更'
        with self.assertRaises(HistoryConflict):
            self.export(first)
        self.title = self.title[:-2]
        self.h.commit(*self.key, 'join', 0, [edit(2, 3, '\n', '')])
        self.assertEqual(self.h.read(*self.key).text_version, 0)
        with self.assertRaises(HistoryConflict):
            self.export(first)
        with self.assertRaises(HistoryConflict):
            self.export(dict(first, version=1))
        joined = self.preview(1)
        self.h.commit(*self.key, 'edit', 1, [edit(0, 1, '甲', '新')])
        with self.assertRaises(HistoryConflict):
            self.export(joined)
        self.assertFalse(self.folder.exists())

    def test_second_writer_stages_during_export(self):
        self.plain()
        plan = self.preview()
        other = ReaderHistory(self.work/'reader.sqlite')
        self.addCleanup(other.close)
        archive = publication._archive

        def interleave(*args):
            result = archive(*args)
            other.stage(*self.key, 'typing', 0, [edit(0, 0, '', '字')])
            return result

        with patch.object(publication, '_archive', interleave), self.assertRaisesRegex(HistoryConflict, '暫存'):
            self.export(plan)
        with self.assertRaisesRegex(HistoryConflict, '暫存'):
            self.preview()
        self.assertEqual(other.recover(*self.key)[0]['command'], 'typing')
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_raster_occurrences_and_bytes_only_once_in_package(self):
        doc = self.imported(image_book(active=True))
        pos = doc.text.index('Illustration')
        self.h.commit(*self.key, 'caption', 0, [edit(pos, pos+12, 'Illustration', '新圖說')])
        current = self.h.read(*self.key)
        for mode in (False, True):
            with self.subTest(bilingual=mode):
                body, files = self.read(self.preview(1, mode))
                self.assertEqual(paragraphs(body, 'translation'), current.paragraphs)
                self.assertEqual(paragraphs(body, 'source'), tuple(o.text for o in doc.originals) if mode else ())
                images = body.findall('.//{*}img')
                self.assertEqual([i.get('alt') for i in images], ['Standalone', '書內插圖', 'Test illustration'])
                self.assertEqual([i.get('class') for i in images], ['standalone', 'standalone', None])
                self.assertEqual(len({i.get('id') for i in images}), 3)
                resource, = {'EPUB/'+i.get('src') for i in images}
                self.assertEqual(files[resource], PNG)
                self.assertEqual([p for p in files if '/images/' in p], [resource])
                self.assertFalse(any(p.endswith('.svg') for p in files))

    def test_same_side_note_backlink_ruby_and_internal_link(self):
        self.imported(book(
            '<p id="p">原<ruby>港<rt>みなと</rt></ruby><br/>文'
            '<a id="r" epub:type="noteref" href="#n">一</a>末</p>'
            '<aside id="n" epub:type="footnote"><p>附註<a href="#r" epub:type="backlink">返</a></p></aside>'
            '<p>尾<a href="#p">回正文</a></p>'))
        self.h.commit(*self.key, 'revise', 0, [edit(0, 2, '譯原', '新𠀀稿')])
        kind = '{http://www.idpf.org/2007/ops}type'
        for mode in (False, True):
            with self.subTest(bilingual=mode):
                body, _ = self.read(self.preview(1, mode))
                sides = ['translation', 'source'] if mode else ['translation']
                self.assertEqual(paragraphs(body, 'translation'),
                                 ('新𠀀稿港'+LINE+'文一末', '譯附註返', '譯尾回正文'))
                self.assertEqual(paragraphs(body, 'source'), ('原港'+LINE+'文一末', '附註返', '尾回正文') if mode else ())
                for side in sides:
                    main, note, last = body.findall(f'.//{{*}}p[@class="{side}"]')
                    ref, back, link = (p.find('.//{*}a') for p in (main, note, last))
                    self.assertEqual(main.find('.//{*}rt').text, 'みなと')
                    self.assertEqual((ref.get(kind), note.get(kind), back.get(kind)),
                                     ('noteref', 'footnote', 'backlink'))
                    self.assertEqual(ref.get('href'), '#'+note.get('id'))
                    self.assertEqual(back.get('href'), '#'+ref.get('id'))
                    self.assertEqual(link.get('href'), '#'+main.get('id'))

    def test_missing_or_changed_resource_refuses_export(self):
        self.imported(image_book())
        plan = self.preview(0, True)
        path, digest = self.resources
        with self.assertRaises(FileExistsError):
            publication.freeze_source(self.source, self.key[0], self.work)
        self.assertEqual(epub.digest(path.read_bytes()), digest)
        path.write_bytes(image_book(active=True))
        with self.assertRaisesRegex(HistoryConflict, '資源已變更'):
            self.export(plan)
        self.resources = path, epub.digest(path.read_bytes())
        with self.assertRaisesRegex(ValueError, '版本不符'):
            self.preview()
        self.resources = None
        with self.assertRaisesRegex(ValueError, '缺少原書'):
            self.preview()
        self.assertFalse(self.folder.exists())

    def test_resource_changed_between_render_and_publish(self):
        self.imported(image_book())
        plan = self.preview()
        path, _ = self.resources
        archive = publication._archive

        def interleave(*args):
            result = archive(*args)
            path.write_bytes(b'changed')
            return result

        with patch.object(publication, '_archive', interleave), self.assertRaisesRegex(HistoryConflict, '資源已變更'):
            self.export(plan)
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_active_asset_disguised_as_png(self):
        files = epub.container(image_book())
        files['OEBPS/images/picture.png'] = b'<svg><script>ignore()</script></svg>'
        stream = BytesIO()
        with ZipFile(stream, 'w') as archive:
            for name, data in files.items():
                archive.writestr(name, data)
        self.imported(stream.getvalue())
        with self.assertRaisesRegex(ValueError, '圖檔格式'):
            self.preview(0, True)

    def test_ambiguous_destination_after_split(self):
        doc = self.imported(book('<p>前<a href="#n">注</a></p><p id="n">註文</p>'))
        self.preview(0, True)
        pos = doc.text.index('註文')+1
        self.h.commit(*self.key, 'split', 0, [edit(pos, pos, '', '\n')])
        with self.assertRaisesRegex(ValueError, '唯一'):
            self.preview(1, True)

    def test_duplicate_id_does_not_pick_first_match(self):
        self.imported(book('<p>前<a href="#n">注</a></p><p id="n">甲</p><p id="n">乙</p>'))
        with self.assertRaisesRegex(ValueError, '唯一'):
            self.preview()

    def test_external_link_never_leaves_archive(self):
        self.imported(book('<p>前<a href="https://example.invalid/page#n">外部</a>後</p>'))
        with self.assertRaisesRegex(ValueError, '無效的 EPUB 資源路徑'):
            self.preview()


if __name__ == '__main__':
    unittest.main()
