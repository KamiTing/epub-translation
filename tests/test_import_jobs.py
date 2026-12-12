import sys,pathlib,tempfile,unittest,time,threading,json
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'core'))
from store import Store
from import_jobs import Imports
import epub,manuscript

class ImportJobsTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.store=Store(self.tmp.name);self.jobs=Imports(self.store);self.fixture=pathlib.Path(__file__).resolve().parents[1]/'fixtures/sample-ja.epub'
 def tearDown(self):self.store.db.close();self.tmp.cleanup()
 def finish(self,id):
  for _ in range(500):
   r=self.jobs.get(id)
   if r['stage'] in ('completed','failed','cancelled'):time.sleep(.05);return r
   time.sleep(.01)
  self.fail('Import did not terminate')
 def test_publish_and_restart(self):
  r=self.finish(self.jobs.start(self.fixture,'ja','context')['id']);self.assertEqual(r['stage'],'completed');self.assertEqual(len(self.store.books()),1)
  resumed=Imports(self.store);self.assertEqual(resumed.get(r['id'])['stage'],'completed');self.assertNotIn('source_path',resumed.get(r['id']))
 def test_cancel_does_not_publish(self):
  entered=threading.Event();resume=threading.Event();original=manuscript.build
  def parse(*a,**kw):entered.set();resume.wait(2);return original(*a,**kw)
  with patch.object(manuscript,'build',side_effect=parse):
   id=self.jobs.start(self.fixture,'ja','context')['id'];self.assertTrue(entered.wait(2));self.jobs.cancel(id);resume.set();r=self.finish(id)
  self.assertEqual(r['stage'],'cancelled');self.assertEqual(self.store.books(),[]);self.assertFalse((self.store.path/(id+'.epub')).exists());self.assertFalse((self.store.path/(id+'.twbook')).exists())
 def test_failure_cleanup_and_retry(self):
  with patch.object(manuscript,'build',side_effect=ValueError('bad XML')):r=self.finish(self.jobs.start(self.fixture,'ja','context')['id'])
  self.assertEqual(r['stage'],'failed');self.assertEqual(self.store.books(),[])
  self.assertEqual(self.finish(self.jobs.start(self.fixture,'ja','context')['id'])['stage'],'completed')
 def test_streamed_parts_match_original_nodes(self):
  raw=self.fixture.read_bytes();expected=epub.parse(raw,'source')['units'];chunks=[]
  parsed=epub.parse(raw,'context',on_chapter=lambda rows:chunks.extend(rows))
  actual=[p for u in chunks for p in u.get('parts',[u])]
  signature=lambda u:(u['resource'],u['xpath'],list(u['mapping'].values()))
  self.assertEqual(list(map(signature,actual)),list(map(signature,expected)));self.assertEqual(parsed['raw_count'],len(expected));parsed['resources'].close()
 def test_interrupted_stage_cleanup(self):
  id='a'*32;(self.jobs.directory/(id+'.json')).write_text(json.dumps({'id':id,'stage':'parsing'}));(self.jobs.directory/(id+'.epub')).write_bytes(b'partial')
  other=Imports(self.store);self.assertEqual(other.get(id)['stage'],'failed');self.assertFalse((self.jobs.directory/(id+'.epub')).exists());self.assertFalse(self.store.books())

if __name__=='__main__':unittest.main()
