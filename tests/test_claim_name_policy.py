"""K06/K09. Synthetic texts only. No provider or production library."""
import copy
import json
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import test_independent_checks as pipeline
import claim_guard
import fact_memory
import name_policy
import person_context
import receipt_scope
import reference_scope
import review_state
from store import Conflict, dumps


def records():
    def claim(i, text):
        return dict(id=i, subject=i, object='職務', kind='attribute', statement=text,
                    certainty='explicit', evidence_refs=[i])
    claims = [claim('a','原任專務的澪接任社長。'), claim('b','凜是副社長。')]
    people = [dict(id=k,kind='person',canonical_source=n,target=n,description=c['statement'])
              for k,n,c in zip(('a','b'),('澪','凜'),claims)]
    graph = dict(entities=people,claims=claims,relations=[],aliases=[])
    facts = dict(claims=claims,entity_dependencies={'a':['a'],'b':['b']},
                 evidence=[dict(id=k,quote=q) for k,q in zip(('a','b'),
                           ('専務取締役であった澪が社長になった。','凜は副社長だ。'))],
                 summary_sentences=[dict(id=c['id'],text=c['statement'],claim_refs=[c['id']]) for c in claims])
    return facts,graph


class Publication(unittest.TestCase):
    def test_role_question_can_anchor_an_adjacent_denial_but_not_appoint_a_person(self):
        question,answer='「澪駅長なら中ですか」','「もう駅長じゃないわ。二階よ」'
        def problem(text,gap='\n\n',response=answer,unit='u',certainty='contextual'):
            f,g=records()
            f['claims'][0].update(statement=text,object='駅長',evidence_refs=['a','reply'],certainty=certainty)
            f['evidence'][0].update(unit_id='u',start_cp=0,end_cp=len(question),quote=question)
            start=len(question)+len(gap)
            f['evidence'].append(dict(id='reply',unit_id=unit,start_cp=start,end_cp=start+len(response),quote=response))
            snap={'_sources':{'u':{'text':question+gap+response}}}
            claim_guard.link_replies(snap,f,g)
            return [i for i in claim_guard.inspect(f,g) if i['kind']=='claims' and i['id']=='a']
        self.assertFalse(problem('澪已不再是站長。'))
        self.assertFalse(problem('澪已不再是站長。',response='「もう駅長ではありません」'))
        self.assertTrue(problem('澪是站長。',response='「もう駅長ではありません」'))
        self.assertTrue(problem('澪是站長。'))
        self.assertTrue(problem('澪已不再是站長。',gap='話題を変えた。'))
        self.assertTrue(problem('澪已不再是站長。',response='「凜はもう駅長じゃないわ」'))
        self.assertTrue(problem('澪已不再是站長。',response='「もう駅長じゃないの？」'))
        self.assertTrue(problem('澪已不再是站長。',unit='other'))
        self.assertTrue(problem('澪已不再是站長。',certainty='explicit'))

    def test_roles_are_scoped_to_period_polarity_and_direct_proof(self):
        check = claim_guard._check
        self.assertFalse(check('現任站長。',['今の駅長だ。'],explicit=True))
        self.assertFalse(check('目前站長。',['今の駅長だ。'],explicit=True))
        self.assertFalse(check('曾任船長。',['船長を務めていた。']))
        self.assertFalse(check('曾任站長。',['先月まで駅長を務めたのは姉だった。']))
        self.assertTrue(check('曾任站長。',['駅長を務めたい。']))
        self.assertTrue(check('現任船長。',['船長を務めていた。','「船長、出航しますか」']))
        self.assertTrue(check('現任站長。',['今の副駅長だ。']))
        self.assertTrue(check('未升任隊長。',['隊長になった。']))
        self.assertTrue(check('並非現任船長。',['今の船長だ。']))
        quotes=['隊長になったらしい。まだ副隊長だ。']
        self.assertTrue(check('現任隊長。',quotes,explicit=True))
        self.assertFalse(check('仍是副隊長。',quotes,explicit=True))
        self.assertFalse(check('聽說升任隊長。',quotes,explicit=True))

    def test_identity_timing_and_direction(self):
        f,g=records()
        f['evidence'][0]['quote']='澪は専務、凜は社長です。'
        f['claims'][0]['statement']='澪現任社長。'
        self.assertIn('a',claim_guard.blocked(f,claim_guard.inspect(f,g)))
        f['claims'][0].update(kind='relation',object='b',statement='澪是凜的母親。')
        f['evidence'][0]['quote']='澪の母は凜です。'
        self.assertTrue(any(i['reason']=='關係主客方向相反' for i in claim_guard.inspect(f,g)))
        self.assertTrue(claim_guard._check('來了３人。',['2人が来た。']))
        self.assertTrue(claim_guard._check('是社長。',['社長かもしれない。'],explicit=True))

    def test_claim_fields_and_independent_derivatives(self):
        f,g = records()
        self.assertEqual(claim_guard.inspect(f,g), [])
        for wrong in ['原任常務的澪接任社長。','原任社長的澪現任專務。','澪不是社長。','澪是會長。']:
            with self.subTest(wrong=wrong):
                f,g = records()
                f['claims'][0]['statement'] = wrong
                self.assertEqual(fact_memory.restrict(g,f), {'b'})
                self.assertEqual([e['id'] for e in g['entities']], ['b'])
        f,g = records()
        f['evidence'][0]['quote']='澪は来た。'
        self.assertEqual(fact_memory.restrict(g,f), {'b'})
        f,g = records()
        g['entities'][0]['description']='澪是常務。'
        self.assertEqual(fact_memory.restrict(g,f), {'b'})
        f,g = records()
        f['summary_sentences'][0]['text']='澪是常務。'
        approved = fact_memory.restrict(g,f)
        self.assertEqual(approved, {'a','b'})
        self.assertEqual([s['id'] for s in claim_guard.summaries(f,approved,claim_guard.inspect(f,g))], ['b'])

    def test_merge_cannot_borrow_the_other_persons_current_post(self):
        f,g=records()
        f['evidence'][0]['quote']='澪は駅長だった。'
        f['evidence'][1]['quote']='凜は今の駅長です。'
        for claim,person,text in zip(f['claims'],g['entities'],['澪是前任站長。','凜是現任站長。']):
            claim.update(statement=text,object='駅長')
            person.update(description=text)
        def visible(text):
            f['summary_sentences']=[dict(id='both',text=text,claim_refs=['a','b'])]
            issues=claim_guard.inspect(f,g)
            self.assertEqual(claim_guard.blocked(f,issues),set())
            return bool(claim_guard.summaries(f,{'a','b'},issues))
        self.assertTrue(visible('澪是前任站長，凜是現任站長。'))
        self.assertFalse(visible('澪現任站長。'))
        self.assertFalse(visible('凜是前任站長，澪現任站長。'))
        self.assertEqual(list(claim_guard._direct('澪是站長的女兒。',{'澪':{'a'}})),[])

    def test_civic_office_cannot_move_to_a_relative_or_become_current_by_merging(self):
        f,g=records()
        for c,person,evidence,note in zip(f['claims'],g['entities'],f['evidence'],
                  ('澪是近衛騎士團團長的女兒。','凜是前任近衛騎士團長。')):
            c.update(statement=note,object='身分')
            person.update(description=note)
            evidence.update(quote=note)
        def visible(*sentences):
            f['summary_sentences']=[dict(id=str(i),text=t,claim_refs=['a','b'])
                                    for i,t in enumerate(sentences)]
            issues=claim_guard.inspect(f,g)
            self.assertEqual(claim_guard.blocked(f,issues),set())
            return [s['id'] for s in claim_guard.summaries(f,{'a','b'},issues)]
        self.assertEqual(visible('澪是近衛騎士團團長之女。','凜是前任近衛騎士團團長。',
                                 '澪擔任近衛騎士團長。','凜現任近衛騎士團長。',
                                 '凜是騎士團長。','凜不是前任近衛騎士團長。'),['0','1'])
        f['claims'][0].update(statement='澪是宰相。',certainty='hypothesis')
        f['claims'][1].update(statement='凜是現任副宰相。')
        for c,person,evidence in zip(f['claims'],g['entities'],f['evidence']):
            person.update(description=person['target']+'。')
            evidence.update(quote=c['statement'])
        self.assertEqual(visible('凜是副宰相。','澪是宰相。','凜是宰相。','凜並非現任副宰相。'),['0'])
        f['claims'][0].update(statement='提議由澪擔任宰相。',certainty='explicit')
        f['evidence'][0].update(quote=f['claims'][0]['statement'])
        self.assertEqual(visible('澪是宰相。','提議由澪擔任宰相。'),['1'])

    def test_kinship_keeps_direction_through_merging_and_target_names(self):
        f,g=records()
        g['entities'][0].update(target='小澪',description='澪。')
        g['entities'][1].update(target='阿凜',description='凜。')
        f['evidence'][0]['quote']='澪の姉は凜です。'
        f['claims'][0].update(kind='relation',object='b',statement='阿凜是小澪的姊姊。')
        f['summary_sentences']=[dict(id=str(i),text=t,claim_refs=['a']) for i,t in enumerate([
            '阿凜是小澪的姊姊。','小澪的姐姐是阿凜。','小澪是阿凜的姊姊。','小澪的妹妹是阿凜。'])]
        issues=claim_guard.inspect(f,g)
        self.assertEqual([s['id'] for s in claim_guard.summaries(f,{'a','b'},issues)],['0','1'])
        f['claims'][0]['statement']='小澪是阿凜的姊姊。'
        self.assertIn('a',claim_guard.blocked(f,claim_guard.inspect(f,g)))

    def test_old_approval_read_without_mutation_and_scoped_revocation(self):
        f,g=records()
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        store=SimpleNamespace(db=db)
        f['claims'][0]['statement']='澪是常務。'
        db.execute('create table chapter_reviews(id,data)')
        db.execute("insert into chapter_reviews values('r',?)",(dumps(dict(entity_graph=g)),))
        fact_memory.save(store,'r','x',f)
        db.execute('update fact_memories set approved=?,active=?',(dumps(['a','b']),dumps(f['summary_sentences'])))
        original=db.execute('select * from fact_memories').fetchone()
        self.assertEqual([c['id'] for c in fact_memory.active(store,'r')['claims']], ['b'])
        self.assertEqual([e['id'] for e in fact_memory.project_graph(store,'r',g)['entities']], ['b'])
        self.assertEqual(db.execute('select * from fact_memories').fetchone(),original)
        groups=[dict(targets=[k],fact_reads={'r':dict(claims=[k])}) for k in ('a','b')]
        self.assertEqual(receipt_scope._retired_reads(store,{},dict(groups=groups)), {'a'})
        fact_memory.activate(store,'r',{'a','b'})
        self.assertEqual(json.loads(db.execute('select approved from fact_memories').fetchone()[0]),['b'])
        fact_memory.reject(store,'r',{'b'})
        self.assertEqual(receipt_scope._retired_reads(store,{},dict(groups=groups)), {'a','b'})


