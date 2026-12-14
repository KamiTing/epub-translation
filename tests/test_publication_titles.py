"""Publish and reopen EPUBs through the ordinary manuscript and selection path."""
from io import BytesIO
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
from test_core import make_epub
from store import Store
import epub
import editions
from series_workshop import Workshop


def fixture(toc):
    buf=BytesIO()
    html='<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><head><title>本</title></head><body>'
    body=('<h1 id="sea">海の歌</h1><p id="quote">灯りが見える。</p>'
          '<h2 id="moon">月の歌</h2><p>風が吹く。</p>')
    with zipfile.ZipFile(BytesIO(make_epub('ja'))) as original,zipfile.ZipFile(buf,'w') as out:
        for name in original.namelist():
            raw=original.read(name)
            if name.endswith('nav.xhtml'):
                raw=html+'<nav epub:type="toc"><ol>'+toc+'</ol></nav></body></html>'
            if name.endswith('chapter.xhtml'):
                raw=html+body+'</body></html>'
            out.writestr(name,raw)
    return buf.getvalue()


class Titles(unittest.TestCase):
    sea='<a href="chapter.xhtml#sea">海の歌</a>'
    moon='<li><a href="chapter.xhtml#moon">月の歌</a></li>'
    nested='<li>'+sea+'<ol>'+moon+'</ol></li>'

    def reopen(self,toc,manual=None,bilingual=False):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store=Store(tmp.name)
        self.addCleanup(store.db.close)
        bid=store.import_book(fixture(toc),'ja','source')
        if manual:
            work=Workshop(store)
            layout=work.layout(bid)
            first=layout['scan']['chapters'][0]
            work.publish_layout(bid,dict(layout['settings'],version=layout['version'],
                                          chapters={first['id']:{'title':manual}}))
        for u in store.units(bid)['items']:
            value=u['source_text'].replace('海の歌','海之歌').replace('月の歌','月之歌').replace('灯りが見える','看得見燈光').replace('風が吹く','起風了')
            store.edit(u['id'],value,0)
        self.assertEqual(editions.preview(store,bid)['coverage']['unresolved'],0)
        report={}
        data,missing=store.export(bid,bilingual,False,link_report=report)
        self.assertFalse(missing)
        with zipfile.ZipFile(BytesIO(data)) as z:
            chapter=epub.xml(z.read('EPUB/chapter-0001.xhtml'))
            nav=epub.xml(z.read('EPUB/nav.xhtml'))
        self.assertEqual(chapter.find('.//{*}title').text,manual or ('海の歌' if bilingual else '海之歌'))
        if not bilingual:
            self.assertEqual(chapter.find('.//{*}h1').text,'海之歌')
            self.assertEqual(chapter.find('.//{*}h2').text,'月之歌')
            self.assertEqual([p.text for p in chapter.findall('.//{*}p')],['看得見燈光。','起風了。'])
        self.links=nav.findall('.//{*}a')
        self.labels=[a.text for a in self.links]
        self.targets=[]
        for a in self.links:
            path,fragment=a.get('href').split('#')
            self.assertEqual(path,'chapter-0001.xhtml')
            nodes=chapter.xpath('//*[@id=$fragment]',fragment=fragment)
            self.assertEqual(len(nodes),1)
            self.targets.append(nodes[0].text)
        return nav,report

    def test_flat_and_nested_share_exact_heading_and_anchor(self):
        for toc in ('<li>'+self.sea+'</li>'+self.moon,self.nested):
            with self.subTest(toc=toc):
                nav,report=self.reopen(toc)
                self.assertEqual(self.labels,['海之歌','月之歌'])
                self.assertEqual(self.targets,self.labels)
                self.assertFalse(report['preserved_toc_labels'])
                self.assertEqual(len(nav.findall('.//{*}li/{*}ol')),int(toc==self.nested))

    def test_manual_section_name_wins_without_mutating_selected_text(self):
        self.reopen(self.nested,manual='海上序曲')
        self.assertEqual(self.labels,['海上序曲','月之歌'])
        self.assertEqual(self.targets,['海之歌','月之歌'])

    def test_category_sharing_its_first_child_keeps_own_label(self):
        toc='<li><a href="chapter.xhtml#sea">第一部</a><ol><li>'+self.sea+'</li>'+self.moon+'</ol></li>'
        for manual in (None,'海上序曲'):
            self.reopen(toc,manual)
            self.assertEqual(self.labels,['第一部',manual or '海之歌','月之歌'])
            self.assertEqual(self.targets,['海之歌','海之歌','月之歌'])

    def test_unlinked_group_stays_unlinked(self):
        nav,_=self.reopen('<li><span>卷首</span><ol>'+self.nested+'</ol></li>')
        self.assertEqual(nav.find('.//{*}li/{*}span').text,'卷首')
        self.assertEqual(len(nav.findall('.//{*}li/{*}ol')),2)
        self.assertEqual(self.labels,['海之歌','月之歌'])

    def test_paragraph_anchor_never_borrows_the_section_heading(self):
        _,report=self.reopen(self.nested+'<li><a href="chapter.xhtml#quote">燈光</a></li>')
        self.assertEqual(self.labels,['海之歌','月之歌','燈光'])
        self.assertEqual(self.targets[-1],'看得見燈光。')
        self.assertEqual([r['label'] for r in report['preserved_toc_labels']],['燈光'])

    def test_unresolved_entry_never_invents_an_anchor(self):
        _,report=self.reopen('<li><a href="chapter.xhtml#sea">海の歌</a></li>'+self.moon+
                             '<li><a href="chapter.xhtml#moon">補記</a></li>'.replace('#moon','#lost'))
        # A truly unresolved entry has no destination. No invented link.
        self.assertEqual(self.labels,['海之歌','月之歌'])
        self.assertFalse(report['preserved_toc_labels'])

    def test_bilingual_keeps_original_names(self):
        self.reopen(self.nested,bilingual=True)
        self.assertEqual(self.labels,['海の歌','月の歌'])
        self.assertEqual(self.targets,self.labels)
