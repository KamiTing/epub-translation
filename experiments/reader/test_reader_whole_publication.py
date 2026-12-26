"""只用自寫的多章 EPUB 經原匯入、選稿及閱讀器存檔，再從生成的 EPUB 反向驗證。"""
from contextlib import closing
from dataclasses import replace
from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from zipfile import ZipFile, ZIP_STORED

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / 'demo' if (ROOT / 'demo/core').is_dir() else ROOT
sys.path[:0] = [str(RUNTIME / 'core'), str(RUNTIME / 'tests')]

import epub
from reader_document import load_chapter, LINE, OBJECT
from reader_history import HistoryConflict, ReaderHistory
from reader_publication import freeze_source
from reader_publication_resources import TYPE
import reader_whole_publication as whole
import series_source
from store import Store
from test_reader_images import PNG
from test_reader_publication import edit, paragraphs, visible


TITLE = '潮汐手記 & 渡口'
PATHS = ('text/a.xhtml', 'notes/b.xhtml', 'end.xhtml')
PAGES = (
    '<p>甲乙</p><p>丙丁</p><p>戊己</p>'
    '<p id="same">海<ruby>風<rt>かぜ</rt></ruby><br/>渡船'
    '<a id="r" epub:type="noteref" role="doc-noteref" href="../notes/b.xhtml#fn">一</a>。</p>'
    '<p>看<a href="../notes/b.xhtml#same">對岸</a>與<a href="../end.xhtml#same">回程</a>。'
    '<img src="../art.png" alt="船票"/>尾</p>',
    '<p id="same">碼頭<a id="r" href="../text/a.xhtml#same">回港</a></p>'
    '<aside id="fn" epub:type="footnote" role="doc-footnote">'
    '<p>小島<a epub:type="backlink" role="doc-backlink" href="../text/a.xhtml#r">返</a></p></aside>'
    '<p><img src="../art.png" alt="碼頭圖"/></p><p>船影</p>',
    '<p id="same">返航</p><p>末班船</p>',
)


def fixture(pages=PAGES):
    stream = BytesIO()
    with ZipFile(stream, 'w') as z:
        z.writestr('mimetype', 'application/epub+zip')
        z.writestr('META-INF/container.xml', '<container><rootfiles><rootfile full-path="OPS/book.opf"/>'
                   '</rootfiles></container>')
        manifest, spine = [], []
        for i, body in enumerate(pages):
            path = PATHS[i]
            manifest.append(f'<item id="s{i}" href="{path}" media-type="application/xhtml+xml"/>')
            spine.append(f'<itemref idref="s{i}"/>')
            z.writestr('OPS/'+path, '<html xmlns="http://www.w3.org/1999/xhtml" '
                       'xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="ja">'
                       f'<head><title>渡口 {i+1}</title></head><body>{body}</body></html>')
        z.writestr('OPS/art.png', PNG)
        z.writestr('OPS/book.opf', '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" '
                   'unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
                   '<dc:identifier id="id">urn:reader:estuary</dc:identifier><dc:title>潮汐手記</dc:title>'
                   '<dc:creator>試寫者</dc:creator><dc:language>ja</dc:language></metadata>'
                   f'<manifest>{"".join(manifest)}<item id="art" href="art.png" media-type="image/png"/>'
                   f'</manifest><spine page-progression-direction="rtl">{"".join(spine)}</spine></package>')
    return stream.getvalue()


def prepare(work, pages=PAGES, *, limit=None, omit=None, change=None):
    source = work/'source'
    store = Store(source)
    try:
        book = store.import_book(fixture(pages), 'ja', 'source')
        toc = json.loads(store.db.execute('SELECT chapters FROM books WHERE id=?', (book,)).fetchone()[0])
        chapters = [dict(index=row['id'], title=f'渡口 {row["id"]+1}') for row in toc][:limit]
        for row in chapters:
            for i, unit in enumerate(store.units(book, row['index'])['items']):
                if (row['index'], i) != omit:
                    store.revision(unit, '譯'+unit['source_text'], '整書驗收', select=True)
    finally:
        store.db.close()
    with closing(ReaderHistory(work/'reader.sqlite')) as h:
        for row in chapters:
            doc = load_chapter(source, book, row['index'])
            h.init(change(doc) if change else doc)
    resources = work/'publication.epub', freeze_source(source, book, work)
    return book, chapters, resources


