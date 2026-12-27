"""K07/K08. Explicit series decisions on synthetic books, no model calls."""
from unittest.mock import patch
import json
import unittest

import test_parallel_memory
from test_parallel_memory import Cases, item, pin
from test_inline_groups import config, request
from review_context import digest
from store import Conflict
import dispatch_state
import context_preview
import finalization
import knowledge_store
import name_policy
import name_rules
import native_usage
import paragraph_drafts
import person_context
import person_search
import reference_delivery as gate
import reference_examples as examples
import review_state
import sakura_wire
import series_memory
import understanding


class SeriesNames(Cases):
    insert = test_parallel_memory.FirstUse.insert

    def setUp(self):
        super().setUp()
        zh = self.make('第一卷 序章\n小空先生來了。\n空野來了。\n')
        ja = self.make('第一巻 序章\nソラさんが来た。\nソラノが来た。\n','ja','original')
        self.pairing = self.save_groups(self.pair(zh,ja),[1,2])
        form = item('小空先生','小空先生來了。',original='ソラさん',original_quote='ソラさんが来た。',
                    kind='address',form='short')
        full = item('空野','空野來了。',original='ソラノ',original_quote='ソラノが来た。')
        self.form = self.extract(self.packet(self.pairing,0),[form])[0]
        self.full = self.extract(self.packet(self.pairing,1),[full])[0]
        self.work('第二巻 第一章\nソラさんは待った。\n第二巻 第二章\nソラさんは来た。\n'
                  'ソラさんは帰った。\n第二巻 第三章\nソラノが笑った。\n','ja')
        self.at,self.unit = self.chapters[1][1]
        self.book = self.unit['book']
        self.assertEqual(self.chapters[1][2][1]['id'],self.unit['id'])

    def snapshot(self,unit=None,mode='sakura'):
        u = self.unit if unit is None else unit
        snap = request(u,task='translate',terms=[])
        person_context.attach(self.s,self.book,snap,'translate')
        gate.attach(self.s,u,config(mode),[],snap)
        return snap

    def grant(self):
        claim = self.approve(self.form,confirmed=True,entity='new')
        self.bind(claim,target=self.at)
        return claim

    def decide_first(self):
        raw = understanding.plain(self.unit)
        choice = dict(unit_id=self.unit['id'],view_hash=digest(raw),start_cp=0,end_cp=4,
                      action='confirm',target='阿空',revision=0)
        with self.s.atomic_write(), patch.object(person_search,'entity_forms',return_value=({}, {'ソラさん':'阿空'})):
            person_search.decide(self.s,self.book,'synthetic','e',choice)

    def states(self,snap):
        return [r['state'] for r in name_policy.policy(snap)[self.unit['id']]['positions']]

    def test_approved_form_has_no_contradictory_provisional_or_early_identity(self):
        previous = self.chapters[0][1][1]
        later = self.chapters[2][1][1]
        self.assertFalse(self.snapshot()['terms'])
        approved = self.approve(self.form,confirmed=True,entity='new')
        self.assertFalse(self.snapshot()['terms'])
        self.bind(approved,target=self.at)
        self.assertFalse(self.snapshot(previous)['terms'])
        snap = self.snapshot()
        self.assertEqual([t['target'] for t in snap['terms']],['小空先生'])
        self.assertEqual(self.states(snap),['series','series'])
        self.assertEqual(knowledge_store.read_projection(self.s,self.book,snap['_person_manifest'],[snap]),
                         snap['person_context'])
        prompt = sakura_wire.prompt(snap,['ソラさんは来た。'])
        self.assertIn('ソラさん->小空先生',prompt)
        self.assertNotIn('未定称呼',prompt)
        self.assertNotIn('小空先生來了。',prompt)
        full = self.approve(self.full,entity=approved['entity'],confirmed=True)
        self.bind(full,target=self.chapters[2][0][0])
        self.assertEqual(self.snapshot(),snap)
        self.assertEqual([t['target'] for t in self.snapshot(later)['terms']],['空野'])
        gate.guard(self.s,self.book,snap,self.unit['id'])
        self.save('decide',dict(claim=pin(approved),decision='withdraw'))
        self.assertEqual(self.states(self.snapshot()),['pending','pending'])
        self.assertEqual([t['target'] for t in self.snapshot(later)['terms']],['空野'])

    def test_per_occurrence_only_overrides_that_hit_and_rechecks_late_reply(self):
        self.grant()
        self.decide_first()
        snap = self.snapshot()
        self.assertEqual(self.states(snap),['occurrence','series'])
        lines = ['ソラさんは来た。','ソラさんは帰った。']
        starts = [understanding.plain(self.unit).index(s) for s in lines]
        prompt = sakura_wire.prompt(snap,lines,starts)
        self.assertIn('第1行第1個「ソラさん」→「阿空」',prompt)
        self.assertIn('ソラさん->小空先生',prompt)
        self.assertNotIn('未定称呼',prompt)
        self.assertNotIn('ソラさん->',sakura_wire.prompt(snap,lines[:1],starts[:1]))
        self.assertIn('ソラさん->小空先生',sakura_wire.prompt(snap,lines[1:],starts[1:]))
        self.assertFalse(self.snapshot(mode='galtransl')['terms'])
        incomplete=dict(snap,person_context=dict(snap['person_context'],confirmed_occurrences=[]))
        self.assertRaises(Conflict,gate.guard,self.s,self.book,incomplete,self.unit['id'])
        receipt = self.insert(snap)
        self.assertTrue(dispatch_state.check(self.s,receipt,snap))
        self.restart()
        self.assertTrue(dispatch_state.check(self.s,receipt,snap))
        with self.s.atomic_write(), patch.object(person_search,'entity_forms',return_value=({}, {'ソラさん':'阿空'})):
            person_search.decide(self.s,self.book,'synthetic','e',
                dict(unit_id=self.unit['id'],view_hash=digest(understanding.plain(self.unit)),
                     start_cp=0,end_cp=4,action='clear',revision=1))
        self.assertRaises(Conflict,dispatch_state.check,self.s,receipt,snap)
        self.assertEqual(self.states(self.snapshot()),['series','series'])

    def test_sakura_preview_locates_the_remaining_hit_and_skips_longer_names(self):
        self.grant()
        self.decide_first()
        profile=dict(backend='chat',output_mode='sakura',base_url='http://127.0.0.1:8080/v1',local_only=True)
        view=context_preview.preview(self.s,self.book,dict(
            chapter=1,unit=self.unit['id'],stage='translate',profile=profile))
        chosen={r['target']:r['location'] for r in view['evidence']}
        self.assertIn('第 2 段',chosen['阿空'])
        self.assertEqual(chosen['小空先生'],'第 3 段')
        from types import SimpleNamespace
        word=dict(term=dict(kind='人名',source='ソラ'),pin={})
        block=SimpleNamespace(unit=self.unit['id'],text='ソラノの友人',source_offsets=tuple(range(7)))
        span=SimpleNamespace(block=block,text=block.text[:2],start=0)
        self.assertFalse(gate.span_hit(self.s,self.unit,word,span))

    def test_partially_overlapping_homonym_withholds_broad_term_and_quote(self):
        first = self.approve(self.form,confirmed=True,entity='new')
        self.bind(first,include_example=True)
        snap = self.snapshot()
        receipt = self.insert(snap)
        zh = self.make('第一卷 序章\n蒼先生來到港口。\n')
        ja = self.make('第一巻 序章\nソラさんは港へ来た。\n','ja','original')
        pair = self.save_groups(self.pair(zh,ja),[1])
        rival = item('蒼先生','蒼先生來到港口。',original='ソラさん',original_quote='ソラさんは港へ来た。')
        candidate = self.extract(self.packet(pair,0),[rival])[0]
        self.assertTrue(dispatch_state.check(self.s,receipt,snap))
        self.assertRaises(Conflict,self.save,'decide',dict(batch=[pin(candidate)]))
        other = self.approve(candidate,confirmed=True,entity='new')
        self.assertTrue(dispatch_state.check(self.s,receipt,snap))
        second = self.chapters[1][2][0]
        bound = self.bind(other,mode='window',target=second,until=self.chapters[2][0][0])
        self.assertFalse(self.snapshot()['terms'])
        self.assertFalse(examples.pool(self.s,self.book,[self.unit],'ja',False,'understand'))
        self.assertRaises(Conflict,dispatch_state.check,self.s,receipt,snap)
        self.assertEqual([t['target'] for t in self.snapshot(self.chapters[0][1][1])['terms']],['小空先生'])
        earlier = paragraph_drafts.snapshot(self.s,self.unit,[self.at['block']],config(),[])
        self.assertEqual([t['target'] for t in earlier['terms']],['小空先生'])
        self.assertFalse(paragraph_drafts.snapshot(self.s,self.unit,[second['block']],config(),[])['terms'])
        self.save('unbind',pin(bound))
        self.assertEqual([t['target'] for t in self.snapshot()['terms']],['小空先生'])

    def test_split_or_realign_only_retires_the_used_form(self):
        import parallel_text
        short=self.grant()
        long=self.approve(self.full,confirmed=True,entity=short['entity'])
        self.bind(long,target=self.chapters[2][0][0])
        later=self.chapters[2][1][1]
        short_request=self.snapshot()
        long_request=self.snapshot(later)
        self.assertEqual(long_request['_series_references'][0]['entity'],short['entity'])
        changed=self.save('decide',dict(claim=pin(short),decision='edit'))
        separate=self.approve(changed,entity='new',label='另一位旅人',confirmed=True)
        self.assertNotEqual(separate['entity'],long['entity'])
        self.assertFalse(self.snapshot()['terms'])
        self.bind(separate,target=self.at)
        self.assertEqual(self.snapshot()['_series_references'][0]['entity'],separate['entity'])
        self.assertRaises(Conflict,gate.guard,self.s,self.book,short_request,self.unit['id'])
        gate.guard(self.s,self.book,long_request,later['id'])
        revised=parallel_text.preview(self.s,self.sid,self.params)
        revised['groups'][1]['state']='pending'
        self.save_groups(revised)
        self.assertFalse(self.snapshot()['terms'])
        gate.guard(self.s,self.book,long_request,later['id'])
        self.assertEqual(self.snapshot(later),long_request)

    def test_withdrawal_does_not_reopen_a_human_finalization(self):
        approved = self.grant()
        snap = self.snapshot()
        receipt = self.insert(snap)
        key = self.unit['id']
        with self.s.atomic_write():
            candidate = self.s._revision(self.unit,self.unit['source_text'],'model',request=receipt)
        self.s.edit(key,self.unit['source_text'].replace('ソラさんは来た。','小空先生來了。')
                    .replace('ソラさんは帰った。','小空先生回去了。'),self.unit['version'])
        basis = review_state.projection(self.s,self.book)['_unit_basis'][key]
        review_state.verify_unit(self.s,key,dict(basis=basis))
        saved = self.s.unit(key)
        self.assertEqual(finalization.status(self.s,saved)['state'],'finalized')
        self.save('decide',dict(claim=pin(approved),decision='withdraw'))
        self.restart()
        self.assertRaises(Conflict,dispatch_state.check,self.s,receipt,snap)
        self.assertRaises(Conflict,self.s.select,key,candidate,saved['version'],False)
        self.assertEqual(self.s.unit(key),saved)
        self.assertEqual(finalization.status(self.s,saved)['state'],'finalized')
        self.assertFalse(self.s.terms(self.book))
        now=series_memory.inventory(self.s,self.sid,dict(state='withdrawn'))['items'][0]
        history=native_usage.history(self.s,self.sid,pin(now))
        self.assertEqual(history['total'],1)
        self.assertIn('人工定案',history['items'][0]['status'])


