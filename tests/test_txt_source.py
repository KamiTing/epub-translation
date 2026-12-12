"""TXT decoding, collection chapters and isolated workshop round trips."""
import base64
import codecs
from pathlib import Path
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'core'))
import editions
import epub
import manuscript
from series_workshop import Workshop,layout_settings
from store import Store
import txt_source


class TxtProjectionTests(unittest.TestCase):
    def project(self,raw):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'source.txt'
            path.write_bytes(raw)
            scan=manuscript.build(manuscript.filename(path),raw,title='來源')
            data,_=manuscript.render(path,scan,layout_settings(scan,{}),'成品','test')
            return data,scan

    def test_strict_encoding_and_bom(self):
        for charset,value in (
            ('big5','第一章 繁體文字'),
            ('gb18030','第一章 简体文字'),
            ('cp932','第一話 文字を読む'),
            ('utf-8','第一章 UTF-8'),
        ):
            with self.subTest(charset=charset):
                self.assertEqual(txt_source.decode(value.encode(charset),charset)[0],value)
        value='備註\r\n \t\n第一話\r'
        for charset,prefix in (
            ('utf-8',codecs.BOM_UTF8),('utf-16-le',codecs.BOM_UTF16_LE),('utf-16-be',codecs.BOM_UTF16_BE),
        ):
            text,metadata=txt_source.decode(prefix+value.encode(charset))
            self.assertEqual(text,'備註\n \t\n第一話\n')
            self.assertEqual(metadata['newlines'],{'crlf':1,'cr':1,'lf':1})
            self.assertTrue(metadata['bom'])
        for data,encoding in (
            (b'\x81','auto'),(b'\x81','gb18030'),(b'\x81','cp932'),(b'\x81','big5'),
            (b'hello\x00','auto'),(b' \t\r\n','auto'),(b'ab','utf-16'),
            (codecs.BOM_UTF8+b'x','big5'),(codecs.BOM_UTF32_LE+b'x','auto'),
            (b'x\n'*(txt_source.MAX_LINES+1),'auto'),(b'x'*(txt_source.MAX_BYTES+1),'auto'),
        ):
            with self.subTest(encoding=encoding,data_preview=data[:8]),self.assertRaises(ValueError):
                txt_source.decode(data,encoding)

    def test_chapters_projection_safety_and_stability(self):
        source=('站名\n<書名>\n\n第一卷 序章\n　　段落保留縮排 & <script>alert(1)</script>。\n'
                '　　第九卷 這是帶縮排的正文。\n\n第一卷 1章 要閱讀嗎！？\n[[12345678:12]]\n'
                '第十捲 插圖\n——\n短篇集 王宮秘話\nあとがき\n  結尾有空白 \t')
        first,scan=self.project(codecs.BOM_UTF8+source.replace('\n','\r\n').encode())
        second,other=self.project(source.encode())
        self.assertEqual(scan['sha256'],other['sha256'])
        self.assertEqual(scan['chapters'],other['chapters'])
        self.assertEqual(txt_source.extract(first),txt_source.extract(second))
        self.assertEqual(txt_source.extract(first),source.encode())
        self.assertEqual([c['title'] for c in scan['chapters']],
                         ['未分章','第一卷 序章','第一卷 1章 要閱讀嗎！？','第十捲 插圖','短篇集 王宮秘話','あとがき'])
        self.assertEqual(scan['stats']['images'],0)
        self.assertTrue(any(n['kind']=='txt_illustration' for n in scan['notes']))
        self.assertTrue(any(entry['label']=='第一卷' and entry['depth']==0 for entry in scan['toc']))
        self.assertTrue(any(entry['label']=='第一卷 序章' and entry['depth']==1 for entry in scan['toc']))
        self.assertFalse(any(b'<script>' in raw for path,raw in epub.container(first).items() if path.endswith('.xhtml')))

    def test_no_headings_and_long_lines(self):
        value='開始\n'+(' \t無名的長文，保留回行與空白。\n'*(2501))+('長句'*5000)+' 結束 \t'
        data,scan=self.project(value.encode())
        self.assertEqual([c['title'] for c in scan['chapters']],['未分章'])
        self.assertEqual(txt_source.extract(data),value.encode())


