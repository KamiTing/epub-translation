import pathlib,sys,unittest,tempfile,io,zipfile,json
ROOT=pathlib.Path(__file__).resolve().parent.parent;sys.path.insert(0,str(ROOT/'core'))
import epub,reader
from store import Store
from segmentation import join_parts,split_parts,plain
from test_core import make_epub

def fixture():
 raw=epub.container(make_epub());raw['OEBPS/chapter.xhtml']=('<html xmlns="http://www.w3.org/1999/xhtml"><head><title>第一章</title></head><body><h1>第一章</h1><p id="a">星霧の都で、</p><p id="b">春人は聖騎士に出会った。</p><p id="c"><ruby>森<rt>もり</rt></ruby>の門が開く。</p><p><br/></p><p id="d">彼は地図を見た。</p><p>＊＊＊</p><p id="e">翌朝、二人は旅立った。</p><h2>第二節</h2><p>もう一つの物語。</p></body></html>').encode()
 b=io.BytesIO()
 with zipfile.ZipFile(b,'w') as z:
  for name,data in raw.items():z.writestr(name,data)
 return b.getvalue()

def legacy_import(store,raw=None):
 # A migration test must seed the old all-manifest units, including the nav file.
 import time
 from store import uid,dumps
 raw=fixture() if raw is None else raw
 parsed=epub.parse(raw,'source')
 bid=uid()
 (store.path/(bid+'.epub')).write_bytes(raw)
 with store.db:
  store.db.execute('INSERT INTO books VALUES(?,?,?,?,?,?)',(bid,parsed['title'],'ja',parsed['opf'],dumps(parsed['chapters']),time.time()))
  for u in parsed['units']:
   store.db.execute('INSERT INTO units(id,book,chapter,ordinal,data) VALUES(?,?,?,?,?)',(u['id'],bid,u['chapter'],u['ordinal'],dumps(u)))
 return bid

class SegmentationTests(unittest.TestCase):
 def test_new_import_defaults_to_context_groups(self):
  with tempfile.TemporaryDirectory() as d:
   s=Store(d);bid=s.import_book(fixture(),'ja');units=s.units(bid)['items'];self.assertEqual(units[1]['part_count'],4);self.assertEqual(s.books()[0]['total'],len(epub.parse(fixture(),'context',spine_only=True)['units']));s.db.close()
 def test_context_groups_fragments_but_respects_headings_and_scene(self):
  units=epub.parse(fixture(),'context')['units'];group=units[1]
  self.assertEqual(units[0]['tag'],'h1');self.assertEqual(group['part_count'],4)
  self.assertIn('星霧の都で、',group['source_text']);self.assertIn('聖騎士に出会った。',group['source_text'])
  self.assertEqual(units[2]['source_text'],'＊＊＊');self.assertEqual(units[3]['part_count'],1)
  self.assertTrue(all(len({p['chapter'] for p in u.get('parts',[u])})==1 for u in units))
 def test_line_boundaries_are_validated_and_each_line_must_have_text(self):
  u=epub.parse(fixture(),'context')['units'][1]
  self.assertEqual(split_parts(u,u['source_text']),[p['source_text'] for p in u['parts']])
  with self.assertRaises(epub.EpubError):epub.validate_text(u,u['source_text'].replace(u['boundaries'][0],''))
  pieces=split_parts(u,u['source_text']);pieces[1]=''
  with self.assertRaises(epub.EpubError):epub.validate_text(u,join_parts(u,pieces))
 def test_export_restores_original_nodes_and_preserves_empty_lines_and_assets(self):
  raw=fixture();parsed=epub.parse(raw,'context');selected={u['id']:u['source_text'] for u in parsed['units']}
  output,missing=epub.export(raw,parsed['units'],selected,parsed['opf']);self.assertFalse(missing)
  resources=epub.container(output);before=epub.xml(epub.container(raw)['OEBPS/chapter.xhtml']);after=epub.xml(resources['OEBPS/chapter.xhtml'])
  self.assertEqual(before.xpath('//@id'),after.xpath('//@id'));self.assertEqual(len(before.xpath('//*[local-name()="p"]')),len(after.xpath('//*[local-name()="p"]')))
  self.assertEqual(after.xpath('//*[@id="a"]/text()'),['星霧の都で、']);self.assertEqual(after.xpath('//*[@id="b"]/text()'),['春人は聖騎士に出会った。']);self.assertEqual(len(after.xpath('//*[local-name()="p"]/*[local-name()="br"]')),1)
  self.assertNotIn('[[',resources['OEBPS/chapter.xhtml'].decode());self.assertEqual(resources['OEBPS/style.css'],epub.container(raw)['OEBPS/style.css'])
  bilingual,_=epub.export(raw,parsed['units'],selected,parsed['opf'],bilingual=True)
  tree=epub.xml(epub.container(bilingual)['OEBPS/chapter.xhtml']);self.assertEqual(tree.xpath('//@id'),before.xpath('//@id'))
 def test_reader_retains_ruby_and_separate_paragraphs_without_boundary_tokens(self):
  u=epub.parse(fixture(),'context')['units'][1];nodes=reader.fragment(u,u['source_text']);self.assertEqual(len(nodes),4);self.assertTrue(all(n['tag']=='p' for n in nodes));self.assertIn('もり',json.dumps(nodes,ensure_ascii=False));self.assertNotIn('[[',json.dumps(nodes))
 def test_existing_untranslated_book_migrates_once_and_old_anchor_survives(self):
  with tempfile.TemporaryDirectory() as d:
   # Repackaging the fixture may change only the ZIP timestamp. The
   # migration must preserve the exact bytes of the input it received.
   from contextlib import closing
   raw=fixture()
   s=Store(d)
   with closing(s.db):
    bid=legacy_import(s,raw)
    old=s.units(bid)['items']
    member=old[2]['id']
    first=old[1]['id']
    s.db.execute('DELETE FROM book_segmentation')
    s.db.commit()
   s=Store(d)
   with closing(s.db):
    self.assertEqual(s.visible_unit_id(member),first)
    u=s.unit(first)
    self.assertEqual(u['version'],1)
    self.assertEqual(u['parts'][1]['id'],member)
    self.assertEqual(u['parts'][1]['legacy_version'],0)
    self.assertEqual(reader.window(s,bid,anchor=member)['items'][1]['id'],first)
    self.assertEqual(s.units(bid)['total'],len(epub.parse(raw,'context')['units']))
    self.assertTrue(list((pathlib.Path(d)/'backups').glob('*.sqlite')))
    self.assertEqual((pathlib.Path(d)/(bid+'.epub')).read_bytes(),raw)
   s=Store(d)
   with closing(s.db):
    self.assertEqual(s.unit(first)['version'],1)
    self.assertEqual(len(list((pathlib.Path(d)/'backups').glob('*.sqlite'))),1)
 def test_existing_revision_history_is_not_rewritten(self):
  with tempfile.TemporaryDirectory() as d:
   s=Store(d);bid=legacy_import(s);u=s.units(bid)['items'][1];s.edit(u['id'],'人工既有稿',0);s.db.execute('DELETE FROM book_segmentation');s.db.commit();s.db.close()
   s=Store(d);self.assertEqual(s.units(bid)['total'],len(epub.parse(fixture())['units']));self.assertEqual(s.revisions(u['id'])[0]['text'],'人工既有稿');s.db.close()

if __name__=='__main__':unittest.main()