def packet(stage, text, terms=(), choices=()):
    raw='ソラさんは待った。ソラさんは帰った。'
    row=dict(unit_id='u',translation='初稿',editable_translation='初稿',proposed_translation=text)
    snap=dict(draft_chapters=[dict(chapter=0,units=[row])],terms=terms,
              _sources={'u':dict(text=raw,source_sha256='sha')},_occurrence_choices=choices)
    return person_context.attach(None,None,snap,stage)


class Spelling(unittest.TestCase):
    def test_same_rules_different_drafts_missing_page_and_mixed_omission(self):
        keep='ソラさん等了一會。ソラさん回家了。'
        guess='空叔等了一會。空叔回家了。'
        stages=['understand','audit','repair','recheck','verify']
        packets=[packet(stage, guess if stage=='recheck' else keep) for stage in stages]
        receipts=[name_policy.receipt(p,'u') for p in packets]
        self.assertTrue(all(r['rules']==receipts[0]['rules'] for r in receipts))
        self.assertNotEqual(receipts[1]['target_hash'],receipts[3]['target_hash'])
        self.assertEqual(len(set(receipts[0]['rules'])),2)
        p=packets[0]
        ok=dict(can_apply=True,reason='approved')
        retained=name_policy.protect(p,'u',keep,ok,{'audit':dict(name_policy=receipts[1])})
        self.assertTrue(retained['name_pending'])
        self.assertFalse(retained['can_apply'])
        self.assertFalse(name_policy.protect(p,'u',keep,ok,{'audit':{}})['can_apply'])
        self.assertFalse(name_policy.protect(p,'u',keep,ok,{'audit':dict(name_policy=receipts[3])})['can_apply'])
        self.assertFalse(name_policy.protect(p,'u',keep,dict(can_apply=False,reason='rejected'))['can_apply'])
        for wrong in [guess,keep.replace('ソラさん','空叔',1)]:
            self.assertFalse(name_policy.protect(p,'u',wrong,ok)['can_apply'])
        self.assertEqual(name_policy.protect(p,'u',keep.replace('回家了','は帰った'),ok)['reason'],'possible_omission')

    def test_occurrence_overrides_one_only_and_withdrawal_does_not_leak(self):
        term=dict(id='n',version=1,kind='人物',source='ソラさん',target='空先生')
        choice=dict(unit_id='u',source='ソラさん',target='小空',start_cp=0,end_cp=4)
        text='小空等了一會。空先生回家了。'
        both=packet('audit',text,[term],[choice])
        only=packet('repair',text,[term])
        withdrawn=packet('verify',text)
        def states(p):
            return [r['state'] for r in name_policy.policy(p)['u']['positions']]
        self.assertEqual(states(both),['occurrence','registered'])
        self.assertEqual(states(only),['registered','registered'])
        self.assertEqual(states(withdrawn),['pending','pending'])
        self.assertNotIn('空先生',dumps(name_policy.policy(withdrawn)))
        self.assertNotEqual(name_policy.receipt(both,'u'),name_policy.receipt(only,'u'))
        self.assertFalse(name_policy.protect(both,'u','空先生來了。',dict(can_apply=True,reason='ok'))['can_apply'])
        self.assertEqual(list(name_policy.rules('テレビを消した。','u',[],[],[])),[])

    def test_only_suggest_same_speech_never_approve(self):
        item=dict.fromkeys(reference_scope.FIELDS,'')
        item.update(kind='address',form='short',row='1',speaker='小花',listener='小夏',
                    quote='叫你小夏嗎？',surface='小夏')
        block=SimpleNamespace(block='b',ordinal=6,text='「我叫小花。叫你小夏嗎？」',source_evidence=lambda a,b:{})
        data=dict(rows=[dict(id='1',target=[block],other=[])],refs=['x'],languages=['zh-Hant'],
                  meta=[dict(edition='e',volume='v')],direction='zh-only')
        original=copy.deepcopy(item)
        with self.assertRaisesRegex(Conflict,'同段有可核對'):
            reference_scope.validate_item(data,item)
        self.assertEqual(item,original)
        block.text='「我叫小花。」「叫你小夏嗎？」'
        with self.assertRaises(Conflict) as caught:
            reference_scope.validate_item(data,item)
        self.assertNotIn('同段',str(caught.exception))


