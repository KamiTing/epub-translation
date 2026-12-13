"""Local EPUB 2/3 fixtures for source preservation, layout and immutable editions."""
import ast
import io
import pathlib
import sys
import tempfile
import time
import unittest
import zipfile

sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'core'))
import editions
import epub
from series_source import XHTML, scan
from series_workshop import Workshop
from store import Conflict, Store


IMAGE = bytes.fromhex('89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c63e0ffdff01f00053d028e16d67bfe0000000049454e44ae426082')
DECLARATION = '<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" "http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">'
NCX_DECLARATION = '<!DOCTYPE ncx PUBLIC "-//NISO//DTD ncx 2005-1//EN" "http://www.daisy.org/z3986/2005/ncx-2005-1.dtd">'


def fixture(additions=None, use_ncx=False):
    nav_id, nav_tag, toc = ('ncx', 'application/x-dtbncx+xml',' toc="nav"') if use_ncx else ('xhtml','application/xhtml+xml','')
    nav_property = '' if use_ncx else ' properties="nav"'
    files = {
        'META-INF/container.xml': b'<container><rootfiles><rootfile full-path="book.opf"/></rootfiles></container>',
        'book.opf': (f'<package xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/">'
                      '<metadata><dc:title>測試卷</dc:title><dc:language>ja</dc:language></metadata><manifest>'
                      '<item id="s1" href="text/one.xhtml" media-type="application/xhtml+xml"/>'
                      '<item id="s2" href="text/two.xhtml" media-type="application/xhtml+xml"/>'
                      '<item id="s3" href="text/extra.xhtml" media-type="application/xhtml+xml"/>'
                      f'<item id="nav" href="nav.{nav_id}" media-type="{nav_tag}"{nav_property}/>'
                      '<item id="fig" href="art.png" media-type="image/png" properties="cover-image"/></manifest>'
                      f'<spine{toc}><itemref idref="s1"/><itemref idref="s2"/><itemref idref="s3"/></spine></package>'),
        'text/one.xhtml': (DECLARATION+f'<html xmlns="{XHTML}" xmlns:epub="http://www.idpf.org/2007/ops"><head><title>測試卷</title></head>'
                           '<body><h1 id="first">第一章</h1><p>繁體原文需要保留原樣，讓讀者能閱讀這整段。</p>'
                           '<p>這是可以個別隱藏的宣傳段落，正文下一句仍會保留。</p><p><br/></p>'
                           '<p id="with-image">有圖片<img src="../art.png" alt="原圖"/>的文字維持原位。</p>'
                           '<p>可引用的註腳<a epub:type="noteref" href="extra.xhtml#foot">註一</a>需要留在正文。</p></body></html>'),
        'text/two.xhtml': (f'<html xmlns="{XHTML}"><head><title>測試卷</title></head><body>'
                           '<div><img src="../art.png" alt="同一張圖"/></div></body></html>'),
        'text/extra.xhtml': (f'<html xmlns="{XHTML}" xmlns:epub="http://www.idpf.org/2007/ops"><head><title>測試卷</title></head>'
                             '<body><h1 id="end">後記</h1><p>作者寫在卷末的話，字樣與段落仍完整保留下來。</p>'
                             '<aside id="foot" epub:type="footnote"><p>註腳文字。</p>'
                             '<p><a href="one.xhtml#first">回到第一章</a></p></aside></body></html>'),
        'art.png': IMAGE,
    }
    if use_ncx:
        files['nav.ncx'] = (NCX_DECLARATION+
            '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/"><navMap>'
            '<navPoint id="p1"><navLabel><text>第一部</text></navLabel><content src="text/one.xhtml#first"/>'
            '<navPoint id="p2"><navLabel><text>第一章</text></navLabel><content src="text/one.xhtml#missing"/></navPoint>'
            '</navPoint><navPoint id="p3"><navLabel><text>後記</text></navLabel><content src="text/extra.xhtml#end"/></navPoint></navMap></ncx>')
    else:
        files['nav.xhtml'] = (f'<html xmlns="{XHTML}" xmlns:epub="http://www.idpf.org/2007/ops"><head><title>目錄</title></head>'
                             '<body><nav epub:type="toc"><ol><li><a href="text/one.xhtml#first">第一部</a>'
                             '<ol><li><a href="text/one.xhtml#missing">原章名</a></li></ol></li>'
                             '<li><a href="text/extra.xhtml#end">後記</a></li></ol></nav>'
                             '<nav epub:type="landmarks"><ol><li><a href="text/one.xhtml">書頁</a></li></ol></nav></body></html>')
    files.update(additions or {})
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer,'w') as archive:
        archive.writestr('mimetype',b'application/epub+zip')
        for path, data in files.items():
            archive.writestr(path,data)
    return buffer.getvalue()


