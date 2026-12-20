import sys,pathlib,unittest,tempfile,zipfile,io,json
ROOT=pathlib.Path(__file__).resolve().parent.parent;sys.path.insert(0,str(ROOT/'core'))
import epub
from store import Store,Conflict
def make_epub(lang='zh-Hans'):
    title='星燈圖書館';paras=['小春打开电脑，移动鼠标。','她说：「这里的软件很好用。」','小春笑了。'] if lang=='zh-Hans' else ['春人は扉を開けた。','「ここが星灯りの図書館ですか？」','春人は静かにうなずいた。']
    ending='的约定。' if lang=='zh-Hans' else 'な約束。'
    chapter='<html xmlns="http://www.w3.org/1999/xhtml"><head><title>第一章</title><link rel="stylesheet" href="style.css"/></head><body><h1>第一章　夜間圖書館</h1>'+''.join('<p id="p'+str(i)+'">'+p+'</p>' for i,p in enumerate(paras))+'<p><em>重要</em>'+ending+'<a href="#note">注</a></p><p id="note">注釋文字。</p></body></html>'
    opf='<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="id">synthetic-demo</dc:identifier><dc:title>'+title+'</dc:title><dc:language>'+lang+'</dc:language></metadata><manifest><item id="chapter" href="chapter.xhtml" media-type="application/xhtml+xml"/><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/><item id="css" href="style.css" media-type="text/css"/></manifest><spine><itemref idref="chapter"/></spine></package>'
    nav='<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><head><title>目錄</title></head><body><nav epub:type="toc"><ol><li><a href="chapter.xhtml">第一章</a></li></ol></nav></body></html>'
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,'w') as z:
        z.writestr('mimetype','application/epub+zip',compress_type=zipfile.ZIP_STORED)
        z.writestr('META-INF/container.xml','<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        z.writestr('OEBPS/content.opf',opf);z.writestr('OEBPS/chapter.xhtml',chapter);z.writestr('OEBPS/nav.xhtml',nav);z.writestr('OEBPS/style.css','body{font-family:serif} em{font-weight:bold}')
    return buf.getvalue()
class Tests(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.s=Store(self.tmp.name);self.raw=make_epub();self.bid=self.s.import_book(self.raw,'zh-Hans','source');self.us=self.s.units(self.bid)['items']
    def tearDown(self):self.s.db.close();self.tmp.cleanup()
    def test_import_and_order(self):self.assertEqual(self.us[0]['chapter'],0);self.assertEqual(self.s.books()[0]['total'],6);self.assertTrue(all(u['resource']=='OEBPS/chapter.xhtml' for u in self.us))
    def test_manual_revision_cas(self):
        u=self.us[1];self.s.edit(u['id'],'小春打開電腦。',0)
        with self.assertRaises(Conflict):self.s.edit(u['id'],'舊回覆',0)
        self.assertEqual(len(self.s.revisions(u['id'])),1)
    def test_tokens_reject(self):
        u=next(u for u in self.us if u['mapping'])
        with self.assertRaises(epub.EpubError):self.s.edit(u['id'],'無標記',0)
    def test_export_missing_reject(self):
        with self.assertRaises(epub.EpubError):self.s.export(self.bid,False,False)
    def test_draft_and_assets(self):
        raw,missing=self.s.export(self.bid,False,True);self.assertEqual(len(missing),6)
        original=epub.container(self.raw);new=epub.container(raw)
        saved=epub.container((self.s.path/(self.bid+'.epub')).read_bytes())
        self.assertEqual(original['OEBPS/style.css'],saved['OEBPS/style.css'])
        self.assertIn('EPUB/style.css',new)
        self.assertIn('EPUB/nav.xhtml',new)
    def test_all_export_and_bilingual_ids(self):
        for u in self.us:self.s.edit(u['id'],u['source_text'],0)
        raw,_=self.s.export(self.bid,True,False);resources=epub.container(raw)
        for path,data in resources.items():
            if path.endswith('xhtml'):
                tree=epub.xml(data);ids=tree.xpath('//@id');self.assertEqual(len(ids),len(set(ids)))
    def test_markup_is_escaped(self):
        for u in self.us:self.s.edit(u['id'],u['source_text']+'<script>evil</script>',0)
        raw,_=self.s.export(self.bid,False,False)
        chapter=epub.container(raw)['EPUB/chapter-0001.xhtml']
        self.assertNotIn(b'<script>',chapter)
        self.assertIn(b'&lt;script&gt;',chapter)
    def test_zip_traversal(self):
        b=io.BytesIO(self.raw)
        with zipfile.ZipFile(b,'a') as z:z.writestr('../outside.txt','bad')
        with self.assertRaises(epub.EpubError):epub.parse(b.getvalue())
    def test_xxe(self):
        with self.assertRaises(epub.EpubError):epub.xml(b'<!DOCTYPE x [<!ENTITY e SYSTEM "file:///secret">]><x>&e;</x>')
    def test_terms_and_search(self):
        t={'source':'小春','target':'春人','kind':'人物','aliases':['春君'],'note':'男性'};tid=self.s.save_term(self.bid,t)
        term=self.s.terms(self.bid)[0];self.assertEqual(term['aliases'],['春君']);self.assertTrue(self.s.units(self.bid,query='小春')['total'])
        self.s.save_term(self.bid,dict(term,target='春斗'))
        with self.assertRaises(Conflict):self.s.save_term(self.bid,dict(term,target='春太'))
    def test_rename_undo_preserves_later_edits(self):
        u=self.us[1];self.s.revision(u,'小春打開電腦。','機器',select=True,expected=0)
        p=self.s.preview_change(self.bid,'小春','春人');self.assertFalse(p['items'][0]['checked'])
        r=self.s.apply_change(p['id'],[u['id']]);self.assertEqual(r[0]['status'],'applied')
        now=self.s.unit(u['id']);self.s.edit(u['id'],'我後來手改的文字。',now['version'])
        undo=self.s.undo_change(p['id']);self.assertEqual(undo[0]['status'],'conflict')
    def test_term_cannot_move_to_another_book(self):
        tid=self.s.save_term(self.bid,{'source':'小春','target':'春人','kind':'人物','aliases':[],'note':''})
        term=self.s.terms(self.bid)[0];other=self.s.import_book(self.raw,'ja','source')
        with self.assertRaises(ValueError):self.s.save_term(other,dict(term,target='錯誤覆蓋'))
        self.assertEqual(self.s.terms(self.bid)[0]['target'],'春人');self.assertEqual(self.s.terms(other),[])
    def test_rename_undo_success(self):
        u=self.us[1];self.s.revision(u,'小春打開電腦。','機器',select=True,expected=0)
        p=self.s.preview_change(self.bid,'小春','春人');self.s.apply_change(p['id'],[u['id']]);r=self.s.undo_change(p['id']);self.assertEqual(r[0]['status'],'reverted')
if __name__=='__main__':unittest.main(verbosity=2)
