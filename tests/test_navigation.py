import io,zipfile,pathlib,sys,tempfile,unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parent.parent/'core'))
from store import Store
from test_core import make_epub

class NavigationTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.store=Store(self.tmp.name)
  out=io.BytesIO()
  with zipfile.ZipFile(io.BytesIO(make_epub('ja'))) as original,zipfile.ZipFile(out,'w') as target:
   for item in original.infolist():
    data=original.read(item.filename)
    if item.filename=='OEBPS/chapter.xhtml':data=('<html xmlns="http://www.w3.org/1999/xhtml"><body>'+''.join('<p>段落'+str(i)+'。</p>' for i in range(173))+'</body></html>').encode()
    target.writestr(item,data)
  self.bid=self.store.import_book(out.getvalue(),'ja','source')
 def tearDown(self):self.store.db.close();self.tmp.cleanup()
 def test_deep_anchor_returns_bounded_page_and_chapter_relative_offset(self):
  allrows=self.store.units(self.bid,limit=200)['items'];chapter=allrows[0]['chapter'];rows=[u for u in allrows if u['chapter']==chapter]
  self.assertGreater(len(rows),150)
  page=self.store.units(self.bid,chapter,limit=50,anchor=rows[137]['id'])
  self.assertEqual(page['offset'],100);self.assertEqual(len(page['items']),50);self.assertEqual(page['items'][37]['id'],rows[137]['id'])
  self.assertEqual(self.store.units(self.bid,chapter,offset=150,limit=50)['items'][0]['id'],rows[150]['id'])
 def test_anchor_cannot_escape_book_chapter_or_query(self):
  u=self.store.units(self.bid)['items'][0]
  for kwargs in ({'bid':'foreign'},{'bid':self.bid,'chapter':999},{'bid':self.bid,'query':'not-present'}):
   with self.assertRaises(ValueError):self.store.units(**kwargs,anchor=u['id'])