class SourceTests(unittest.TestCase):
    def test_known_declarations_only_and_archive_bounds(self):
        for ncx in (False,True):
            source=scan(fixture(use_ncx=ncx))
            self.assertEqual(source['stats']['documents'],3)
            self.assertEqual(source['stats']['toc_repaired'],1)
            self.assertEqual([row['depth'] for row in source['toc']],[0,1,0])
            self.assertEqual(source['stats']['images'],2)
            self.assertEqual(source['stats']['assets'],1)
        with self.assertRaises(epub.EpubError):
            epub.xml(b'<!DOCTYPE html PUBLIC "unknown" "http://example.com"><html/>')
        with self.assertRaises(epub.EpubError):
            epub.xml((DECLARATION[:-1]+' [<!ENTITY go SYSTEM "file:///absent">]><html>&go;</html>').encode())
        with self.assertRaises(epub.EpubError):
            epub.xml(('<?xml version="1.0" encoding="utf-16"?><!DOCTYPE html [<!ENTITY go SYSTEM "file:///absent">]><html>&go;</html>').encode('utf-16'))
        for path,value in (('../outside',b''),('META-INF/encryption.xml',b'')):
            with self.assertRaises(epub.EpubError):
                scan(fixture({path:value}))
        archive=io.BytesIO()
        with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as raw:
            raw.writestr('mimetype',b'application/epub+zip')
            raw.writestr('too-compressed',b'0'*500000)
        with self.assertRaises(epub.EpubError):
            epub.container(archive.getvalue())


class ServerStartupPathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Importing the server would open a library, so exercise only its startup policy functions.
        source = pathlib.Path(__file__).resolve().parents[1]/'core'/'server.py'
        tree = ast.parse(source.read_text(encoding='utf8'), filename=str(source))
        selected = {'_running_tests', '_startup_data'}
        declarations = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in selected]
        scope = dict(pathlib=pathlib, tempfile=tempfile)
        exec(compile(ast.Module(body=declarations,type_ignores=[]),str(source),'exec'),scope)
        cls.running_tests = staticmethod(scope['_running_tests'])
        cls.startup_data = staticmethod(scope['_startup_data'])

    def test_detects_test_launch_without_treating_unittest_import_as_launch(self):
        self.assertTrue(self.running_tests('lib/unittest/__main__.py',None,[]))
        self.assertTrue(self.running_tests('suite/test_workshop.py',None,[]))
        self.assertTrue(self.running_tests('Scripts/pytest.exe',None,[]))
        self.assertTrue(self.running_tests('-',None,['unittest.loader','__main__']))
        self.assertTrue(self.running_tests('-',None,['_pytest.python','__main__']))
        self.assertTrue(self.running_tests('server.py','test_app.py::test_reader (call)',[]))
        self.assertFalse(self.running_tests('server.py',None,['helper','__main__']))
        self.assertFalse(self.running_tests('server.py',None,['unittest.mock','__main__']))

    def test_startup_uses_isolated_data_and_blocks_official_paths_under_test(self):
        with tempfile.TemporaryDirectory(dir=pathlib.Path(__file__).resolve().parent) as work:
            root = pathlib.Path(work)/'app'
            root.mkdir()
            official = root/'data'
            external = pathlib.Path(work)/'dedicated-test-data'
            self.assertEqual(self.startup_data(root,None,False),(official,None))
            self.assertEqual(self.startup_data(root,str(external),False),(external,None))
            self.assertEqual(self.startup_data(root,str(external),True),(external.resolve(),None))
            for protected in (official, official/'subdirectory', root/'other'/'..'/'data'):
                with self.subTest(protected=protected), self.assertRaises(RuntimeError):
                    self.startup_data(root,str(protected),True)
            chosen,temporary = self.startup_data(root,None,True)
            with temporary:
                self.assertTrue(chosen.is_dir())
                self.assertFalse(chosen.resolve().is_relative_to(official.resolve()))
                self.assertFalse(official.exists())
            self.assertFalse(chosen.exists())


class WorkshopTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=pathlib.Path(__file__).resolve().parent)
        self.addCleanup(self.temp.cleanup)
        path=pathlib.Path(self.temp.name)
        self.source=path/'示範 - 01.epub'
        self.raw=fixture()
        self.source.write_bytes(self.raw)
        self.workshop=Workshop(Store(path/'store'))
        self.addCleanup(self.workshop.store.db.close)
        self.store=self.workshop.store

    def wait(self,batch):
        for _ in range(300):
            batch=self.workshop.get(batch['id'])
            if batch['stage'] not in ('scanning','cancelling'):
                return batch
            time.sleep(.025)
        self.fail('匯入批次逾時')

    def publish_one(self):
        batch=self.wait(self.workshop.start([str(self.source)]))
        entry=batch['entries'][0]['id']
        self.assertIsNotNone(self.workshop.entry(batch['id'],entry)['scan'])
        body={'title':'測試系列','request_key':'publish-fixture','entries':[{'id':entry,'order':1}]}
        publish=self.workshop.publish(batch['id'],body)
        self.assertEqual(publish,self.workshop.publish(batch['id'],body))
        row=publish['entries'][0]
        self.assertEqual(row['status'],'published',row)
        self.assertEqual(self.workshop.series(publish['series'])['books'][0]['id'],row['book'])
        return row['book']

    def test_layout_and_read_only_round_trip(self):
        book=self.publish_one()
        layout=self.workshop.layout(book)
        changes=layout['settings']
        chapters=layout['scan']['chapters']
        images=layout['scan']['images']
        paragraphs=self.workshop.paragraphs(chapters[0]['id'],book=book)['items']
        text=next(p for p in paragraphs if '宣傳段落' in p['text'])
        illegal=next(p for p in paragraphs if '註腳' in p['text'])
        with self.assertRaises(ValueError):
            self.workshop.preview(book,dict(changes,version=1,hidden_paragraphs={chapters[0]['document']:[illegal['node']]}))
        changes.update(version=1,chapters={chapters[0]['id']:{'title':'新章名','language':'zh-Hant'}},
                       images={images[0]['id']:'appendix',images[1]['id']:'hidden'},
                       hidden_paragraphs={chapters[0]['document']:[text['node']]})
        result=self.workshop.publish_layout(book,changes)
        self.assertEqual(result['version'],2)
        self.assertEqual(result['preview']['hidden_paragraphs'],1)
        with self.assertRaises(Conflict):
            self.workshop.publish_layout(book,changes)
        edition=self.workshop.export(book,{'request_key':'export-fixture','version':2})
        self.assertEqual(edition['state'],'ready')
        self.assertEqual(edition['id'],self.workshop.export(book,{'request_key':'export-fixture','version':2})['id'])
        binary=editions.file_bytes(self.store,edition['id'])
        resources=epub.container(binary)
        self.assertEqual(list(resources)[0],'mimetype')
        self.assertEqual(binary[:4],b'PK\x03\x04')
        body=resources['EPUB/chapter-0001.xhtml'].decode()
        self.assertNotIn('宣傳段落',body)
        self.assertIn('正文',body)
        self.assertIn('chapter-0003.xhtml#source-',body)
        self.assertIn('新章名',resources['EPUB/nav.xhtml'].decode())
        self.assertEqual(len([name for name in resources if name.startswith('EPUB/media/')]),1)
        appendix=edition['chapters'][-1]['id']
        self.assertTrue(editions.read(self.store,edition['id'],appendix)['illustrations'])
        changes=dict(result['settings'],version=2,images={},hidden_paragraphs={})
        self.assertEqual(self.workshop.publish_layout(book,changes)['version'],3)
        self.assertEqual(editions.file_bytes(self.store,edition['id']),binary)
        self.assertEqual((self.store.path/(book+'.epub')).read_bytes(),self.raw)
        self.assertEqual(self.source.read_bytes(),self.raw)
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0],0)

    def test_failed_entry_retry_and_cancel(self):
        broken=self.source.with_name('replaced.epub')
        broken.write_bytes(b'invalid')
        batch=self.wait(self.workshop.start([str(broken),str(self.source)]))
        failed,good=batch['entries']
        self.assertEqual(failed['stage'],'failed')
        self.assertEqual(good['stage'],'ready')
        broken.write_bytes(self.raw)
        batch=self.wait(self.workshop.retry(batch['id'],failed['id']))
        self.assertTrue(all(row['stage']=='ready' for row in batch['entries']))
        published=self.workshop.publish(batch['id'],{'title':'測試','request_key':'repeat','entries':[{'id':good['id'],'order':1}]})
        self.assertEqual(published['entries'][0]['status'],'published')
        cancelled=self.workshop.cancel(batch['id'])
        self.assertEqual([row['stage'] for row in cancelled['entries']],['cancelled','published'])
        self.assertTrue((self.store.path/(published['entries'][0]['book']+'.epub')).exists())
        self.assertEqual(broken.read_bytes(),self.raw)

    def test_two_series_can_publish_in_one_batch(self):
        other=self.source.with_name('另一本.epub')
        other.write_bytes(fixture({'metadata.txt':'區分來源版本'}))
        batch=self.wait(self.workshop.start([str(self.source),str(other)]))
        first,second=batch['entries']
        first_body={'title':'系列一','request_key':'first-series','entries':[{'id':first['id'],'order':1}]}
        second_body={'title':'系列二','request_key':'second-series','entries':[{'id':second['id'],'order':1}]}
        one=self.workshop.publish(batch['id'],first_body)
        with self.assertRaises(Conflict):
            self.workshop.publish(batch['id'],dict(second_body,request_key=first_body['request_key']))
        two=self.workshop.publish(batch['id'],second_body)
        self.assertNotEqual(one['series'],two['series'])
        self.assertEqual(self.workshop.publish(batch['id'],first_body),one)
        self.assertEqual([row['title'] for row in self.workshop.series()],['系列二','系列一'])
        another_batch=self.wait(self.workshop.start([str(self.source)]))
        choice={'id':another_batch['entries'][0]['id'],'order':1}
        repeated=self.workshop.publish(another_batch['id'],{'title':'重複','request_key':'skip-source','entries':[choice]})
        self.assertIsNone(repeated['series'])
        self.assertEqual(repeated['entries'][0]['book'],one['entries'][0]['book'])
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM series').fetchone()[0],2)


if __name__ == '__main__':
    unittest.main()
