import copy,sqlite3,sys,unittest
from pathlib import Path
import threading
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
import knowledge_store as knowledge
from person_context import project,attach
from input_integrity import InputBlocked
from store import Store

class ProjectionStore:
    """Exercise production transactions without the full book or search indexes."""
    atomic_write=Store.atomic_write
    def __init__(self):
        self.db=sqlite3.connect(':memory:')
        self.lock=threading.RLock()


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.store=ProjectionStore()
        self.term={'id':'person','version':1,'kind':'人物','source':'シゲ','target':'西格','name_forms':[]}
        self.units=[{'unit_id':'u','chapter':0,'source_sha256':'source1','source_text':'シゲは来た。','translation':'西格來了。'}]
    def tearDown(self):self.store.db.close()
    def record(self,stage='audit',term=None):
        p=project([term or self.term],self.units,stage)
        return p,knowledge.record_projection(self.store,'b',p,self.units)
    def test_roundtrip_and_idempotence(self):
        p,m=self.record();count=self.store.db.execute('SELECT COUNT(*) FROM knowledge_items').fetchone()[0]
        self.assertEqual(knowledge.read_projection(self.store,'b',m,self.units),p)
        self.assertEqual(self.record()[1],m)
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM knowledge_items').fetchone()[0],count)
        self.assertGreater(self.store.db.execute('SELECT COUNT(*) FROM knowledge_dependencies').fetchone()[0],0)
    def test_old_manifest_keeps_original_form_and_dependency_versions(self):
        old,manifest=self.record()
        new,new_manifest=self.record(term=dict(self.term,target='希格',version=2))
        self.assertNotEqual(manifest,new_manifest)
        self.assertEqual(knowledge.read_projection(self.store,'b',manifest,self.units),old)
        self.assertEqual(knowledge.read_projection(self.store,'b',new_manifest,self.units),new)
        old_m=manifest['layers']['mentions'][0];new_m=new_manifest['layers']['mentions'][0]
        self.assertGreater(new_m['version'],old_m['version'])
    def test_no_cross_book_or_source_version_read(self):
        p,m=self.record()
        with self.assertRaises(InputBlocked):knowledge.read_projection(self.store,'other',m,self.units)
        for change in ({'source_sha256':'changed'},{'source_text':'シゲは去った。'}):
            with self.assertRaises(InputBlocked):knowledge.read_projection(self.store,'b',m,[dict(self.units[0],**change)])
    def test_corrupt_span_fails_before_insert(self):
        p=project([self.term],self.units,'audit');p['mentions'][0]['end_cp']=1
        with self.assertRaises(InputBlocked):knowledge.record_projection(self.store,'b',p,self.units)
        self.assertFalse(self.store.db.execute("SELECT 1 FROM sqlite_master WHERE name='knowledge_items'").fetchone())
    def test_stage_projection_does_not_recover_hidden_analysis_candidates(self):
        candidate={'unit_id':'u','source':'シゲ','target':'四郎'}
        p=project([self.term],self.units,'understand',[candidate]);knowledge.record_projection(self.store,'b',p,self.units)
        snap=dict(self.units[0],terms=[self.term]);attach(self.store,'b',snap,'translate')
        self.assertNotIn('四郎',str(snap['person_context']))
        self.assertEqual(snap['person_context']['evidence'],[])
        self.assertIn('_person_manifest',snap)
        attach(None,'b',snap,'translate')
        self.assertNotIn('_person_manifest',snap)
    def test_payload_and_dependency_tampering_is_rejected(self):
        p,m=self.record();bad=copy.deepcopy(m);bad['metadata']['stage']='translate'
        with self.assertRaises(InputBlocked):knowledge.read_projection(self.store,'b',bad,self.units)
        self.store.db.execute('DELETE FROM knowledge_dependencies')
        with self.assertRaises(InputBlocked):knowledge.read_projection(self.store,'b',m,self.units)

if __name__=='__main__':unittest.main()
