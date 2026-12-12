import itertools,pathlib,sys,unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'core'))
from workflow_policy import normalize,stages,adoption_decision

class WorkflowPolicyTests(unittest.TestCase):
 def test_all_stage_combinations(self):
  for audit,recheck in itertools.product((False,True),repeat=2):
   with self.subTest(audit=audit,recheck=recheck):
    value={'audit':audit,'recheck':recheck}
    self.assertEqual(stages(value),('translate','understand',*(['audit'] if audit else []),*(['recheck'] if recheck else []),'apply'))
 def test_disabling_checks_does_not_clear_negative_evidence(self):
  policy={'audit':False,'recheck':False}
  for verdict in ('rejected','uncertain'):
   self.assertFalse(adoption_decision(policy,'target',{'audit':{'target_hash':'target','verdict':verdict}})['can_apply'])
  self.assertEqual(adoption_decision(policy,'target',{})['reason'],'unchecked_by_policy')
 def test_different_targets_cannot_combine(self):
  checks={'audit':{'target_hash':'candidate','verdict':'approved'},'recheck':{'target_hash':'original','verdict':'approved'}}
  self.assertEqual(adoption_decision(None,'candidate',checks)['missing'],['recheck'])
 def test_manual_all_requires_confirmation_even_without_changes(self):
  policy={'audit':False,'recheck':False,'adoption':'manual','manual_scope':'all_units'}
  self.assertEqual(adoption_decision(policy,'target',{},changed=False)['reason'],'await_human')
  self.assertTrue(adoption_decision(policy,'target',{},changed=False,human_approved=True)['can_apply'])
  self.assertFalse(adoption_decision(policy,'target',{},human_approved=True,protected=True)['can_apply'])
 def test_policy_validation_and_default_isolation(self):
  for value in ({'audit':1},{'extra':True},{'manual_scope':'all_units'}):
   with self.assertRaises(ValueError):normalize(value)
  first=normalize();first['audit']=False
  self.assertTrue(normalize()['audit'])
