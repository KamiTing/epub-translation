"""Roles, grants, split ownership and withdrawal must agree for series spellings."""
import copy
import unittest
import analysis_planning
import analysis_windows
import reference_examples as refs
import review_transport
import test_reference_examples as examples
from store import Conflict,uid
from test_parallel_memory import pin


class AnalysisForms(examples.BilingualFixture):
    def setUp(self):
        super().setUp()
        self.cfg=dict(examples.local(),profile_role='understanding',task='review_chapters',input_presentation='markdown')
        with self.s.atomic_write():
            for row in self.s.rows('SELECT id FROM units WHERE book=?',(self.book,)):
                u=self.s.unit(row['id'])
                key=self.s._revision(u,u['source_text'].replace('月島ひかり','月島小光'),'test')
                self.s.db.execute('UPDATE units SET selected=?,version=1 WHERE id=?',(key,row['id']))

    def snap(self,*chapters):
        return analysis_planning.prepare(self.s,self.book,list(chapters or (0,)),self.cfg)

    def test_grants_are_separate_and_narrow_by_owned_unit(self):
        binding=self.bind(self.approved,include_example=True)
        self.assertNotIn('approved_series_forms',self.snap())
        self.save('unbind',pin(binding))
        self.bind(self.approved,include_analysis=True)
        snap=self.snap()
        self.assertNotIn('prior_examples',snap)
        form,=snap['approved_series_forms']['items']
        self.assertEqual((form['unit_id'],form['source'],form['target']),(self.unit['id'],'月島ひかり','月島光'))
        window=analysis_windows.scope(snap,[self.unit['id']])
        wire=str(review_transport.messages(review_transport.prepare(window,self.cfg),window['output_contract']))
        self.assertIn('approved_series_forms',wire)
        for private in ('_reference_pins',self.approved['id'],self.witness['quote'],self.witness['original_quote']):
            self.assertNotIn(private,wire)
        heading=analysis_windows.scope(snap,[self.chapters[0][0][1]['id']])
        self.assertNotIn('approved_series_forms',heading)
        self.assertNotIn('_reference_pins',heading)
        window['draft_chapters'][0]['units'][0]['source_text']='無關的半句'
        refs.project(window)
        self.assertNotIn('approved_series_forms',window)

    def test_optional_quote_shrinks_first_then_withdrawal_invalidates_receipt(self):
        binding=self.bind(self.approved,include_analysis=True,include_example=True)
        full=self.snap()
        self.assertEqual(len(full['_reference_pins']),2)
        first=analysis_planning.preview(full,self.cfg)['windows'][0]
        self.assertEqual((first['series_forms'],first['examples']),(1,1))
        snap=refs.shrink(full)
        self.assertNotIn('prior_examples',snap)
        self.assertEqual(len(snap['_reference_pins']),1)
        self.assertEqual(snap['approved_series_forms'],full['approved_series_forms'])
        rid=uid()
        with self.s.atomic_write():
            refs.record(self.s,rid,self.book,snap)
        refs.guard_receipt(self.s,rid,snap)
        bad=copy.deepcopy(snap)
        bad['approved_series_forms']['items'][0]['target']='不同的譯名'
        self.assertRaises(Conflict,refs.guard_receipt,self.s,rid,bad)
        self.save('unbind',pin(binding))
        self.assertRaises(Conflict,refs.guard_receipt,self.s,rid,snap)
        self.assertRaises(Conflict,refs.guard,self.s,self.book,full)
        self.assertNotIn('approved_series_forms',self.snap())

    def test_later_name_not_in_earlier_or_mixed_window_and_off_blocks_both(self):
        self.bind(self.approved,target=self.chapters[1][0][0],include_analysis=True,include_example=True)
        for snap in (self.snap(0),self.snap(0,1)):
            self.assertNotIn('approved_series_forms',snap)
            self.assertNotIn('prior_examples',snap)
        later=self.snap(1)
        self.assertIn('approved_series_forms',later)
        refs.set_mode(self.s,self.book,dict(revision=0,mode='terms'))
        terms=self.snap(1)
        self.assertIn('approved_series_forms',terms)
        self.assertNotIn('prior_examples',terms)
        self.assertRaises(Conflict,refs.guard,self.s,self.book,later)
        refs.set_mode(self.s,self.book,dict(revision=1,mode='off'))
        self.assertNotIn('approved_series_forms',self.snap(1))
        self.assertRaises(Conflict,refs.guard,self.s,self.book,terms)

    def test_after_last_paragraph_is_an_exclusive_boundary_never_a_lookup(self):
        import source_visibility as vis
        for chapter in [0,1]:
            at,_=self.chapters[chapter][-1]
            text=next(b.text for b in vis._work_blocks(self.s,self.sid,at)[2] if b.block==at['block'])
            end=dict(at,offset=len(text))
            self.assertRaises(ValueError,vis.point,self.s,self.sid,end)
            self.assertRaises(ValueError,vis.point,self.s,self.sid,dict(at,offset=len(text)+1),until=True)
            binding=self.bind(self.approved,target=self.chapters[chapter][0][0],mode='window',
                              until=end,include_analysis=True)
            rule=pin(binding['rule'])
            def allowed(pos):
                return vis.check(self.s,self.sid,dict(rule,at=pos))['eligible']
            self.assertTrue(allowed(dict(at,offset=len(text)-1)))
            self.assertFalse(allowed(end))
            self.assertFalse(allowed(self.chapters[1-chapter][0][0]))
            self.assertIn('approved_series_forms',self.snap(chapter))
            self.assertNotIn('approved_series_forms',self.snap(1-chapter))
            self.save('unbind',pin(binding))
            self.assertFalse(allowed(at))


