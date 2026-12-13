"""Native ingestion and publication invariants, no model or user library."""
from pathlib import Path
import json
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
import editions
import epub
import manuscript
import reader
import txt_source
from series_workshop import Workshop
from store import Store,Conflict
from test_segmentation import fixture


class ManuscriptTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.store=Store(self.root/'test')
        self.addCleanup(self.store.db.close)
        self.work=Workshop(self.store)

    def publish(self,text,exclude=False):
        path=self.root/'範例.txt'
        path.write_bytes(text)
        with patch.object(epub,'container',side_effect=AssertionError('unexpected EPUB bridge')), \
             patch.object(epub,'parse',side_effect=AssertionError('unexpected reparse')):
            batch=self.work.start([str(path)])['id']
            until=time.monotonic()+8
            while (state:=self.work.get(batch))['stage']!='ready':
                self.assertLess(time.monotonic(),until)
                time.sleep(.02)
            entry=state['entries'][0]
            self.assertEqual(entry['stage'],'ready',entry.get('error'))
            spec={'id':entry['id'],'order':1}
            detail=self.work.entry(batch,entry['id'])
            if exclude:
                doc=detail['scan']['documents'][0]
                spec['hidden_paragraphs']={doc['id']:[3]}
                spec['hidden_documents']=[detail['scan']['documents'][1]['id']]
            result=self.work.publish(batch,{'title':'單書','request_key':'first','entries':[spec]})
            self.assertEqual(result['entries'][0]['status'],'published',result)
        return result['entries'][0]['book']

    def test_translated_title_matches_navigation_and_preserves_scene_separation(self):
        from io import BytesIO
        import zipfile
        book=self.publish('第一章 潮の合図\n\n\n海の風。\n\n\n\n◆　◆　◆\n\n灯が消えた。\n\n\n'.encode())
        for u in self.store.units(book)['items']:
            text=u['source_text'].replace('潮の合図','潮聲的暗號').replace('海の風','海風').replace('灯が消えた','燈熄了')
            self.store.edit(u['id'],text,0)
        def inspect(data):
            z=zipfile.ZipFile(BytesIO(data))
            chapter=epub.xml(z.read('EPUB/chapter-0001.xhtml'))
            nav=epub.xml(z.read('EPUB/nav.xhtml'))
            return chapter,nav.find('.//{*}a').text
        root,nav=inspect(self.store.export(book,False,False)[0])
        self.assertEqual(root.find('.//{*}title').text,'第一章 潮聲的暗號')
        self.assertEqual(root.find('.//{*}h1').text.strip(),nav)
        paragraphs=[p.text.strip() for p in root.findall('.//{*}p')]
        self.assertEqual(paragraphs,['海風。','','◆　◆　◆','','燈熄了。'])
        original,nav=inspect(self.store.export(book,True,False)[0])
        self.assertEqual(nav,'第一章 潮の合図')
        self.assertEqual(original.find('.//{*}title').text,nav)
        self.assertGreater(len(original.findall('.//{*}p')),len(paragraphs))

    def test_blank_layout_never_removes_anchors_or_tagged_content(self):
        import standard_epub
        data=epub.xml(b'<body><p class="workshop-blank"/><p>A</p><p id="t" class="workshop-blank"/>'
                      b'<p class="workshop-blank"><img/></p><p class="workshop-blank"/><p class="workshop-blank"/></body>')
        self.assertEqual(standard_epub._tidy_txt(data),3)
        self.assertIsNotNone(data.find('.//img'))
        self.assertIsNotNone(data.find('.//p[@id="t"]'))

    def test_txt_anchors_edition_and_work_scope(self):
        raw='第一卷 序章\r\n第一句🌠。\r\n廣告排除\r\n第三句。\r\n第二卷 終章\r\n整卷排除'.encode('utf-16')
        book=self.publish(raw,True)
        layout=self.work.layout(book)
        self.assertEqual(layout['scan']['manuscript']['groups'],2)
        self.assertEqual(layout['preview']['scope']['excluded'],3)
        self.assertFalse((self.store.path/(book+'.epub')).exists())
        ch=layout['scan']['chapters'][0]
        rows=self.work.paragraphs(ch['id'],book=book)['items']
        a,b=rows[1]['origin']['bytes']
        self.assertEqual(raw[a:b].decode('utf-16-le'),'第一句🌠。\r\n')
        units=self.store.units(book)['items']
        self.assertEqual(self.store.units(book,query='排除')['total'],0)
        self.assertEqual(len({u['chapter'] for u in units}),1)
        draft,_=self.store.export(book,False,True)
        self.assertEqual(txt_source.extract(draft).decode(),'第一卷 序章\n第一句🌠。\n第三句。\n')
        published=self.work.export(book,{'version':1,'request_key':'original'})
        old=editions.file_bytes(self.store,published['id'])
        next_=dict(layout['settings'],hidden_documents=[],hidden_paragraphs={},version=1)
        self.assertEqual(self.work.preview(book,next_)['preview']['scope']['restored'],3)
        self.work.publish_layout(book,next_)
        self.assertTrue(self.store.units(book,query='排除')['total'])
        self.assertEqual(editions.file_bytes(self.store,published['id']),old)
        self.assertTrue(reader.window(self.store,book,1)['items'])

    def test_layout_only_keeps_work_and_rejects_removing_edited_block(self):
        book=self.publish('第一卷 序章\n第一句。\n第二句。'.encode())
        layout=self.work.layout(book)
        u=self.store.units(book)['items'][-1]
        self.store.edit(u['id'],u['source_text'].replace('第一句','已改稿'),0)
        before=self.store.unit(u['id'])
        with patch.object(manuscript,'compile_units',side_effect=AssertionError('recompiled')):
            self.work.publish_layout(book,dict(layout['settings'],version=1,standard_indent=True))
        self.assertEqual(self.store.unit(u['id']),before)
        with self.assertRaises(Conflict):
            self.work.publish_layout(book,dict(layout['settings'],version=2,
                    hidden_paragraphs={layout['scan']['documents'][0]['id']:[2]}))
        self.assertEqual(self.work.layout(book)['version'],2)
        self.assertEqual(self.store.unit(u['id']),before)
        self.assertIn('已改稿',txt_source.extract(self.store.export(book,False,True)[0]).decode())
        self.assertFalse(self.store.rows('SELECT * FROM requests'))

    def test_epub_same_page_many_sections_and_tamper(self):
        book=self.store.import_book(fixture(),'ja')
        info=self.work.layout(book)
        chapters=json.loads(self.store.db.execute('SELECT chapters FROM books WHERE id=?',(book,)).fetchone()[0])
        self.assertEqual(len(chapters),len(info['scan']['chapters']))
        self.assertGreater(len(chapters),len(set(c['path'] for c in chapters)))
        self.assertNotEqual(chapters[0]['source_section'],chapters[1]['source_section'])
        for chapter in chapters:
            for u in self.store.units(book,chapter['id'])['items']:
                for part in u.get('parts',[u]):
                    self.assertEqual(part['origin']['path'],chapter['path'])
        file=self.store.path/(book+'.twbook')
        with file.open('ab') as stream:stream.write(b'bad')
        with self.assertRaisesRegex(ValueError,'校驗失敗'):
            self.work.export(book,{'version':1,'request_key':'bad'})

    def test_moved_inline_image_does_not_change_or_duplicate_translation(self):
        from test_series_workshop import fixture as image_example
        book=self.store.import_book(image_example(),'zh-Hans','source')
        unit=next(u for u in self.store.units(book)['items'] if '有圖片' in u['source_text'])
        self.store.edit(unit['id'],unit['source_text'].replace('有圖片','譯稿有圖'),0)
        layout=self.work.layout(book)
        img=layout['scan']['images'][0]
        before=self.store.unit(unit['id'])
        self.work.publish_layout(book,dict(layout['settings'],version=1,images={img['id']:'appendix'}))
        self.assertEqual(before,self.store.unit(unit['id']))
        self.assertNotIn('"tag": "img"',json.dumps(reader.window(self.store,book,0)))
        data,_=self.store.export(book,False,True)
        resources=epub.container(data)
        self.assertIn('譯稿有圖',resources['EPUB/chapter-0001.xhtml'].decode())
        self.assertNotIn('<img',resources['EPUB/chapter-0001.xhtml'].decode())
        self.assertIn('<img',resources['EPUB/illustrations.xhtml'].decode())

    def test_technical_limits_do_not_invent_headings(self):
        book=self.publish(('一句。\n'*(2501)).encode())
        self.assertEqual(len(self.work.layout(book)['scan']['chapters']),1)
        self.assertEqual(self.store.units(book,chapter=1)['total'],0)
