import copy,sqlite3,sys,unittest
from types import SimpleNamespace
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
from person_context import project,attach
from name_alignment import inspect,findings,requirement,validate_review,remaining,record,filter_saved,invalidate

class AlignmentTests(unittest.TestCase):
    def view(self,source,terms):
        self.unit={'unit_id':'u','source_sha256':'h','source_text':source,'chapter':0}
        return project(terms,[self.unit],'audit')
    def term(self,source,target,**kw):return dict(id=source,kind='人物',source=source,target=target,**kw)
    def test_manual_choice_overrides_only_the_confirmed_occurrence(self):
        view=self.view('レイ、レイ。',[self.term('レイ','雷')])
        view['confirmed_occurrences']=[dict(unit_id='u',source='レイ',target='玲',start_cp=3,end_cp=5)]
        self.assertEqual(inspect(view,'u','雷、玲。')['state'],'surface_sequence_matches')
        self.assertIn('玲',inspect(view,'u','雷、雷。')['missing'])
    def test_repeated_name_not_satisfied_by_one_correct_occurrence(self):
        view=self.view('シゲが来た。シゲが笑った。',[self.term('シゲ','西格')])
        result=inspect(view,'u','西格來了。四郎笑了。')
        self.assertEqual(result['missing'],{'西格':{'expected':2,'observed':1}})
        self.assertEqual(len(findings(result)[0]['mentions']),2)
        self.assertEqual(result['order_candidates'],[])
    def test_full_name_does_not_consume_short_name_twice(self):
        view=self.view('ニア・リストン、ニア。',[self.term('ニア','妮雅',name_forms=[{'source':'ニア・リストン','target':'妮雅・利斯頓','kind':'全名'}])])
        result=inspect(view,'u','妮雅・利斯頓、妮雅。')
        self.assertEqual(result['state'],'surface_sequence_matches')
        self.assertEqual(len(result['mentions']),2);self.assertEqual(len(result['target_mentions']),2)
        self.assertEqual(findings(result),[])
    def test_swapped_forms_need_alignment_not_global_replacement(self):
        view=self.view('アリスはボブを呼んだ。',[self.term('アリス','愛麗絲'),self.term('ボブ','鮑勃')])
        result=inspect(view,'u','鮑勃叫了愛麗絲。')
        self.assertEqual(result['state'],'needs_alignment');self.assertEqual(result['missing'],{})
        self.assertEqual(len(findings(result)),2)
        self.assertEqual(result['order_candidates'],[])
    def test_candidates_are_excluded_and_shared_targets_are_not_identity_proof(self):
        view=self.view('涼。リョウ。',[self.term('涼','涼'),self.term('リョウ','涼')])
        result=inspect(view,'u','涼。涼。')
        self.assertEqual(result['state'],'surface_sequence_matches')
        self.assertNotIn('approved',result)
        candidate=project([],[self.unit],'audit',[{'unit_id':'u','source':'涼','target':'涼'}])
        self.assertEqual(inspect(candidate,'u','涼')['state'],'no_applicable_forms')
    def test_target_positions_and_hash_follow_actual_candidate(self):
        term=self.term('シゲ','西格');view=self.view('シゲ。シゲ。',[term])
        a=inspect(view,'u','西格。西格。');b=inspect(view,'u','西格。別人。')
        self.assertNotEqual(a['target_hash'],b['target_hash'])
        self.assertEqual(a['order_candidates'][1]['target_start_cp'],3)
        snap=dict(self.unit,terms=[term],current_translation='西格。別人。')
        attach(None,'b',snap,'repair')
        self.assertEqual(snap['person_context']['alignments'][0]['state'],'needs_alignment')
        attach(None,'b',snap,'translate')
        self.assertNotIn('alignments',snap['person_context'])

    def reviewed(self):
        source='シゲが来た。シゲが笑った。';text='西格來了。他笑了。'
        view=self.view(source,[self.term('シゲ','西格')]);conflicts=findings(inspect(view,'u',text));req=requirement(conflicts,source,text)
        rows={'mentions':[{'mention_id':m['id'],'kind':kind,'start_cp':a,'end_cp':b,'quote':text[a:b],'reason':'依原文確認指同一人'} for m,kind,a,b in zip(req['mentions'],('translated','pronominal'),(0,5),(2,6))],'extras':[]}
        return source,text,conflicts,req,rows
    def test_explicit_pronoun_requires_each_enabled_verifier(self):
        source,text,conflicts,req,rows=self.reviewed()
        basis=validate_review(req,text,rows,'approved')
        approved={'verdict':'approved','name_alignment_basis':basis,'name_alignments':rows}
        self.assertEqual(remaining(conflicts,source,text,{'audit':approved},['audit','recheck']),conflicts)
        self.assertEqual(remaining(conflicts,source,text,{'audit':approved,'recheck':approved},['audit','recheck']),[])
        self.assertEqual(remaining(conflicts,source,text,{},[]),conflicts)
    def test_missing_duplicate_wrong_and_stale_alignment_is_rejected(self):
        source,text,conflicts,req,rows=self.reviewed()
        for change in ('missing','duplicate','quote','wrong','overlap','bool'):
            bad=copy.deepcopy(rows)
            if change=='missing':bad['mentions'].pop()
            elif change=='duplicate':bad['mentions'][1]=bad['mentions'][0]
            elif change=='quote':bad['mentions'][1]['quote']='別人'
            elif change=='wrong':bad['mentions'][1]['kind']='wrong'
            elif change=='bool':bad['mentions'][0]['start_cp']=False
            else:bad['mentions'][1].update(start_cp=0,end_cp=2,quote='西格')
            with self.subTest(change=change),self.assertRaises(ValueError):validate_review(req,text,bad,'approved')
        with self.assertRaises(ValueError):validate_review(req,text+'改',rows,'approved')
    def test_extra_names_must_be_explicitly_reviewed(self):
        source='シゲ。';text='西格。西格。';view=self.view(source,[self.term('シゲ','西格')])
        req=requirement(findings(inspect(view,'u',text)),source,text)
        rows={'mentions':[{'mention_id':req['mentions'][0]['id'],'kind':'translated','start_cp':0,'end_cp':2,'quote':'西格','reason':'原名'}],'extras':[]}
        with self.assertRaises(ValueError):validate_review(req,text,rows,'approved')
        rows['extras']=[{'start_cp':3,'end_cp':5,'quote':'西格','verdict':'unjustified','reason':'原文未重複'}]
        with self.assertRaises(ValueError):validate_review(req,text,rows,'approved')
        validate_review(req,text,rows,'rejected')
    def test_saved_decision_invalidates_on_negative_evidence_or_content_change(self):
        source,text,conflicts,req,rows=self.reviewed();basis=validate_review(req,text,rows,'approved')
        result={'status':'approved','requirements':['recheck'],'checks':{'recheck':{'verdict':'approved','name_alignment_basis':basis,'name_alignments':rows}}}
        store=SimpleNamespace(db=sqlite3.connect(':memory:'));record(store,'u',req,result)
        self.assertEqual(filter_saved(store,'u',source,text,conflicts),[])
        self.assertEqual(filter_saved(store,'u',source+'變',text,conflicts),conflicts)
        changed=copy.deepcopy(conflicts);changed[0]['mentions'][0]['rule_hashes']=['different-rule']
        self.assertEqual(filter_saved(store,'u',source,text,changed),changed)
        invalidate(store,'u');self.assertEqual(filter_saved(store,'u',source,text,conflicts),conflicts)
        store.db.close()

if __name__=='__main__':unittest.main()