class AddressGrant(examples.Cases):
    def test_explicit_stem_limits_its_authority_to_the_stem(self):
        import analysis_forms,name_policy
        from review_context import digest
        def grant(s,t):
            item=dict(kind='人名',source=s,target=t,unit_id='u')
            doc=dict(approved_series_forms=dict(items=[item]),_reference_pins=[dict(
                use=analysis_forms.KIND,unit='u',stage='understand',content=digest(item))])
            return analysis_forms.address_rules(doc)
        def form(series):
            return next(name_policy.rules('マキ駅長ですか。','u',[],[],[],series=series))
        self.assertEqual(form(grant('山田マキ','山田真紀'))['state'],'pending')
        row=form(grant('マキ','真紀'))
        self.assertEqual((row['state'],row['applies_to'],row['target']),('series','マキ','真紀'))
        self.assertNotIn('provisional',row)

    def test_suffix_inside_a_longer_name_cannot_grant_its_spelling(self):
        import term_forms
        self.assertEqual(term_forms.name_count('ミスズちゃん、スズちゃん、スズちゃん。','スズちゃん'),2)
        self.assertEqual(term_forms.name_count('星河スズカと星河スズ様','星河スズ'),1)
        self.assertEqual(term_forms.name_count('星河と星河。','星河'),2)

    def test_scoped_name_displaces_provisional_without_sharing_identity(self):
        import name_policy,chapter_routes,source_visibility as vis
        before=self.make('第一卷 序章\n「小鈴！」姊姊叫住星河鈴。\n',send=True)
        original=self.make('第一巻 序章\n「スズちゃん！」姉が星河スズを呼んだ。\n','ja','original',send=True)
        pair=self.save_groups(self.pair(before,original),[1])
        def witness(j,t,**more):
            return examples.item(t,'「小鈴！」姊姊叫住星河鈴。',original=j,
                    original_quote='「スズちゃん！」姉が星河スズを呼んだ。',**more)
        rows=self.extract(self.packet(pair,0),[witness('星河スズ','星河鈴'),
                        witness('スズちゃん','小鈴',kind='address',form='nickname')])
        full=self.approve(next(r for r in rows if r['item']['form']=='full'),entity='new',confirmed=True)
        nick=self.approve(next(r for r in rows if r['item']['form']=='nickname'),entity=full['entity'],confirmed=True)
        self.work('第二巻 第一章\n星河スズは手紙を読んだ。\n「スズちゃん！」「スズ坊！」\n','ja')
        at,u=self.chapters[0][-1]
        book=u['book']
        with self.s.atomic_write():
            chapter_routes.record_choice(self.s,book,{'0':'ja'},{'0':'ja'})
            for v in self.s.rows('SELECT id FROM units WHERE book=?',(book,)):
                u=self.s.unit(v['id'])
                r=self.s._revision(u,u['source_text'].replace('星河スズ','星河鈴'),'test')
                self.s.db.execute('UPDATE units SET selected=?,version=1 WHERE id=?',(r,v['id']))
        cfg=dict(examples.local(),profile_role='understanding',task='review_chapters')
        def read():
            doc=analysis_planning.prepare(self.s,book,[0],cfg)
            packets=analysis_windows.plan(doc,cfg)
            self.assertEqual(len(packets),1)
            def states(snap):
                return {r['source']:r for p in name_policy.policy(snap).values() for r in p['positions']}
            self.assertEqual(states(doc),states(packets[0]))
            return doc,states(doc),analysis_planning.preview(doc,cfg)['windows'][0]['unlinked_addresses']
        self.bind(full,include_analysis=True)
        doc,old,info=read()
        self.assertIn('provisional',old['スズちゃん'])
        self.assertEqual(info['count'],2)
        end=next(b.text for b in vis._work_blocks(self.s,self.sid,at)[2] if b.block==at['block'])
        b=self.bind(nick,mode='window',until=dict(at,offset=len(end)),include_analysis=True)
        doc,now,info=read()
        self.assertEqual(info['forms'],['スズ坊'])
        self.assertEqual(now['スズちゃん']['state'],'series')
        self.assertEqual(now['スズちゃん']['target'],'小鈴')
        self.assertNotIn('provisional',now['スズちゃん'])
        self.assertEqual(now['スズ坊']['state'],'pending')
        self.assertEqual(len(name_policy.pending_forms(doc)),2)
        ev=dict(unit_id=now['スズちゃん']['unit_id'],start_cp=0,end_cp=1000)
        self.assertNotIn('小鈴',str(name_policy.synthesis(doc,[{'evidence':[ev]}])))
        self.save('unbind',pin(b))
        self.assertIn('provisional',read()[1]['スズちゃん'])


if __name__=='__main__':
    unittest.main()
