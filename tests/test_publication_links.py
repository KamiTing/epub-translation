"""Reopen emitted EPUBs, resolve the actual hrefs and check language inheritance."""
import io
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
import editions
import epub
from series_source import package, XML_LANG, reference
from store import Store
from test_source_coverage import book, PATH

NOTE = '<aside id="n1"><p>原書の注。<a href="chapter.xhtml#ref">戻る</a></p></aside>'


def detached(note=NOTE, href='notes.xhtml#n1'):
    source = book('<p id="ref" lang="ja">物語が始まりました。<em lang="ja">風</em>を感じました。'
                  '<a epub:type="noteref" href="'+href+'">1</a></p><p>その翌朝、船を出した。</p>')
    files = epub.container(source)
    opf = 'OEBPS/content.opf'
    files[opf] = files[opf].replace(b'</manifest>',b'<item id="n" href="notes.xhtml" media-type="application/xhtml+xml"/></manifest>')
    files[opf] = files[opf].replace(b'zh-Hans',b'ja')
    files['OEBPS/notes.xhtml'] = ('<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="ja"><head><title>註腳</title></head>'
                                  '<body>'+note+'<p>未引用內容</p></body></html>').encode()
    output = io.BytesIO()
    with zipfile.ZipFile(output,'w') as archive:
        for path, data in files.items():
            archive.writestr(path,data)
    return output.getvalue()


class PublicationTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.s=Store(tmp.name)
        self.addCleanup(self.s.db.close)

    def filled(self,raw,only_first=False):
        bid=self.s.import_book(raw,'ja','source')
        for unit in self.s.units(bid)['items']:
            val=unit['source_text'].replace('物語が始まりました。','故事開始了。').replace('風','微風').replace('を感じました。','拂過。').replace('その翌朝、船を出した。','隔天早上出航。')
            self.s.edit(unit['id'],val,0)
            if only_first:
                break
        return bid

    def test_detached_note_and_backlink_survive_real_edition(self):
        bid=self.filled(detached())
        preview=editions.preview(self.s,bid)
        self.assertEqual(preview['preserved_notes'],1)
        self.assertEqual(preview['unresolved_links'],[])
        for bilingual in (True,False):
            saved=editions.create(self.s,bid,dict(request_key='edition-test-'+str(bilingual),bilingual=bilingual,
                                                  acknowledge_saved=True,preview_revision=preview['revision']))
            self.assertEqual(saved['missing'],0)
            self.assertEqual(saved['preserved_notes'],1)
            files=epub.container(editions.path(self.s,saved['id']).read_bytes())
            _,opf,manifest,spine=package(files)
            self.assertEqual(opf.xpath('//*[local-name()="language"]/text()')[0],'zh-Hant')
            self.assertEqual(len(spine),2)
            main,notes=spine
            self.assertFalse(notes['linear'])
            doc=epub.xml(files[main['path']])
            paragraphs=doc.xpath('//*[local-name()="p"]')
            for node in [doc,*doc.xpath('//*[local-name()="body"]')]:
                if not bilingual:
                    self.assertEqual([node.get('lang'),node.get(XML_LANG)],['zh-Hant']*2)
            for i,node in enumerate(paragraphs):
                expected='ja' if bilingual and i%2==0 else 'zh-Hant'
                self.assertEqual([node.get('lang'),node.get(XML_LANG)],[expected]*2)
                for em in node.xpath('.//*[local-name()="em"]'):
                    self.assertEqual(em.get('lang'),expected)
            refs=doc.xpath('//*[local-name()="a"]/@href')
            self.assertEqual(len(refs),2 if bilingual else 1)
            for href in refs:
                path,frag=reference(main['path'],href)
                self.assertEqual(path,notes['path'])
                root=epub.xml(files[path])
                target,=root.xpath('//*[@id=$id]',id=frag)
                self.assertIn('原書の注。',''.join(target.itertext()))
                self.assertNotIn('未引用內容',''.join(root.itertext()))
                link,=target.xpath('.//*[local-name()="a"]/@href')
                back,ident=reference(path,link)
                self.assertEqual(back,main['path'])
                self.assertEqual(len(doc.xpath('//*[@id=$id]',id=ident)),1)
            # A newly frozen version changes neither the manuscript nor its link report.
            preview=editions.preview(self.s,bid)

    def test_unresolved_is_visible_before_save_and_persisted_in_acknowledged_draft(self):
        for note,href in [(NOTE,'notes.xhtml#missing'),(NOTE+NOTE,'notes.xhtml#n1'),
                          ('<p id="n1">註腳<img src="x"/></p>','notes.xhtml#n1'),
                          (NOTE.replace('#ref','#gone'),'notes.xhtml#n1'),
                          (NOTE,'gone.xhtml#n1')]:
            with self.subTest(note=note,href=href):
                bid=self.filled(detached(note,href))
                preview=editions.preview(self.s,bid)
                broken,=preview['unresolved_links']
                self.assertEqual((broken['path'],broken['href']),(PATH,href))
                self.assertTrue(broken['reason'])
                opts=dict(request_key='edition-missing',preview_revision=preview['revision'])
                with self.assertRaisesRegex(ValueError,'連結無法保留'):
                    editions.create(self.s,bid,opts)
                with self.assertRaisesRegex(ValueError,'無法保留的連結'):
                    editions.create(self.s,bid,dict(opts,draft=True))
                edition=editions.create(self.s,bid,dict(opts,draft=True,acknowledge_saved=True))
                self.assertEqual(edition['unresolved_links'],[broken])
                self.assertEqual(edition['missing'],1)
                self.assertEqual(edition['source_issues'],0)

    def test_partially_translated_draft_does_not_relabel_original_as_chinese(self):
        bid=self.filled(detached(),only_first=True)
        data,missing=self.s.export(bid,False,True)
        self.assertTrue(missing)
        files=epub.container(data)
        doc=epub.xml(files[package(files)[3][0]['path']])
        self.assertEqual(doc.get(XML_LANG),'ja')
        first,second=doc.xpath('//*[local-name()="p"]')
        self.assertEqual(first.get(XML_LANG),'zh-Hant')
        self.assertEqual(second.get(XML_LANG,doc.get(XML_LANG)),'ja')

    def test_source_layout_also_reports_losses_before_publication(self):
        from series_workshop import Workshop
        work=Workshop(self.s)
        for href,expected in [('notes.xhtml#n1',0),('notes.xhtml#gone',1)]:
            bid=self.s.import_book(detached(href=href),'ja','source')
            layout=work.layout(bid)
            info=layout['preview']
            self.assertEqual(len(info['unresolved_links']),expected)
            self.assertEqual(info['preserved_notes'],1-expected)
            body=dict(version=layout['version'],request_key='source-layout-0241')
            if expected:
                with self.assertRaisesRegex(ValueError,'無法保留'):
                    work.export(bid,body)
                body['acknowledge_links']=True
            saved=work.export(bid,body)
            self.assertEqual(saved['missing'],expected)
            self.assertEqual(saved['unresolved_links'],info['unresolved_links'])
            self.assertEqual(saved['preserved_notes'],1-expected)