class BatchScope(Cases):
    def test_full_name_limited_to_a_speaker_is_not_a_clear_batch_item(self):
        scoped=item('小光','「小光，請過來。」千夏叫道。',speaker='千夏')
        row,=self.extract(self.packet(self.scope(self.make()),2),[scoped])
        self.assertFalse(row['issue'])
        self.assertRaises(Conflict,self.save,'decide',dict(batch=[pin(row)]))
        self.assertRaises(Conflict,self.approve,row)
        approved=self.approve(row,confirmed=True)
        self.work()
        self.assertRaises(Conflict,self.bind,approved)
        self.bind(approved,mode='window',until=self.chapters[1][0][0])


class LinkedRelationships(Cases):
    def setUp(self):
        super().setUp()
        sentence='千夏是月島光的姊姊。'
        premise=self.make()
        relation=item('姊姊',sentence,kind='relation',subject='千夏',predicate='姊姊',object='月島光')
        rows=self.extract(self.packet(self.scope(premise),3),
                          [item('千夏',sentence),item('月島光',sentence),relation])
        entries={r['item']['surface']:r for r in rows}
        self.subject=self.approve(entries['千夏'],entity='new')
        self.obj=self.approve(entries['月島光'],entity='new')
        self.relation=entries['姊姊']
        self.links=dict(subject_entity=self.subject['entity'],object_entity=self.obj['entity'])
        self.work()
        self.unit=self.chapters[1][1][1]
        self.book=self.unit['book']

    def hits(self):
        return examples.pool(self.s,self.book,[self.unit],'zh-Hans',False,'understand')

    def test_manual_choices_are_directional_verified_and_tied_to_the_opened_edition(self):
        def choices():
            return series_memory.detail(self.s,self.sid,pin(self.relation))['relation_choices']
        choices1=choices()
        selected={side:pin(r) for side,(r,) in choices1.items()}
        self.assertEqual(selected,dict(subject=pin(self.subject),object=pin(self.obj)))
        self.assertEqual(choices1['subject'][0]['label'],'千夏')
        self.assertRaises(Conflict,self.approve,self.relation,confirmed=True,
                          relation_links={'subject':selected['object'],'object':selected['subject']})
        self.assertRaises(ValueError,self.approve,self.relation,confirmed=True,
                          relation_links=selected,context=self.links)
        other=self.make('第三卷 序章\n千夏到了。\n')
        entry,=self.extract(self.packet(self.scope(other),1),[item('千夏','千夏到了。')])
        approved=self.approve(entry,entity=self.subject['entity'],confirmed=True)
        self.save('decide',dict(claim=pin(self.subject),decision='withdraw'))
        self.assertRaises(Conflict,self.approve,self.relation,confirmed=True,relation_links=selected)
        current=choices()
        selected['subject']=pin(current['subject'][0])
        self.assertEqual(selected['subject'],pin(approved))
        linked=self.approve(self.relation,confirmed=True,relation_links=selected)
        row=series_memory.get(self.s,self.sid,pin(linked))
        self.assertEqual(json.loads(row['context'])['_identity_pins'],selected)
        self.bind(linked,include_example=True)
        self.assertEqual(len(self.hits()),1)
        self.save('decide',dict(claim=pin(approved),decision='withdraw'))
        self.assertFalse(self.hits())

    def test_unlinked_relation_does_not_assign_entities_from_spelling(self):
        approved=self.approve(self.relation,confirmed=True,relation_links={})
        detail=series_memory.detail(self.s,self.sid,pin(approved))
        self.assertEqual(detail['context'],dict(status='reported'))
        self.assertFalse(detail['relation_choices'])

    def test_remote_permission_includes_both_identity_sources(self):
        # The relation's own sentence is shareable. Its two identity grants are local.
        sentence='千夏是月島光的姊姊。'
        public=self.make('第一卷 番外\n'+sentence+'\n',send=True)
        claim,=self.extract(self.packet(self.scope(public),1),[
            item('姊姊',sentence,kind='relation',subject='千夏',predicate='姊姊',object='月島光')])
        approved=self.approve(claim,confirmed=True,context=self.links)
        self.bind(approved,include_example=True)
        visible=series_memory.inventory(self.s,self.sid,dict(state='approved'))['items']
        rule=next(r for r in visible if r['id']==approved['id'])
        self.assertTrue(rule['citable'])
        self.assertFalse(rule['remote_allowed'])
        self.assertEqual(len(self.hits()),1)
        self.assertFalse(examples.pool(self.s,self.book,[self.unit],'zh-Hans',True,'understand'))

    def test_wrong_direction_or_edited_candidate_cannot_publish_identity(self):
        reverse=dict(subject_entity=self.obj['entity'],object_entity=self.subject['entity'])
        self.assertRaises(Conflict,self.approve,self.relation,confirmed=True,context=reverse)
        self.save('decide',dict(claim=pin(self.obj),decision='edit'))
        self.assertRaises(Conflict,self.approve,self.relation,confirmed=True,context=self.links)
        self.assertFalse(self.hits())

    def test_withdrawn_link_is_not_replaced_by_an_unrelated_alias_or_reapproval(self):
        approved=self.approve(self.relation,confirmed=True,context=self.links)
        self.bind(approved,include_example=True)
        self.bind(self.subject)
        hits=self.hits()
        self.assertEqual([h['example']['kind'] for h in hits],['relation'])
        snapshot={}
        examples._attach(snapshot,hits)
        alias_source=self.make('第一卷 序章\n有人叫他小光。\n')
        alias=self.extract(self.packet(self.scope(alias_source),1),
                           [item('小光','有人叫他小光。',kind='address',form='nickname')])[0]
        self.approve(alias,entity=self.obj['entity'],confirmed=True)
        examples.guard(self.s,self.book,snapshot)
        withdrawn=self.save('decide',dict(claim=pin(self.obj),decision='withdraw'))
        self.assertFalse(self.hits())
        self.assertRaises(Conflict,examples.guard,self.s,self.book,snapshot)
        edited=self.save('decide',dict(claim=pin(withdrawn),decision='edit'))
        self.approve(edited,confirmed=True,entity=self.obj['entity'])
        self.restart()
        self.assertFalse(self.hits())
        self.assertRaises(Conflict,examples.guard,self.s,self.book,snapshot)
        active=gate.rules(self.s,self.unit,'zh-Hans',False,[])
        self.assertEqual([m['term']['target'] for m in active],['千夏'])
        inventory=series_memory.inventory(self.s,self.sid,dict(state='approved'))
        stale=next(r for r in inventory['items'] if r['id']==approved['id'])
        self.assertFalse(stale['citable'])
        self.assertIn('重新核准',stale['restriction'])
        changed=self.save('decide',dict(claim=pin(approved),decision='edit'))
        renewed=self.approve(changed,confirmed=True,context=self.links)
        self.assertFalse(self.hits())
        self.bind(renewed,include_example=True)
        self.assertEqual(len(self.hits()),1)
        self.assertRaises(Conflict,examples.guard,self.s,self.book,snapshot)

    def test_legacy_relation_reuses_only_unique_contemporary_support(self):
        approved=self.approve(self.relation,confirmed=True,context=self.links)
        self.bind(approved,include_example=True)
        # Simulate an earlier schema whose human decision recorded identity IDs only.
        with self.s.atomic_write():
            self.s.db.execute('UPDATE series_claims SET context=? WHERE series=? AND id=? AND revision=?',
                (json.dumps(self.links),self.sid,approved['id'],approved['revision']))
        self.assertEqual(len(self.hits()),1)
        self.save('decide',dict(claim=pin(self.subject),decision='withdraw'))
        self.assertFalse(self.hits())

    def test_usage_follows_linked_revisions_without_exposing_quotes(self):
        approved=self.approve(self.relation,confirmed=True,context=self.links)
        self.bind(approved,include_example=True)
        snap=dict(_sources={self.unit['id']:dict(source_sha256=self.unit['source_sha256'])})
        examples._attach(snap,self.hits())
        request_id=test_parallel_memory.FirstUse.insert(self,snap)
        history=lambda record:native_usage.history(self.s,self.sid,pin(record))
        self.assertEqual(history(approved)['total'],1)
        indirect=history(self.obj)
        self.assertEqual(indirect['total'],1)
        self.assertIn('經關係引用',indirect['items'][0]['status'])
        self.assertNotIn('姊姊',str(indirect))
        withdrawn=self.save('decide',dict(claim=pin(self.obj),decision='withdraw'))
        self.assertEqual(history(withdrawn),indirect)
        self.assertRaises(Conflict,dispatch_state.check,self.s,request_id,snap)


