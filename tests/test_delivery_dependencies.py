"""Producer receipts and visible character bindings. All books and replies are synthetic."""
import json
import unittest
from unittest.mock import patch
import test_work_obligations as suite
import chapter_review
import finalization
import receipt_scope
import review_provider
import server
import work_obligations
from store import dumps
from test_model_roles import JA, sample


class Dependencies(unittest.TestCase):
    def setUp(self):
        c = self.c = suite.Obligations()
        c.setUp()
        self.addCleanup(c.doCleanups)
        self.addCleanup(c.tearDown)

    def windows(self, leads, expected, budget=30000, edit=None):
        c = self.c
        rows = [('翌朝、' if n else '')+'光は港に立った。'+str(n+1)+'番の舟だった。'+'光は空を見上げた。'*34
                for n in range(6)]
        s = c.store
        c.bid = s.import_book(sample('</p><p>'.join(rows),JA),'ja','source')
        ids = [u['id'] for u in s.units(c.bid,0)['items']]
        for i,k in enumerate(ids):
            s.edit(k,'光站在港邊。這是第'+str(i+1)+'艘船。'+'光抬頭望著天空。'*34,0)
        cfg = c.profiles['understanding']
        cfg.update(context_window_tokens=80000,output_reserve_tokens=4096,input_budget_tokens=budget)
        c.profiles['audit'] = dict(cfg,model='test-audit')
        c.reviewMock.stop()
        sent = []

        def api(base,route,payload,*args,**kw):
            packet=json.loads(payload['messages'][-1]['content'].rsplit('\n',1)[-1])
            stage=packet.get('check_stage','synthesis' if packet.get('analysis_reports') else 'understand')
            units=[ids.index(k)+1 for k in chapter_review.units(packet)]
            sent.append((stage,units))
            self.assertNotIn('_lead_receipt',packet)
            if stage in ['audit','recheck']:
                return c.answer(base,route,payload,*args,**kw)
            clue = ['誰在尋找光？'] if stage=='understand' and units[0] in leads else []
            content=dict(contract_version='entity-relations-v3',outline='',chapters=[dict(chapter=0,summary='')],
                         entities=[],aliases=[],relations=[],patches=[],uncertainties=clue,
                         evidence=[],claims=[],summary_sentences=[])
            if stage=='synthesis':
                content['analysis_coverage']=[]
            return dict(choices=[dict(message=dict(content=dumps(content)))])

        with patch.object(review_provider,'api_call',side_effect=api):
            x=c.execute()
            self.assertEqual(x['state'],'completed',x['error'])
            self.assertEqual([u for stage,u in sent if stage=='understand'],
                             [[1,2],[3,4],[5,6]] if budget==30000 else [[1,2,3],[4,5,6]])
            self.assertFalse(c.plan()['targets'])
            if edit:
                key=ids[0]
                orig=s.unit(key)
                text=s.db.execute('SELECT text FROM revisions WHERE id=?',(orig['selected'],)).fetchone()[0]
                s.edit(key,text if edit=='same' else '光已離開港口。',orig['version'])
                if edit=='same':
                    self.assertEqual(c.plan()['targets'],[])
                    return
                selected=s.unit(key)['selected']
                if edit=='final':
                    c.verify(key)
                s.db.close()
                c.store=server.store=s=suite.Store(c.tmp.name)
                suite.flow.recover(s)
                plan=c.plan()
                self.assertCountEqual(plan['targets'],ids[int(edit=='final'):expected])
                self.assertEqual(c.preview()['counts']['processing'],len(plan['targets']))
                sent.clear()
                report=c.execute()
                self.assertEqual(report['state'],'completed',report['error'])
                for stage in ('understand','audit','recheck'):
                    self.assertCountEqual([n for kind,us in sent if kind==stage for n in us],
                                          range(1+int(edit=='final'),expected+1))
                self.assertEqual(s.unit(key)['selected'],selected)
                self.assertFalse(c.plan()['targets'])
                return
            with s.db:
                s.db.execute("UPDATE units SET data=json_set(data,'$.source_sha256',?) WHERE id=?",('2'*64,ids[0]))
            self.assertCountEqual(c.plan()['targets'],ids[:expected])
            self.assertCountEqual(c.plan()['reused'],ids[expected:])
            sent.clear()
            x=c.execute()
            self.assertEqual(x['state'],'completed',x['error'])
            self.assertNotIn('translate',[k for k,v in c.calls])
            for stage in ('understand','audit','recheck'):
                self.assertCountEqual([n for kind,units in sent if kind==stage for n in units],range(1,expected+1))
            self.assertCountEqual(x['chapters'][0]['result']['reused_units'],ids[expected:])
            self.assertFalse(c.plan()['targets'])

    def test_edit_invalidates_delivered_lead_not_independent_window(self):
        self.windows({1},4,edit='edit')

    def test_confirmed_edit_does_not_confirm_downstream(self):
        self.windows({1},6,33000,edit='final')

    def test_reconfirmed_edit_keeps_independent_third_window(self):
        self.windows({1},4,edit='final')

    def test_same_draft_saved_again_stays_current(self):
        self.windows({1,3},0,edit='same')

    def test_two_windows(self):
        self.windows({1},6,33000)

    def test_transitive_chain(self):
        self.windows({1,3},6)

    def test_unused_third_window(self):
        self.windows({1},4)

    def test_independent_windows(self):
        self.windows(set(),2)

    def test_old_receipts_conservative_and_unordered(self):
        snap = dict(draft_chapters=[dict(units=[dict(unit_id=i) for i in 'abcdef'])])
        groups=[dict(stage='understand',reads=list(a),targets=list(b)) for a,b in
                [('def','ef'),('bcd','cd'),('ab','ab')]]
        r=dict(version=receipt_scope.LEGACY,groups=groups)
        self.assertEqual(receipt_scope.affected(snap,r,{'a'}),set('abcdef'))
        r['version']=receipt_scope.VERSION
        self.assertEqual(receipt_scope.affected(snap,r,{'a'}),set('ab'))

    def chapters(self):
        c=self.c
        t='ルナは先に帰った。'
        c.bid=c.store.import_book(sample('ルナは夜明け前に戻った。</p><p>'+t,t),'ja','source')
        return [[u['id'] for u in c.store.units(c.bid,i)['items']] for i in range(2)]

    def test_cross_chapter_blocks_only_until_reconfirmation(self):
        c=self.c
        ids=self.chapters()
        key=ids[0][0]
        previous=c.stale(key,True)
        for i in range(2):
            cfg=dict(chapters=[i],profiles=c.profiles,language_overrides={str(i):'ja'})
            p=server.pipeline_preview(c.bid,cfg)
            self.assertEqual(p['counts']['processing'],0)
            self.assertEqual(p['counts']['waiting'],len(ids[i]))
            waiting,_=work_obligations.partition(c.store,c.bid,i,ids[i])
            self.assertEqual(waiting[ids[i][-1]]['depends_on'],[key])
        with patch('context_access.scope',return_value=dict(before=1,excluded=[0])):
            self.assertEqual(work_obligations.partition(c.store,c.bid,1,ids[1])[0],{})
        self.assertEqual(c.store.unit(key)['selected'],previous)
        c.verify(key)
        self.assertEqual(work_obligations.partition(c.store,c.bid,1,ids[1])[0],{})

    def test_approved_spelling_alone_and_later_revelations_are_local(self):
        c=self.c
        ids=self.chapters()
        key=ids[0][0]
        c.store.save_term(c.bid,dict(source='ルナ',target='露娜',kind='人物'))
        c.store.edit(key,'露娜於破曉前回來了。',0)
        c.verify(key)
        c.store.save_term(c.bid,dict(c.store.terms(c.bid)[0],target='璐娜'))
        self.assertEqual(finalization.status(c.store,c.store.unit(key))['state'],'stale')
        self.assertEqual(set(work_obligations.partition(c.store,c.bid,0,ids[0])[0]),{key})
        self.assertEqual(work_obligations.partition(c.store,c.bid,1,ids[1])[0],{})

    def test_later_revelation_cannot_block_earlier_text(self):
        c=self.c
        ids=self.chapters()
        c.stale(ids[1][0],True)
        self.assertFalse(work_obligations.partition(c.store,c.bid,0,ids[0])[0])

    def test_explicit_occurrence_and_homonyms_do_not_inherit_another_binding(self):
        c=self.c
        ids=self.chapters()
        c.stale(ids[0][0],True)
        unit=c.store.unit(ids[1][0])
        self.assertEqual(work_obligations._uses(c.store,unit,{'ルナ':{'id1':'露娜','id2':'露那'}}),{})
        with patch('person_search.current_choices',return_value=[dict(start_cp=0,end_cp=2)]):
            self.assertEqual(work_obligations._uses(c.store,unit,{'ルナ':{'id1':'露娜'}}),{})
