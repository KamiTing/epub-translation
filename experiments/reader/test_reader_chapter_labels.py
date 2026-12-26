"""Author numbering must survive import, matching, trial selection and publication."""
from contextlib import closing
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from test_reader_whole_publication import fixture
import chapter_labels
import epub
import manuscript
import parallel_match
from reader_session import Session, prepare
import series_source
from series_workshop import layout_settings
from store import Store
import txt_source


def contents(file):
    with ZipFile(file) as z:
        root = epub.xml(z.read('EPUB/nav.xhtml'))
        return [node.text for node in root.findall('.//{*}a')]


class ChapterLabels(unittest.TestCase):
    def test_source_order_and_repeated_markers(self):
        labels = ['0', '00', '1.5　橋', '.5', 'xx', '第ＸＸ話　夜', 'xx.5　回信', '０２・朝',
                  '第00章　冬', '第 1.5 話　雨', '００３５　港', '００３６　海', 'xx']
        body = ''.join(f'<p>{t}</p><p>月が昇った。</p>' for t in labels)
        scan = series_source.scan(fixture([body]))
        self.assertEqual([c['title'] for c in scan['chapters']], labels)
        with TemporaryDirectory() as temp:
            file = Path(temp)/'source.txt'
            raw = ''.join(t+'\n月が昇った。\n' for t in labels).encode()
            file.write_bytes(raw)
            scan = manuscript.build(manuscript.filename(file), raw, title='來源')
            self.assertEqual([c['title'] for c in scan['chapters']], labels)
            data, _ = manuscript.render(file, scan, layout_settings(scan, {}), '成品', 'test')
            self.assertEqual(contents(BytesIO(data)), labels)
            self.assertEqual(txt_source.extract(data), raw)

    def test_quantity_or_prose_is_not_a_heading(self):
        for line in ('3.14', '4.5 秒後', '2026-12-24', '12:30', '2026 年', '5 km', '1.5km',
                     '　00　縮排', '0.5　公里', '10　人が歩いている。', 'XXL', 'xxxxxx。'):
            with self.subTest(line=line):
                self.assertFalse(chapter_labels.heading(line))
                self.assertIsNone(txt_source.heading(line))

    def test_alignment_retains_significant_punctuation_and_zeros(self):
        left = ['0', '00', '.5', '1.5', '15', 'xx']
        right = ['第ＸＸ話', '第１５章', '第１．５章', '．５', '００', '０']
        def rows(titles):
            return [dict(id=i, title=t) for i, t in enumerate(titles)]
        results = parallel_match.sections(rows(left), rows(right))
        self.assertEqual([[v['section'] for v in row['options']] for row in results],
                         [[i] for i in reversed(range(len(right)))])
        self.assertEqual(chapter_labels.translated('xx.5　回信', 'XX.5 歸信'), 'xx.5　歸信')
        self.assertEqual(chapter_labels.translated('第０話　潮', '第1章 潮聲'), '第０話　潮聲')
        self.assertEqual(chapter_labels.translated('００', '第1章'), '００')

    def test_translated_subtitle_and_nonzero_excerpt(self):
        original = ['００　港', '1.5　橋', 'xx　海']
        translations = dict(zip(original, ['00 晨港', '1.5　橋頭', 'XX　外海']))
        expected = ['００　晨港', '1.5　橋頭', 'xx　外海']
        with TemporaryDirectory() as temp:
            root = Path(temp)
            store = Store(root/'source')
            try:
                book = store.import_book(fixture([f'<h1>{t}</h1><p>月が昇った。</p>' for t in original]),
                                         'ja', 'source')
                for i in range(len(original)):
                    for unit in store.units(book, i)['items']:
                        target = translations.get(unit['source_text'], '月亮升起了。')
                        store.revision(unit, target, '試寫', select=True)
            finally:
                store.db.close()
            prepare(root/'all', root/'source', book)
            with closing(Session(root/'all')) as s:
                self.assertEqual([c['title'] for c in s.request('start')['chapters']], expected)
                args = dict(chapter=0, formal=False, bilingual=False, expected=0)
                plan = s.request('bookPreview', **args)
                result = s.request('bookExport', token=plan['token'], **args)
                self.assertEqual(contents(result['path']), expected)
            prepare(root/'one', root/'source', book, [1])
            metadata = root/'one/book.json'
            old = dict(json.loads(metadata.read_bytes()), title='潮汐　試讀第 48 章')
            metadata.write_bytes(json.dumps(old).encode())
            with closing(Session(root/'one')) as s:
                start = s.request('start')
                self.assertEqual(start['title'], '潮汐')
                self.assertEqual(start['chapters'], [dict(index=1, title=expected[1])])
                self.assertEqual(start['page']['chapter'], 1)
            self.assertEqual(json.loads(metadata.read_bytes()), old)