def rewrite(h, book):
    text = h.read(book, 0).text
    a, b = text.index('乙'), text.index('己')
    h.commit(book, 0, '三對二', 0, [edit(a, b, text[a:b], '新𠀀\n後 & <文>'+LINE)])


class WholePublicationTests(unittest.TestCase):
    def sample(self, pages=PAGES, **kwargs):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.book, self.chapters, self.resources = prepare(self.work, pages, **kwargs)
        self.h = ReaderHistory(self.work/'reader.sqlite')
        self.addCleanup(self.h.close)

    def render(self, bilingual=True, token=None, title=TITLE, chapters=None):
        return whole.render(self.h, self.book, self.chapters if chapters is None else chapters,
                            title, bilingual, self.resources, token=token)

    def recheck(self, preview):
        with self.h._transaction(True):
            whole.recheck(self.h, self.book, preview, self.resources)

    def test_upright_number_is_remapped_but_unknown_attributes_stay_blocked(self):
        def pages(attrs):
            return (PAGES[0].replace('甲乙', f'甲<span {attrs}>10</span>乙'), *PAGES[1:])

        self.sample(pages('class="tcy"'))
        for bilingual in (False, True):
            _, data = self.render(bilingual)
            with ZipFile(BytesIO(data)) as archive:
                spans = [span for path in archive.namelist() if path.endswith('.xhtml')
                         for span in epub.xml(archive.read(path)).findall('.//{*}span')]
                self.assertEqual([(dict(s.attrib), s.text) for s in spans],
                                 [({'class': 'workshop-tcy'}, '10')] * (2 if bilingual else 1))
                self.assertIn(b'.workshop-tcy', archive.read('EPUB/style.css'))
        self.sample(pages('class="tcy" style="color:red"'))
        with self.assertRaisesRegex(ValueError, '行內格式'):
            self.render()

    def test_whole_book_both_modes_cross_references_images_and_three_to_two(self):
        self.sample()
        rewrite(self.h, self.book)
        docs = [self.h.read(self.book, row['index']) for row in self.chapters]
        self.assertEqual(docs[0].paragraphs[:2], ('譯甲新𠀀', '後 & <文>'+LINE+'己'))
        self.assertEqual(docs[0].paragraphs[2:], ('譯海風'+LINE+'渡船一。', '譯看對岸與回程。'+OBJECT+'尾'))
        self.assertEqual(docs[1].paragraphs[-2:], ('', OBJECT+'譯船影'))
        for mode in (False, True):
            with self.subTest(bilingual=mode):
                summary, data = self.render(mode)
                self.recheck(summary)
                # 圖前保留一個空段。第一章的三對二不能被全書總段數抵消。
                self.assertEqual((summary['originals'], summary['paragraphs']), (10, 10))
                self.assertEqual([(r['originals'], r['paragraphs']) for r in summary['chapters']],
                                 [(5, 4), (3, 4), (2, 2)])
                self.assertEqual(epub.digest(data), summary['sha256'])
                self.assertEqual(summary['publication']['illustrations'], 2)
                self.assertEqual(summary['publication']['links'], 10 if mode else 5)
                self.assertTrue(any('整組' in w for w in summary['warnings']))
                with ZipFile(BytesIO(data)) as z:
                    self.assertEqual((z.namelist()[0], z.infolist()[0].compress_type), ('mimetype', ZIP_STORED))
                files = epub.container(data)
                _, opf, _, spine = series_source.package(files)
                self.assertEqual(opf.get('version'), '3.0')
                self.assertEqual(opf.find('{*}spine').get('page-progression-direction'), 'rtl')
                self.assertEqual(opf.find('.//{*}creator').text, '試寫者')
                self.assertEqual(opf.find('.//{*}title').text, TITLE+('（雙語）' if mode else '（單語）'))
                paths = [s['path'] for s in spine]
                self.assertEqual(paths, ['EPUB/'+c['output'] for c in summary['chapters']])
                nav = epub.xml(files['EPUB/nav.xhtml']).findall('.//{*}a')
                self.assertEqual([(n.text, 'EPUB/'+n.get('href')) for n in nav],
                                 [(row['title'], path) for row, path in zip(self.chapters, paths, strict=True)])
                bodies = [epub.xml(files[path]).find('{*}body') for path in paths]
                for doc, body in zip(docs, bodies, strict=True):
                    self.assertEqual(paragraphs(body, 'translation'), doc.paragraphs)
                    expected = tuple(o.text.replace('海風渡船', '海風'+LINE+'渡船') for o in doc.originals)
                    self.assertEqual(paragraphs(body, 'source'), expected if mode else ())
                first_group = [visible(p) for p in bodies[0][0]]
                self.assertEqual(first_group, (['甲乙', '丙丁', '戊己'] if mode else [])+list(docs[0].paragraphs[:2]))
                images = [n for body in bodies for n in body.findall('.//{*}img')]
                self.assertEqual([(n.get('alt'), n.get('class')) for n in images],
                                 [('船票', None), ('碼頭圖', 'standalone')])
                self.assertEqual([n.getparent().get('class') for n in images], ['translation']*2)
                name, = {n.get('src') for n in images}
                self.assertEqual(files['EPUB/'+name], PNG)
                self.assertEqual([p for p in files if '/images/' in p], ['EPUB/'+name])
                for side in (['source', 'translation'] if mode else ['translation']):
                    a, b, c = [body.findall(f'.//{{*}}p[@class="{side}"]') for body in bodies]
                    main, links = a[-2:]
                    call = main.find('{*}a')
                    note = b[1]
                    back = note.find('{*}a')
                    self.assertEqual(main.find('.//{*}rt').text, 'かぜ')
                    if side == 'source':
                        self.assertEqual((main.get('lang'), main.get(series_source.XML_LANG)), ('ja', 'ja'))
                    self.assertEqual((call.get(TYPE), note.get(TYPE), back.get(TYPE)),
                                     ('noteref', 'footnote', 'backlink'))
                    self.assertEqual((call.get('role'), note.get('role'), back.get('role')),
                                     ('doc-noteref', 'doc-footnote', 'doc-backlink'))
                    for i, ref, j, target in [(0, call, 1, note), (1, back, 0, call),
                                              (0, links[0], 1, b[0]), (0, links[1], 2, c[0]),
                                              (1, b[0][0], 0, main)]:
                        self.assertEqual(series_source.reference(paths[i], ref.get('href')),
                                         (paths[j], target.get('id')))

    def test_preview_stable_after_reopen_and_rejects_different_mode_title_and_members(self):
        self.sample()
        plan, data = self.render()
        with closing(ReaderHistory(self.work/'reader.sqlite')) as reopened:
            self.assertEqual(whole.render(reopened, self.book, plan['chapters'], TITLE, True,
                                          self.resources, token=plan['token']), (plan, data))
        for options in (dict(bilingual=False), dict(title=TITLE+'改'),
                        dict(chapters=[self.chapters[0], dict(self.chapters[1], title='異動'), self.chapters[2]]),
                        dict(chapters=self.chapters[:2]), dict(chapters=self.chapters[::-1]),
                        dict(chapters=self.chapters+[self.chapters[-1]])):
            with self.subTest(options=options), self.assertRaises(HistoryConflict):
                self.render(token=plan['token'], **options)

    def test_pending_and_late_change_in_other_chapter_block_render_and_publication(self):
        self.sample()
        plan, _ = self.render()
        with closing(ReaderHistory(self.work/'reader.sqlite')) as other:
            change = [edit(3, 4, '\n', '')]
            other.stage(self.book, 2, '合段', 0, change)
            for action in (lambda: self.recheck(plan), self.render):
                with self.assertRaisesRegex(HistoryConflict, '暫存'):
                    action()
            other.discard('合段')
            # 另章在章首插入換段，保留原有段落的唯一對應。
            other.commit(self.book, 2, '換段', 0, [edit(0, 0, '', '\n')])
            self.assertEqual(other.read(self.book, 2).text_version, 0)
            with self.assertRaises(HistoryConflict):
                self.recheck(plan)
            with self.assertRaises(HistoryConflict):
                self.render(token=plan['token'])
            current, _ = self.render()
            other.commit(self.book, 2, '改字', 1, [edit(1, 2, '譯', '改')])
            with self.assertRaises(HistoryConflict):
                self.render(token=current['token'])
            other.commit(self.book, 2, '還原', 2, kind='restore', target=0)
            with self.assertRaises(HistoryConflict):
                self.render(token=plan['token'])

    def test_replaced_frozen_source_refuses_render_and_final_recheck(self):
        self.sample()
        plan, _ = self.render()
        path = self.resources[0]
        path.write_bytes(fixture([PAGES[0], PAGES[1], PAGES[2].replace('返航', '換船')]))
        for action in (lambda: self.render(token=plan['token']), lambda: self.recheck(plan)):
            with self.assertRaisesRegex(HistoryConflict, '原書資源'):
                action()
        self.resources = path, epub.digest(path.read_bytes())
        with self.assertRaisesRegex(ValueError, '版本不符'):
            self.render()
        self.resources = None
        with self.assertRaisesRegex(ValueError, '缺少原書'):
            self.render()

    def test_same_source_document_split_into_two_reader_chapters(self):
        self.sample(('<h1 id="one">渡船</h1><p>去<a href="#two">下一節</a>。</p>'
                     '<h2 id="two">返航</h2><p><a href="#one">開頭</a>。</p>',))
        summary, data = self.render()
        self.assertEqual(len(summary['chapters']), 2)
        files = epub.container(data)
        paths = ['EPUB/'+c['output'] for c in summary['chapters']]
        a, b = [epub.xml(files[p]) for p in paths]
        for i, node in enumerate((a, b)):
            self.assertEqual([series_source.reference(paths[i], n.get('href')) for n in node.findall('.//{*}a')],
                             [(paths[1-i], 's-0'), (paths[1-i], 't-0')])

    def test_unresolved_duplicate_wrong_return_and_external_destination_refused(self):
        for i, old, new, reason in [
                (0, '#fn', '#missing', '唯一'),
                (2, '<p>末班', '<p id="same">末班', '唯一'),
                (1, '../text/a.xhtml#r', '../end.xhtml#same', '返回'),
                (0, '../end.xhtml#same', 'https://example.invalid/elsewhere', '無效'),
                (1, '../art.png', '../absent.png', '插圖')]:
            with self.subTest(new=new):
                pages = list(PAGES)
                pages[i] = pages[i].replace(old, new)
                self.sample(pages)
                with self.assertRaisesRegex(ValueError, reason):
                    self.render()

    def test_partial_copy_or_missing_translation_never_omits_chapter(self):
        self.sample(limit=2)
        with self.assertRaisesRegex(ValueError, '不完整'):
            self.render()
        self.sample(omit=(2, 1))
        with self.assertRaisesRegex(ValueError, '缺稿'):
            self.render()

    def test_refuse_changed_mapping_even_if_new_href_exists(self):
        def replace_link(doc):
            if doc.chapter:
                return doc
            originals = list(doc.originals)
            original = originals[-1]
            originals[-1] = replace(original, mapping=original.mapping.replace('../end.xhtml', '../notes/b.xhtml'))
            return replace(doc, originals=tuple(originals))

        self.sample(change=replace_link)
        with self.assertRaisesRegex(ValueError, '原書不符'):
            self.render(False)

    def test_split_destination_does_not_guess_first_fragment(self):
        self.sample()
        self.h.commit(self.book, 2, '拆段', 0, [edit(2, 2, '', '\n')])
        with self.assertRaisesRegex(ValueError, '唯一'):
            self.render()

    def test_multiple_note_paragraphs_remain_one_per_side_with_exact_return(self):
        pages = list(PAGES)
        pages[1] = pages[1].replace('小島<a', '小島</p><p>航道<a')
        self.sample(pages)
        for bilingual in (False, True):
            summary, data = self.render(bilingual)
            files = epub.container(data)
            main, notes, _ = ['EPUB/'+c['output'] for c in summary['chapters']]
            calls = [a for a in epub.xml(files[main]).findall('.//{*}a') if a.get(TYPE) == 'noteref']
            bodies = epub.xml(files[notes]).findall('.//{*}aside')
            self.assertEqual(len(bodies), 2 if bilingual else 1)
            for call, note in zip(calls, bodies, strict=True):
                self.assertEqual(note.get(TYPE), 'footnote')
                self.assertEqual(series_source.reference(main, call.get('href')), (notes, note.get('id')))
                self.assertEqual(series_source.reference(notes, note[1][0].get('href')), (main, call.get('id')))
                prefix = '' if note[0].get('class') == 'source' else '譯'
                self.assertEqual([visible(p) for p in note], [prefix+'小島', prefix+'航道返'])

    def test_repeated_image_cannot_move_to_another_source_anchor(self):
        def move_image(doc):
            if doc.chapter != 1:
                return doc
            marks = list(doc.protected)
            image = json.loads(marks[-1].detail)
            image['anchor'] = doc.originals[0].source.block
            marks[-1] = replace(marks[-1], detail=json.dumps(image, ensure_ascii=False))
            return replace(doc, protected=tuple(marks))

        self.sample(change=move_image)
        with self.assertRaisesRegex(ValueError, '圖位'):
            self.render()


if __name__ == '__main__':
    unittest.main()