class TxtWorkshopTests(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(self.temporary.cleanup)
        self.root=Path(self.temporary.name)
        self.store=Store(self.root/'store')
        self.addCleanup(self.store.db.close)
        self.workshop=Workshop(self.store)

    def wait(self,batch):
        deadline=time.monotonic()+8
        while time.monotonic()<deadline:
            batch=self.workshop.get(batch['id'])
            if batch['stage'] not in ('scanning','cancelling'):
                return batch
            time.sleep(.02)
        self.fail('批次掃描未結束')

    def test_retry_publish_edit_and_read_txt_without_modifying_original(self):
        body='第一卷 1章 讀者\r\n\r\n　保護縮排與空白。 \t\r\n【可清理】這段是廣告\r\n'
        raw=body.encode('big5')
        original=self.root/'示範 - 01.txt'
        original.write_bytes(raw)
        batch=self.wait(self.workshop.start([str(original)]))
        entry=batch['entries'][0]
        self.assertEqual(entry['stage'],'failed')
        self.assertIn('Big5',entry['error'])
        batch=self.wait(self.workshop.retry(batch['id'],entry['id'],'big5'))
        entry=batch['entries'][0]
        self.assertEqual((entry['stage'],entry['source_format'],entry['encoding']),('ready','txt','big5'))
        self.assertEqual(entry['original_sha256'],epub.digest(raw))
        detail=self.workshop.entry(batch['id'],entry['id'])
        self.assertFalse(detail['settings']['collapse_spaces'])
        result=self.workshop.publish(batch['id'],{'title':'測試系列','request_key':'txt-publish',
                                                  'entries':[{'id':entry['id'],'order':1}]})
        self.assertEqual(result['entries'][0]['status'],'published',result)
        book=result['entries'][0]['book']
        self.assertEqual((self.store.path/(book+'.txt')).read_bytes(),raw)
        self.assertEqual(original.read_bytes(),raw)
        units=self.store.units(book,chapter=0)['items']
        self.assertTrue(any('保護縮排' in unit['source_text'] for unit in units))
        layout=self.workshop.layout(book)
        chapter=layout['scan']['chapters'][0]
        paragraphs=self.workshop.paragraphs(chapter['id'],book=book)['items']
        ad=next(row for row in paragraphs if '廣告' in row['text'])
        updated=self.workshop.publish_layout(book,dict(layout['settings'],version=1,hidden_paragraphs={chapter['document']:[ad['node']]}))
        edition=self.workshop.export(book,{'version':updated['version'],'request_key':'txt-export'})
        self.assertEqual((edition['state'],edition['source_format']),('ready','txt'))
        self.assertTrue(editions.read(self.store,edition['id'],0)['items'])
        expected='第一卷 1章 讀者\n\n　保護縮排與空白。 \t\n'.encode()
        self.assertEqual(txt_source.extract(editions.file_bytes(self.store,edition['id'])),expected)
        self.assertEqual(base64.b64decode(self.workshop.edition_text(edition['id'])['data']),expected)
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0],0)

        alternate=self.root/'另一份.TXT'
        alternate.write_bytes(codecs.BOM_UTF8+body.replace('\r\n','\n').encode())
        repeated=self.wait(self.workshop.start([str(alternate)]))
        self.assertEqual(repeated['entries'][0]['duplicate']['id'],book)
        self.assertNotEqual(repeated['entries'][0]['original_sha256'],entry['original_sha256'])
        self.assertEqual(repeated['entries'][0]['sha256'],entry['sha256'])


if __name__=='__main__':
    unittest.main()
