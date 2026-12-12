import io,json,pathlib,sys,tempfile,time,unittest,zipfile
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'core'))
from store import Store,dumps,uid
from test_core import make_epub
import understanding,chapter_review,analysis_windows,stage_windows,book_pipeline

class WindowPreparationTests(unittest.TestCase):
 def test_large_chapter_reaches_window_planner_without_relaxing_wire_limit(self):
  data=io.BytesIO()
  with zipfile.ZipFile(io.BytesIO(make_epub('ja'))) as old,zipfile.ZipFile(data,'w') as new:
   for info in old.infolist():
    body=old.read(info.filename)
    if info.filename=='OEBPS/chapter.xhtml':
     body=('<html xmlns="http://www.w3.org/1999/xhtml"><head><title>長大章</title></head><body>'+''.join('<p>'+('あいうえお。'*1400)+'</p>' for _ in range(50))+'</body></html>').encode()
    new.writestr(info,body)
  with tempfile.TemporaryDirectory() as directory:
   store=Store(directory)
   try:
    bid=store.import_book(data.getvalue(),'ja','source')
    selected=[c['id'] for c in understanding.chapter_index(store,bid) if c['units']]
    with self.assertRaises(ValueError):understanding.prepare(store,bid,selected,400000,[])
    source=understanding.prepare(store,bid,selected,400000,[],for_windows=True)
    self.assertGreater(source['source_chars'],400000)
    for chapter in source['source_chapters']:
     for row in chapter['units']:
      u=store.unit(row['unit_id']);store.edit(u['id'],u['source_text'],u['version'])
    with self.assertRaises(ValueError):chapter_review.prepare(store,bid,selected,400000,[],mode='combined')
    with patch('providers.api_call') as call:
     snap=chapter_review.prepare(store,bid,selected,5000,[],mode='combined',for_windows=True)
     config={'backend':'chat','model':'long','max_source_chars':160000}
     packets=analysis_windows.plan(snap,config)
    call.assert_not_called()
    self.assertGreater(len(dumps(snap).encode()),3*1024*1024)
    self.assertGreater(len(packets),1)
    ids=list(chapter_review.units(snap))
    self.assertEqual([key for p in packets for key in chapter_review.units(p)],ids)
    self.assertTrue(all(stage_windows.fits(p,config) for p in packets))
    for p in packets:
     for key,u in chapter_review.units(p).items():self.assertEqual(u['source_text'],snap['_sources'][key]['text'])
    review_id=uid()
    result={'candidates':[],'entity_graph':{'entities':[],'aliases':[],'relations':[]}}
    with store.db:store.db.execute('INSERT INTO chapter_reviews VALUES(?,?,?,?,?,?,?)',(review_id,bid,None,dumps(snap),dumps(result),None,time.time()))
    with self.assertRaises(ValueError):book_pipeline.check_snapshot(store,review_id,'audit')
    audit=book_pipeline.check_snapshot(store,review_id,'audit',for_windows=True)
    checks=stage_windows.plan(audit,config)
    self.assertEqual([i['id'] for p in checks for i in p['check_items']],['unit:'+key for key in ids])
    self.assertTrue(all(stage_windows.fits(p,config) for p in checks))
   finally:store.db.close()
 def test_host_assembly_limit_is_distinct_and_does_not_truncate(self):
  with tempfile.TemporaryDirectory() as directory:
   store=Store(directory)
   try:
    bid=store.import_book(make_epub('ja'),'ja','source')
    selected=[c['id'] for c in understanding.chapter_index(store,bid) if c['units']]
    with patch.object(understanding,'MAX_HOST_SOURCE_CHARS',1),self.assertRaisesRegex(ValueError,'本機分窗準備'):
     understanding.prepare(store,bid,selected,400000,[],for_windows=True)
   finally:store.db.close()

if __name__=='__main__':unittest.main()
