import pathlib,sys,unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'core'))
from pipeline_progress import describe

class FakeStore:
    db=None
    def __init__(self):self.db=self
    def rows(self,*args):return [{'unit':'a'},{'unit':'b'}]
    def unit(self,id):return {'locked':False}
    def execute(self,*args):return self
    def fetchone(self):return None

class ProgressTests(unittest.TestCase):
    def chapter(self):
        checks={'decisions':[{'id':'unit:a','verdict':'approved'},{'id':'unit:b','verdict':'rejected'},{'id':'unit:c','verdict':'approved'}]}
        return {'stage':'apply','audit':checks,'recheck':checks,'review':'review','review_scope':{'reused':2}}
    def test_waiting_is_not_applied_and_failures_count_once(self):
        p=describe(FakeStore(),self.chapter())
        self.assertEqual((p['waiting_apply'],p['applied'],p['reused'],p['not_passed'],p['unchanged_passed']),(1,0,2,1,1))
    def test_result_separates_applied_reused_pending_relationships(self):
        c=self.chapter();c.update(stage='done',result={'applied':['a'],'reused_units':['d','e'],'pending_units':['b'],'pending_relationships':[{}]})
        p=describe(FakeStore(),c)
        self.assertEqual((p['waiting_apply'],p['applied'],p['reused'],p['not_passed'],p['pending_relationships']),(0,1,2,1,1))
    def test_locked_candidate_is_not_counted_as_waiting_to_apply(self):
        store=FakeStore();store.unit=lambda id:{'locked':True}
        p=describe(store,self.chapter());self.assertEqual(p['waiting_apply'],0);self.assertEqual(p['protected'],1)
    def test_unfinished_checks_do_not_claim_pass(self):
        c=self.chapter();c['recheck']=None
        p=describe(FakeStore(),c);self.assertEqual(p['waiting_apply'],0);self.assertEqual(p['unchanged_passed'],0)
