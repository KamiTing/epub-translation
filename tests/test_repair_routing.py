"""P3d. The host determines scope, the enabled checkers still decide on a new draft."""
import json
import unittest
from unittest.mock import patch
import test_machine_resolution as mr
import machine_resolution as machine
import review_provider
import server
from store import Conflict,dumps
from test_model_roles import sample,JA


class Routing(unittest.TestCase):
    def run_case(self,mode,pause=None):
        t=mr.MachineResolutionTests()
        t.setUp()
        self.addCleanup(t.tearDown)
        t.configure()
        t.pause_on=pause
        name=mode=='term'
        t.reject_units=False
        t.bid=t.store.import_book(sample('ルナは海を見ていた。今日はとても良いお天気だと思いました。こんな日には何があるだろう。' if name else '空は青く澄み渡っていた。今日はとても良いお天気だと思いました。こんな日には何があるだろう。',JA),'ja','source')
        k=t.store.units(t.bid,0)['items'][0]['id']
        t.chapters=[0]
        if name:t.store.save_term(t.bid,dict(source='ルナ',target='露娜',kind='人物'))
        t.store.revision(t.store.unit(k),'ルナ眺望著大海。' if name else '當時天空水藍。'+('當時' if mode=='hold' else ''),'模型',select=True,expected=0)
        old=t.model
        def mock(base,route,payload,*args,**kw):
            response=old(base,route,payload,*args,**kw)
            snap=json.loads(payload['messages'][-1]['content'].rsplit('\n',1)[-1])
            if mode=='omission' and snap.get('resolution_phase')=='repair':
                span=snap['resolution_context']['spans'][0]
                response['choices'][0]['message']['content']=dumps(dict(replacements=[
                    dict(span_id=span['span_id'],before='',after='我覺得今天天氣很好。')]))
            if not name and snap.get('check_stage'):
                value=json.loads(response['choices'][0]['message']['content'])
                if not (mode=='opposed' and snap['check_stage']=='audit'):
                    u=value['decisions'][0]
                    u['verdict']='rejected'
                    if mode=='omission':
                        u['omissions']=[dict(quote='今日はとても良いお天気だと思いました。',at=7,left='天空水藍。',right='')]
                    elif mode!='ambiguous':u['repair_span']=dict(kind='wording',before='當時',start_cp=0,end_cp=2)
                    response['choices'][0]['message']['content']=dumps(value)
            return response
        t.model=mock
        t.decision='defer'
        result=t.run_one()
        if pause:
            self.assertEqual(result['state'],'paused',result['error'])
            with patch.object(review_provider,'api_call',side_effect=t.model):
                server.pipeline_action(t.bid,result['id'],dict(action='resume',profiles=result['config']))
                result=t.wait(result['id'])
        self.assertIn(result['state'],('completed','completed_with_warnings'),result.get('error'))
        record,=machine.details(t.store,result['id'],0)
        self.assertEqual(record['result']['status']=='approved',mode in ('term','wording','omission'),record['result'])
        self.assertEqual(record['route'],dict(term='term',omission='span',wording='span',opposed='judge',
                                            ambiguous='judge',hold='hold')[mode])
        if mode in ('term','wording','omission'):
            self.assertEqual(set(record['result']['checks']),{'audit','recheck'})
            self.assertEqual(record['after'],'露娜眺望著大海。' if name else '當時天空水藍。我覺得今天天氣很好。' if mode=='omission' else '局修：天空水藍。')
            db=t.store.db
            run=dict(db.execute("SELECT * FROM book_pipelines WHERE id=?",(result['id'],)).fetchone())
            row=dict(db.execute("SELECT * FROM pipeline_chapters WHERE run=?",(result['id'],)).fetchone())
            machine.results(t.store,run,row)
            with db:
                db.execute("UPDATE machine_resolution_attempts SET plan=json_set(plan,'$.context._direct.spans[0].start_cp',1) WHERE run=?",(result['id'],))
            with self.assertRaises((Conflict,ValueError)):
                machine.results(t.store,run,row)
        else:
            self.assertEqual(record['after'],record['before'])
        return [s[0] for s in t.steps]

    def test_missing_sentence_is_inserted_then_verified(self):
        self.assertEqual(self.run_case('omission'),['repair','verify','verify'])

    def test_exact_term_only_verifies_and_resume_does_not_repeat(self):
        self.assertEqual(self.run_case('term','verify'),['verify','verify'])

    def test_same_span_goes_straight_to_one_repair_then_both_checks(self):
        self.assertEqual(self.run_case('wording','repair'),['repair','verify','verify'])

    def test_disagreement_still_needs_judgment(self):
        self.assertEqual(self.run_case('opposed'),['judge'])

    def test_freeform_only_does_not_bypass_judgment(self):
        self.assertEqual(self.run_case('ambiguous'),['judge'])

    def test_no_guess_on_repeated_text(self):
        self.assertEqual(self.run_case('hold'),[])
