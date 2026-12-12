import copy,unittest
import glossary_dependencies as deps

class DependencyTests(unittest.TestCase):
 def setUp(self):
  self.term={'id':'term','book':'book','version':1,'kind':'人物','source':'春人','target':'春人','aliases':['ハル'],'name_forms':[],'note':''}
  self.snapshot={'_sources':{'u':{'text':'ハルは歩いた。'}},'_glossary':[self.term]}
 def test_alias_occurrence_keeps_semantic_dependency(self):
  changed=copy.deepcopy(self.term);changed['target']='晴人'
  self.assertFalse(deps.matches(self.snapshot,[changed]))
 def test_storage_fields_do_not_invalidate(self):
  changed=copy.deepcopy(self.term);changed.update(id='new',book='copy',version=8)
  self.assertTrue(deps.matches(self.snapshot,[changed]))
 def test_new_matching_name_form_invalidates(self):
  old=dict(self.term,aliases=[]);snapshot=dict(self.snapshot,_glossary=[old])
  changed=dict(old,name_forms=[{'source':'ハル','target':'小春','kind':'小名'}])
  self.assertFalse(deps.matches(snapshot,[changed]))
 def test_editorial_guidance_is_always_relevant(self):
  guidance=dict(self.term,kind='記憶',source='文體',target='保留敬語')
  self.assertFalse(deps.matches(self.snapshot,[self.term,guidance]))
 def test_removing_matching_term_invalidates(self):
  self.assertFalse(deps.matches(self.snapshot,[]))
 def test_legacy_without_source_proof_remains_strict(self):
  changed=dict(self.term,version=2)
  self.assertFalse(deps.matches({'_glossary':[self.term]},[changed]))
