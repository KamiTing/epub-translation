import sys,pathlib,json,copy,unittest
from unittest.mock import Mock
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'core'))
from audit_history import enrich

class HistoryTests(unittest.TestCase):
 def setup_history(self,after='新譯文'):
  decision={'id':'unit:u','verdict':'rejected','reason':'理由','evidence':{'unit_id':'u','quote':'原文'}}
  result={'decisions':[decision]}
  snap={'draft_chapters':[{'units':[{'unit_id':'u','editable_translation':'舊譯文','proposed_translation':after,'source_text':'原文'}]}],'check_items':[{'id':'unit:u','kind':'unit','unit_id':'u'}]}
  store=Mock();store.db.execute.return_value.fetchone.return_value=None
  store.rows.return_value=[{'data':json.dumps(result),'snapshot':json.dumps(snap)}]
  return store,{'run':'r','chapter':0,'audit':copy.deepcopy(result)},snap
 def test_historical_versions_not_current_unit(self):
  store,detail,_=self.setup_history();c=enrich(store,detail)['audit']['decisions'][0]['comparison']
  self.assertEqual((c['before'],c['after'],c['changed']),('舊譯文','新譯文',True));store.unit.assert_not_called()
 def test_rejected_unchanged_is_not_invented_patch(self):
  store,detail,_=self.setup_history('舊譯文');c=enrich(store,detail)['audit']['decisions'][0]['comparison'];self.assertFalse(c['changed'])
 def test_no_matching_snapshot_has_no_fabricated_comparison(self):
  store,detail,_=self.setup_history();detail['audit']['decisions'][0]['reason']='另一份判斷';self.assertFalse(enrich(store,detail)['audit']['decisions'][0]['comparison']['available'])
 def test_recheck_can_revert_to_original(self):
  store,detail,snap=self.setup_history('舊譯文');detail['recheck']=detail.pop('audit');c=enrich(store,detail)['recheck']['decisions'][0]['comparison'];self.assertFalse(c['changed'])
 def test_fragment_time_requires_every_matching_part(self):
  from audit_history import _decision_times
  a,b=[dict(id='part:'+key,target_version=key,verdict='approved') for key in ('a','b')]
  detail=dict(audit=dict(decisions=[dict(id='unit:u',fragment_decisions=[a,b])]))
  rows=[dict(data=json.dumps(dict(decisions=[vote])),created=t) for vote,t in ((a,400),(b,300))]
  self.assertEqual(_decision_times(None,detail,'audit',rows,None)['unit:u'],400)
  self.assertIsNone(_decision_times(None,detail,'audit',rows[:1],None)['unit:u'])

if __name__=='__main__':unittest.main()
