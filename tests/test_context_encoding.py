import copy,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
from context_encoding import model_view,restore,size
from person_context import project
from chapter_review import public
from review_context import build_context

class EncodingTests(unittest.TestCase):
    def large(self):
        unit={'unit_id':'u','chapter':0,'source_text':'シゲが歩いた。'*200,'source_sha256':'hash','translation':'西格走了。'*200}
        term={'id':'t','version':1,'kind':'人物','source':'シゲ','target':'西格'}
        return project([term],[unit],'audit')
    def test_all_positions_and_evidence_roundtrip_without_shortening(self):
        original=self.large();before=copy.deepcopy(original);view=model_view(original)
        self.assertLess(size(view),size(original))
        self.assertEqual(restore(view),original);self.assertEqual(original,before)
        self.assertEqual(len(restore(view)['mentions']),200)
        self.assertEqual(restore(view)['mentions'][-1]['start_cp'],199*len('シゲが歩いた。'))
    def test_public_and_renderer_use_identical_tables(self):
        person=self.large();snap={'person_context':person,'draft_chapters':[], '_transport_limits':{'version':'bounded_legacy.1'}}
        a=public(snap)['person_context']
        b=next(b['payload'] for b in build_context(snap)['blocks'] if b['path']==['person_context'])
        self.assertEqual(a,b);self.assertEqual(restore(a),person)
    def test_small_and_legacy_payloads_are_not_inflated(self):
        value={'schema_version':'person_projection.v1','entities':[]}
        self.assertEqual(model_view(value),value)
        person=self.large();self.assertEqual(public({'person_context':person})['person_context'],person)

if __name__=='__main__':unittest.main()
