import base64,io,zipfile,tempfile,unittest,pathlib,sys,json
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parent.parent/'core'))
from test_core import make_epub
from store import Store
import reader,editions
PNG=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jM1sAAAAASUVORK5CYII=')
def image_book(*,active=False):
 out=io.BytesIO()
 with zipfile.ZipFile(io.BytesIO(make_epub('ja'))) as original,zipfile.ZipFile(out,'w') as z:
  for item in original.infolist():
   raw=original.read(item.filename)
   if item.filename=='OEBPS/chapter.xhtml':raw=raw.replace(b'</h1>',b'</h1><p><img src="images/picture.png" alt="Standalone"/></p><svg xmlns="http://www.w3.org/2000/svg"><image href="images/picture.png"/></svg><p>Illustration <img src="images/picture.png" alt="Test illustration"/></p>')
   z.writestr(item,raw)
  z.writestr('OEBPS/images/picture.png',PNG)
  if active:z.writestr('OEBPS/images/active.svg','<svg><script>alert(1)</script></svg>')
 return out.getvalue()
class ReaderImageTests(unittest.TestCase):
 def test_raster_and_path_restrictions(self):
  data=image_book(active=True);self.assertEqual(reader.image_data(data,'OEBPS/images/picture.png')['data_url'],'data:image/png;base64,'+base64.b64encode(PNG).decode())
  for resource in ('../outside.png','https://example.com/p.png','/absolute.png','OEBPS/images/active.svg','OEBPS/content.opf'):
   with self.subTest(resource=resource),self.assertRaises(ValueError):reader.image_data(data,resource)
 def test_edition_image_reference_and_bytes_are_independent(self):
  with tempfile.TemporaryDirectory() as tmp:
   store=Store(tmp)
   try:
    bid=store.import_book(image_book(),'ja','source');page=reader.window(store,bid);self.assertEqual(len(page['illustrations']),2)
    def images(tree):
     return [n for n in tree if isinstance(n,dict) and n['tag']=='img']+[child for n in tree if isinstance(n,dict) for child in images(n['children'])]
    self.assertTrue(any(images(u['source']) for u in page['items']))
    e=editions.create(store,bid,{'request_key':'images-test','draft':True});self.assertEqual(len(editions.read(store,e['id'])['illustrations']),2);frozen=editions.file_bytes(store,e['id']);self.assertEqual(reader.image_data(frozen,editions.read(store,e['id'])['illustrations'][0]['resource'])['data_url'],'data:image/png;base64,'+base64.b64encode(PNG).decode())
    (store.path/(bid+'.epub')).write_bytes(b'changed source')
    self.assertEqual(editions.file_bytes(store,e['id']),frozen)
    manifest=json.loads(editions.row(store,e['id'])['manifest']);manifest.pop('illustrations')
    with store.db:store.db.execute('UPDATE editions SET manifest=? WHERE id=?',(json.dumps(manifest),e['id']))
    old_page=editions.read(store,e['id']);self.assertEqual(len(old_page['illustrations']),2)
    self.assertTrue(all(i['anchor'] in {u['id'] for u in old_page['items']} for i in old_page['illustrations']))
    self.assertEqual(editions.file_bytes(store,e['id']),frozen)
   finally:store.db.close()
if __name__=='__main__':
 if len(sys.argv)>1:pathlib.Path(sys.argv[1]).write_bytes(image_book())
 else:unittest.main()