class Queue(unittest.TestCase):
    initialize=pipeline.Delivery.initialize
    execute=pipeline.Delivery.execute
    provider=pipeline.Delivery.provider
    initial=pipeline.Delivery.initial

    def test_machine_keeps_placeholder_without_reasking_or_publishing(self):
        import editions
        with patch.object(pipeline,'source',return_value=pipeline.source(['「ソラさん、鍵を持っている？」',*pipeline.LINES[1:]])):
            pipeline.Delivery.setUp(self)
        self.reject=False
        answer=pipeline.graph_reply(self.keys)
        answer['claims'].pop()
        answer['counter_evidence']=[]
        with patch.object(pipeline,'DRAFTS',['「ソラさん，你有帶鑰匙嗎？」',*pipeline.DRAFTS[1:]]), \
                patch.object(pipeline,'graph_reply',return_value=answer):
            first=self.execute(dict(review_mode='machine'))
            self.assertEqual(first['state'],'completed_with_warnings',first.get('error'))
            self.assertGreater(editions.preview(self.store,self.bid)['publication']['text_pending'],0)
            self.execute(dict(review_mode='machine'))
            self.assertEqual(self.calls,[])
            self.assertGreater(editions.preview(self.store,self.bid)['publication']['text_pending'],0)

    def test_bad_description_cannot_return_through_graph_retry_or_human_ack(self):
        import resolution_graph
        case=pipeline.Projection()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.data['entity_graph']['entities'][0]['description']='現任部長。'
        case.store.db.execute('UPDATE chapter_reviews SET data=? WHERE id=?',(dumps(case.data),case.review))
        row=dict(chapter=0,review=case.review)
        plan=resolution_graph.catalog(case.store,row,case.snap,case.data,pipeline.flow.items(case.data['entity_graph']))
        self.assertIn('entities:0',plan['blocked'])
        self.assertNotIn('entities:1',plan['blocked'])
        self.assertTrue(claim_guard.held_decision(case.store,case.bid,dict(origin=['graph',case.review,'entities',0]),{}))
        self.assertFalse(claim_guard.held_decision(case.store,case.bid,dict(origin=['graph',case.review,'entities',1]),{}))

    def test_real_queue_checked_name_still_pending(self):
        with patch.object(pipeline,'source',return_value=pipeline.source(['「ソラさん、鍵を持っている？」',*pipeline.LINES[1:]])):
            pipeline.Delivery.setUp(self)
        self.reject=False
        with patch.object(pipeline,'DRAFTS',['「ソラさん，你有帶鑰匙嗎？」',*pipeline.DRAFTS[1:]]):
            result=self.execute()
        self.assertFalse(result.get('error'),result.get('error'))
        for stage in ('understand','audit','recheck'):
            self.assertIn('name_policy.v2',dumps(self.sent[stage]))
        row=self.store.db.execute('select result from pipeline_chapters where run=?',(result['id'],)).fetchone()
        data=json.loads(row[0])
        self.assertIn(self.keys[0],data['pending_units'])
        self.assertNotIn(self.keys[0],data['products']['text']['ready_units'])
        self.assertTrue(data['unit_outcomes'][self.keys[0]]['name_pending'])
        current,=[i for i in review_state.projection(self.store,self.bid)['issues'] if i['unit_id']==self.keys[0]]
        self.assertEqual(current['title'],'譯文完整性待核對')
        self.assertIn('暫留稱呼待確認',current['reason'])
        self.assertIn('ソラさん（原文第 2 字）',current['reason'])
        self.assertEqual(current['reason'].count('未定稱呼或正文仍有日文'),1)

    def test_provisional_chinese_needs_name_confirmation_not_omission(self):
        source='「ソラさん、鍵を持っている？」'
        with patch.object(pipeline,'source',return_value=pipeline.source([source,*pipeline.LINES[1:]])):
            pipeline.Delivery.setUp(self)
        self.reject=False
        spelling=next(name_policy.rules(source,'u',[],[],[]))['provisional']
        with patch.object(pipeline,'DRAFTS',[f'「{spelling}，你有帶鑰匙嗎？」',*pipeline.DRAFTS[1:]]):
            result=self.execute()
        self.assertFalse(result.get('error'),result.get('error'))
        current,=[i for i in review_state.projection(self.store,self.bid)['issues'] if i['unit_id']==self.keys[0]]
        self.assertEqual(current['title'],'暫留稱呼待確認')
        self.assertIn('ソラさん（原文第 2 字）',current['reason'])