class DisclosureOffsets(unittest.TestCase):
    def test_selected_paragraph_after_a_group_boundary_has_its_own_reveal_point(self):
        import test_name_rules
        case=test_name_rules.NameRuleTests()
        case.setUp()
        self.addCleanup(case.tearDown)
        u=case.units['u2']
        first='旅人は立ち止まった。'
        quote=u['source_text']
        last=quote+'涼は歩いた。'
        marker='[[12345678:0]]'
        u.update(parts=[dict(id='a',source_text=first,mapping={}),dict(id='b',source_text=last,mapping={})],
                 boundaries=[marker],mapping={marker:'<br/>'},source_text=first+'\n'+marker+'\n'+last)
        raw=understanding.plain(u)
        case.snapshot['_sources']['u2']['text']=raw
        evidence=next(i for i in case.result['fact_graph']['evidence'] if i['unit_id']=='u2')
        evidence.update(start_cp=raw.index(quote),end_cp=raw.index(quote)+len(quote))
        case.save('group',2)
        case.approve('group')
        selected=paragraph_drafts.project(u,['b'])
        rule,=name_rules.effective(case.store,'b',[selected])
        self.assertEqual(rule['eligible_mentions'],[dict(unit_id='u2',minimum_cp=len(quote))])
        view=person_context.project([],[selected],'audit',machine_rules=[rule])
        self.assertEqual([r['start_cp'] for r in view['mentions']],[len(quote)])
