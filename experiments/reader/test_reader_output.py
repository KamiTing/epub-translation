"""R03 唯讀路徑。所有書檔和測試書庫皆在暫存目錄內合成。"""
from dataclasses import replace
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / 'demo' if (ROOT / 'demo/core').is_dir() else ROOT
sys.path[:0] = [str(RUNTIME / 'core'), str(RUNTIME / 'tests')]

import epub
from reader_document import LINE, OBJECT, ReaderDocument, load_chapter
from reader_output import preview_epub, search, workspace
from store import Store, uid
from test_reader_images import image_book
from test_source_coverage import book


def read_preview(doc):
    files = epub.container(preview_epub(doc, '測試 & 驗收'))
    meta = epub.xml(files['EPUB/package.opf'])
    title = meta.find('.//{*}title').text
    body = epub.xml(files['EPUB/chapter.xhtml']).find('{*}body')
    return title, body


def paragraphs(body):
    return tuple((p.text or '') + ''.join(LINE+(br.tail or '') for br in p.findall('{*}br'))
                 for p in body.findall('{*}p'))


class OutputTests(unittest.TestCase):
    def test_retype_after_clearing_chapter(self):
        doc = ReaderDocument.from_paragraphs(['甲乙', '丙丁', '戊己'])
        empty = doc.replace(0, 8, '').after
        self.assertEqual(workspace(empty)[0]['sources'], [])
        rewritten = empty.replace(0, 0, '新句').after
        self.assertEqual(rewritten.sources_for(0, 2), tuple(o.source for o in doc.originals))
        self.assertEqual(workspace(rewritten)[0]['precision'], 'group')

    def test_verified_source_intervals_are_codepoints(self):
        doc = ReaderDocument.from_paragraphs(['晴。'], ['𠀀雨。天晴。'])
        piece, = doc.pieces
        ref = replace(piece.sources[0], start=3, end=6)
        doc = replace(doc, pieces=(replace(piece, sources=(ref,)),))
        source, = workspace(doc)[0]['sources']
        self.assertEqual((source['start'], source['end'], source['text']), (3, 6, '天晴。'))

    def test_rewrite_group_and_whitespace(self):
        before = ReaderDocument.from_paragraphs(['甲乙', '丙丁', '戊己'], ['山', '風', '海'])
        doc = before.replace(7, 1, '新𠀀\n下句').after
        rows = workspace(doc)
        self.assertEqual([(r['text'], r['start'], r['end']) for r in rows],
                         [('甲新𠀀', 0, 4), ('下句己', 5, 8)])
        for row in rows:
            self.assertEqual(row['precision'], 'group')
            self.assertEqual([ref['text'] for ref in row['sources']], ['山', '風', '海'])
        self.assertEqual(search(doc, '𠀀下'), [dict(start=2, end=6, text='𠀀\n下')])
        self.assertEqual(search(doc, '丙丁'), [])
        title, body = read_preview(doc)
        self.assertIn('單章試閱・第 1 版', title)
        self.assertEqual(paragraphs(body), doc.paragraphs)
        self.assertEqual(before.text, '甲乙\n丙丁\n戊己')

    def test_blank_paragraphs_and_escaped_text(self):
        doc = ReaderDocument.from_paragraphs(['', '  甲\t\n\n<字> &  ', '', '', ''])
        rows = workspace(doc)
        self.assertEqual(tuple(r['text'] for r in rows), doc.paragraphs)
        self.assertEqual(rows[-1]['sources'], [])
        self.assertEqual(rows[-1]['start'], rows[-1]['end'])
        _, body = read_preview(doc)
        self.assertEqual(paragraphs(body), doc.paragraphs)
        self.assertEqual(len(body.findall('.//{*}br')), 2)
        empty = doc.replace(0, doc.to_utf16(len(doc.text)), '').after
        self.assertEqual(paragraphs(read_preview(empty)[1]), ('',))

    def test_utf16_search_normalization_and_overlaps(self):
        doc = ReaderDocument.from_paragraphs(['𠀀Ａ e\u0301\nﬃ', '雨雨雨', '👩‍💻'])
        self.assertEqual(search(doc, 'aÉffi'), [dict(start=2, end=8, text='Ａ e\u0301'+LINE+'ﬃ')])
        self.assertEqual(search(doc, '雨雨'), [dict(start=9, end=11, text='雨雨'),
                                              dict(start=10, end=12, text='雨雨')])
        self.assertEqual(search(doc, '雨 👩‍💻'), [dict(start=11, end=18, text='雨\n👩‍💻')])
        for query in (' ', 'f', '👩', 'e'):
            self.assertEqual(search(doc, query), [])


class SnapshotOutputTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.store = Store(self.path)
        self.addCleanup(self.store.db.close)

    def selected(self, bid):
        for unit in self.store.units(bid, 0)['items']:
            self.store.revision(unit, unit['source_text'], '隔離驗收', select=True)
        self.store.db.close()
        return load_chapter(self.path, bid, 0)

    def test_retype_at_imported_first_and_last_paragraph(self):
        data = book('<p>甲乙</p><p>丙丁</p><p>戊己</p>')
        doc = self.selected(self.store.import_book(data, 'ja', 'source'))
        for index, start in ((0, 0), (2, 6)):
            with self.subTest(index=index):
                empty = doc.replace(start, start+2, '').after
                rewritten = empty.replace(start, start, '新').after
                self.assertEqual(rewritten.sources_for(start, start+1), (doc.originals[index].source,))
                self.assertEqual(workspace(rewritten)[index]['precision'], 'exact')

    def test_across_units_and_window(self):
        bid = self.store.import_book(book('<p>重複</p>'*43), 'ja', 'source')
        doc = self.selected(bid)
        self.assertNotEqual(doc.originals[39].unit, doc.originals[40].unit)
        new = doc.replace(118, 121, '亮𠀀\n光').after
        rows = workspace(new)
        self.assertEqual(tuple(row['text'] for row in rows), new.paragraphs)
        self.assertEqual([s['block'] for s in rows[39]['sources']],
                         [o.source.block for o in doc.originals[39:41]])
        self.assertEqual(search(new, '亮𠀀光'), [dict(start=118, end=123, text='亮𠀀\n光')])
        self.assertEqual(len(search(new, '重複')), 41)
        self.assertEqual(paragraphs(read_preview(new)[1]), new.paragraphs)
        self.assertEqual(load_chapter(self.path, bid, 0), doc)

    def test_crlf_txt(self):
        from series_workshop import Workshop
        from test_series_sources import wait
        path = self.path / '合成.txt'
        path.write_bytes('第一章\r\n　霧起，\r\n　燈亮。\r\n　歸航。\r\n'.encode())
        workshop = Workshop(self.store)
        batch, entry = wait(workshop, path)
        project = workshop.publish(batch, dict(title='合成', request_key=uid(),
                                              entries=[dict(id=entry, order=1)]))
        doc = self.selected(project['entries'][0]['book'])
        new = doc.replace(6, 8, LINE+'散，').after
        self.assertEqual(new.text, '第一章\n　霧'+LINE+'散，\n　燈亮。\n　歸航。')
        self.assertEqual(search(new, '霧散')[0]['text'], '霧'+LINE+'散')
        self.assertEqual(paragraphs(read_preview(new)[1]), new.paragraphs)

    def test_same_ruby_base_keep_distinct_readings(self):
        data = book('<p>前<ruby>霧<rt>きり</rt></ruby>中<br/>'
                    '<ruby>霧<rt>む</rt></ruby><b>尾</b>後</p>')
        doc = self.selected(self.store.import_book(data, 'ja', 'source'))
        new = doc.replace(0, 1, '𠀀\n霧').after
        self.assertIn('注音', workspace(new)[1]['protected'])
        _, body = read_preview(new)
        self.assertEqual([r.text for r in body.findall('.//{*}rt')], ['きり', 'む'])
        self.assertEqual(body.find('.//{*}b').text, '尾')
        self.assertEqual(body.find('.//{*}b').tail, '後')
        self.assertEqual(len(body.findall('.//{*}br')), 1)
        self.assertEqual(search(new, 'きり'), [])
        with self.assertRaisesRegex(ValueError, '行內格式與現稿位置不符'):
            preview_epub(replace(new, protected=new.protected[1:]))

    def test_refuse_links_notes(self):
        data = book('<p>甲<a href="#n">連結</a><a epub:type="noteref" href="#n">一</a></p>'
                    '<p id="n">附註</p>')
        doc = self.selected(self.store.import_book(data, 'ja', 'source'))
        with self.assertRaisesRegex(ValueError, '連結、註腳'):
            preview_epub(doc)

    def test_refuse_images(self):
        doc = self.selected(self.store.import_book(image_book(), 'ja', 'source'))
        self.assertGreaterEqual(''.join(r['text'] for r in workspace(doc)).count(OBJECT), 3)
        with self.assertRaisesRegex(ValueError, '插圖'):
            preview_epub(doc)

    def test_missing_has_source_but_no_fallback_text(self):
        bid = self.store.import_book(book('<p>原句</p>'), 'ja', 'source')
        self.store.db.close()
        doc = load_chapter(self.path, bid, 0)
        row, = workspace(doc)
        self.assertEqual(row['text'], OBJECT)
        self.assertEqual(row['sources'][0]['text'], '原句')
        self.assertEqual(row['sources'][0]['status'], 'missing')
        self.assertEqual(row['precision'], 'none')
        self.assertEqual(search(doc, '原句'), [])
        with self.assertRaisesRegex(ValueError, '缺稿'):
            preview_epub(doc)


if __name__ == '__main__':
    unittest.main()
