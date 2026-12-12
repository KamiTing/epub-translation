import copy,pathlib,sys,unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'core'))
from reuse_evidence import content_basis,unit_plan
class EvidenceTests(unittest.TestCase):
 def setUp(self):
  self.basis=content_basis('source','selected');self.e={'basis':self.basis,'dependencies':[], 'analysis_current':True}
 def test_manual_dispositions_settle_only_covered_target(self):
  self.e.update(target_covered=True,findings=[{'resolution':'resolved'},{'resolution':'dismissed'}])
  before=copy.deepcopy(self.e)
  self.assertEqual(unit_plan(self.basis,self.e,[])['completion_basis'],'reviewed_with_human_dispositions')
  self.assertEqual(self.e,before)
  self.e['target_covered']=False
  self.assertNotEqual(unit_plan(self.basis,self.e,[])['next_action'],'none')
 def test_different_targets_never_combine_approvals(self):
  self.e.update(audit={'verdict':'approved','target_hash':'candidate'},recheck={'verdict':'approved','target_hash':self.basis['target_hash']})
  self.assertEqual(unit_plan(self.basis,self.e,[])['next_action'],'audit')
 def test_changed_content_and_unresolved_issue(self):
  self.e.update(human_unit_approved=True)
  self.assertEqual(unit_plan(content_basis('source','changed'),self.e,[])['validity'],'stale')
  self.e.pop('human_unit_approved');self.e['findings']=[{'resolution':'open'}]
  self.assertEqual(unit_plan(self.basis,self.e,[])['next_action'],'await_human')
 def test_protection_is_not_approval_and_draft_blocks(self):
  self.assertEqual(unit_plan(self.basis,self.e,[],protected=True)['next_action'],'audit')
  self.e['human_unit_approved']=True
  self.assertEqual(unit_plan(self.basis,self.e,[],working_copy=True)['next_action'],'await_human')
