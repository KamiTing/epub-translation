import copy,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
from person_context import project,attach

class PersonContextTests(unittest.TestCase):
    def setUp(self):
        self.term={'id':'t','version':2,'kind':'人物','source':'三原涼','target':'三原涼',
                   'aliases':['尚未揭露的王子'],'name_forms':[{'source':'涼くん','target':'小涼','kind':'敬稱'}]}
        self.unit={'unit_id':'u','chapter':0,'source_sha256':'h','source_text':'涼くん、こちらへ。','translation':'小涼，來這裡。'}
    def test_initial_view_preserves_form_without_identity_or_candidate_leak(self):
        snap=dict(self.unit,terms=[self.term],name_consistency_context={'observed_forms':[{'source':'涼くん','targets':['王子殿下']}]},machine_reviewed_context=[{'graph':{'entities':[{'description':'尚未揭露的王子'}]}}])
        attach(None,'book',snap,'translate')
        self.assertNotIn('name_consistency_context',snap)
        self.assertNotIn('machine_reviewed_context',snap)
        self.assertNotIn('三原涼',str(snap['person_context'])+str(snap['terms']))
        self.assertNotIn('王子',str(snap['person_context'])+str(snap['terms']))
        self.assertEqual(snap['terms'][0]['target'],'小涼')
        self.assertEqual(snap['person_context']['evidence'],[])
    def test_analysis_candidates_are_not_identity_facts(self):
        observation={'unit_id':'u','source':'涼くん','target':'王子殿下'}
        initial=project([self.term],[self.unit],'translate',[observation])
        analysis=project([self.term],[self.unit],'understand',[observation])
        self.assertEqual(len(initial['name_forms']),1)
        candidate=next(f for f in analysis['name_forms'] if f['approval']=='candidate')
        self.assertIsNone(candidate['entity_ref'])
        self.assertEqual(candidate['evidence_refs'],[])
        for evidence in analysis['evidence']:
            if evidence['kind']=='source_occurrence':self.assertEqual(evidence['quote'],'涼くん')
        self.assertEqual(analysis['mentions'][0]['alignment'],'not_verified')
    def test_unrelated_terms_do_not_invalidate_semantic_view(self):
        before=project([self.term],[self.unit],'audit')
        other=dict(self.term,id='other',source='無關人物',target='無關人物',name_forms=[])
        after=project([self.term,other],[self.unit],'audit')
        self.assertEqual(before['semantic_hash'],after['semantic_hash'])
    def test_identical_spelling_does_not_merge_people(self):
        other=dict(self.term,id='other')
        data=project([self.term,other],[self.unit],'audit')
        self.assertEqual(len(data['entities']),2)
        self.assertEqual(len(data['mentions'][0]['form_refs']),2)
    def test_each_stage_has_a_distinct_task_in_its_pinned_projection(self):
        from person_context import STAGES,STAGE_INSTRUCTIONS
        instructions=set()
        for stage in STAGES:
            view=project([self.term],[self.unit],stage)
            self.assertEqual(view['stage_instruction'],STAGE_INSTRUCTIONS[stage])
            instructions.add(view['stage_instruction'])
        self.assertEqual(len(instructions),len(STAGES))
    def test_repair_projects_only_current_work_units(self):
        other=dict(self.unit,unit_id='other',source_text='三原涼だ。')
        snap={'terms':[self.term],'draft_chapters':[{'chapter':0,'units':[self.unit]}],
              '_sources':{'u':{'text':self.unit['source_text'],'source_sha256':'h'},'other':{'text':other['source_text'],'source_sha256':'h2'}}}
        attach(None,'book',snap,'repair')
        self.assertEqual({m['unit_id'] for m in snap['person_context']['mentions']},{'u'})
        self.assertEqual({f['source'] for f in snap['person_context']['name_forms']},{'涼くん'})

    def test_direct_provider_does_not_leak_private_rules_or_manifests(self):
        from providers import prompt
        snap=dict(self.unit,task='translate',terms=[self.term],_person_manifest={'secret':'hidden-manifest'},
                  _machine_name_rules=[{'target':'hidden-future-name'}])
        # A persisted private rule may carry more evidence than the public view.
        # The direct provider must use only that public view, as MCP does.
        for task in ('translate','extract_catalog','understand_chapters'):
            text=prompt(dict(snap,task=task))
            self.assertNotIn('hidden-manifest',text);self.assertNotIn('hidden-future-name',text)
            self.assertIn(self.unit['source_text'],text)

if __name__=='__main__':unittest.main()
