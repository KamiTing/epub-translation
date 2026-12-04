import sys,pathlib,unittest,tempfile,json
ROOT=pathlib.Path(__file__).resolve().parent.parent;sys.path.insert(0,str(ROOT/'core'))
import epub,reader
from store import Store
from test_core import make_epub

class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.s=Store(self.tmp.name);self.bid=self.s.import_book(make_epub(),'zh-Hans','source')
    def tearDown(self):self.s.db.close();self.tmp.cleanup()
    def test_plain_doctype_only(self):
        for raw in [b'<!DOCTYPE html><html/>',b'<?xml version="1.0"?>\n<!DOCTYPE html><html/>']:
            self.assertEqual(epub.local(epub.xml(raw)),'html')
        for declaration in ['<!DOCTYPE html SYSTEM "http://example.com/evil">','<!DOCTYPE html [<!ENTITY a "bad">]>','<!DOCTYPE html PUBLIC "evil" "evil">']:
            for encoding in ['utf8','utf-16']:
                with self.assertRaises(epub.EpubError):epub.xml((declaration+'<html/>').encode(encoding))
    def test_render_is_inert_and_ruby_survives(self):
        node=epub.xml('<p><ruby>森<rt>もり</rt></ruby><em style="background:url(https://evil)">神殿</em><a href="javascript:evil()">道</a><svg><script>x</script></svg></p>'.encode())
        text,mapping=epub.tokenize(node,'abcdef01');u={'source_text':text,'mapping':mapping}
        tree=reader.fragment(u,text);encoded=json.dumps(tree,ensure_ascii=False)
        self.assertIn('もり',encoded);self.assertIn('em',encoded);self.assertNotIn('style',encoded);self.assertNotIn('href',encoded);self.assertNotIn('script',encoded)
        self.assertNotIn('もり',json.dumps(reader.fragment(u,text,True),ensure_ascii=False))
        self.assertIn('<script>alert(1)</script>',json.dumps(reader.fragment(u,text+'<script>alert(1)</script>'),ensure_ascii=False))
    def test_reader_uses_selected_revision_only(self):
        u=self.s.units(self.bid)['items'][1];self.s.edit(u['id'],'已選人工稿',0)
        self.s.revision(self.s.unit(u['id']),'尚未採用的模型稿','model')
        item=next(i for i in reader.window(self.s,self.bid)['items'] if i['id']==u['id'])
        self.assertEqual(item['translation'],['已選人工稿'])
    def test_anchor_and_book_ownership(self):
        u=self.s.units(self.bid)['items'][-1];page=reader.window(self.s,self.bid,anchor=u['id'])
        self.assertEqual(page['chapter'],u['chapter']);self.assertIn(u['id'],[i['id'] for i in page['items']])
        other=self.s.import_book(make_epub(),'ja','source')
        with self.assertRaises(ValueError):reader.window(self.s,other,anchor=u['id'])
        with self.assertRaises(ValueError):reader.window(self.s,self.bid,offset=-1)
        with self.assertRaises(ValueError):reader.window(self.s,self.bid,chapter=99999)
    def test_long_window_is_bounded(self):
        unit=self.s.units(self.bid)['items'][1]
        with self.s.db:
            for n in range(130):
                d=dict(unit,id='extra'+str(n),ordinal=100+n);self.s.db.execute('INSERT INTO units(id,book,chapter,ordinal,data) VALUES(?,?,?,?,?)',(d['id'],self.bid,0,d['ordinal'],json.dumps({k:v for k,v in d.items() if k not in ('book','data','selected','version','locked','translation','author')})))
        page=reader.window(self.s,self.bid,anchor='extra123');self.assertLessEqual(len(page['items']),40);self.assertIn('extra123',[i['id'] for i in page['items']])

if __name__=='__main__':unittest.main()
