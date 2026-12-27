"""C05. Grounded quotes are a separate grant from the compact terminology."""
from types import SimpleNamespace
from unittest.mock import patch
import copy
import json

import test_parallel_memory
from test_parallel_memory import Cases, pin, item, JP, ZH
from test_inline_groups import config, request
from test_draft_wire import chat, translated, data
from store import Conflict, dumps
from input_integrity import InputBlocked
import dispatch_state
import providers
import reference_examples as refs
import reference_delivery as gate
import inline_draft


def local():
    return dict(config('structured',11441),model='qwen4-mtp:128k',service_kind='basalt',
                protocol='basalt_chat',profile_role='translation',context_window_tokens=32768,
                output_reserve_tokens=2048)


class BilingualFixture(Cases):
    insert=test_parallel_memory.FirstUse.insert

    def setUp(self):
        super().setUp()
        self.zh=self.make(send=True)
        self.jp=self.make(JP,'ja','original',send=True)
        pair=self.save_groups(self.pair(self.zh,self.jp),[1])
        self.witness=item('月島光','月島光走到星砂塔前。',original='月島ひかり',
                          original_quote='月島ひかりは星砂の塔に着いた。')
        row=self.extract(self.packet(pair,0),[self.witness])[0]
        self.approved=self.approve(row,entity='new',confirmed=True)
        self.work('第二巻 序章\n月島ひかりは月を見上げた。\n第二巻 第一章\n月島ひかりの返事を待った。\n','ja')
        self.at,self.unit=self.chapters[0][1]
        self.book=self.unit['book']
        import chapter_routes
        with self.s.atomic_write():
            chapter_routes.record_choice(self.s,self.book,{'0':'ja','1':'ja'},{'0':'ja','1':'ja'})

    def assignment(self,cfg=None):
        snap=request(self.unit,task='translate',terms=[])
        gate.attach(self.s,self.unit,cfg or local(),[],snap)
        return snap

class Bilingual(BilingualFixture):
    def test_grants_and_modes_are_independent_and_versions_do_not_revive(self):
        binding=self.bind(self.approved)
        self.assertNotIn('prior_examples',self.assignment())
        self.save('unbind',pin(binding))
        self.bind(self.approved,include_example=True)
        old=self.assignment()
        quote=old['prior_examples']['items'][0]
        self.assertEqual((quote['direction'],quote['source_quote'],quote['target_quote']),
                         ('ja-zh',self.witness['original_quote'],self.witness['quote']))
        self.assertEqual([c['language'] for c in old['_reference_pins'][0]['citations']],['zh-Hant','ja'])
        self.assertNotIn(self.approved['id'],providers.prompt(old))
        self.assertNotIn('_reference_pins',providers.prompt(old))
        self.assertEqual(refs.set_mode(self.s,self.book,dict(revision=0,mode='terms'))['revision'],1)
        self.assertNotIn('prior_examples',self.assignment())
        self.assertTrue(self.assignment()['terms'])
        self.assertRaises(Conflict,refs.set_mode,self.s,self.book,dict(revision=0,mode='off'))
        refs.set_mode(self.s,self.book,dict(revision=1,mode='off'))
        self.assertFalse(self.assignment()['terms'])
        self.assertNotIn('prior_examples',self.assignment())
        refs.set_mode(self.s,self.book,dict(revision=2,mode='examples'))
        self.assertRaises(Conflict,refs.guard,self.s,self.book,old)
        refs.guard(self.s,self.book,self.assignment())

    def test_markdown_delivers_only_approved_citation_and_owned_scene(self):
        import analysis_planning,analysis_windows,review_transport,reference_examples
        from seed_scene_reference import seed
        seed(self)
        cfg=dict(local(),profile_role='understanding',task='review_chapters',input_presentation='markdown')
        snap=analysis_planning.prepare(self.s,self.book,[0],cfg)
        narrowed=analysis_windows.scope(snap,[self.unit['id']])
        wire=review_transport.messages(review_transport.prepare(narrowed,cfg),narrowed['output_contract'])
        text=str(wire)
        self.assertIn('scene_context',text)
        self.assertIn('月島ひかりは星砂の塔に着いた。',text)
        self.assertIn('月島光走到星砂塔前。',text)
        for key in ('_reference_pool','_reference_pins','_scene_index',self.approved['id']):
            self.assertNotIn(key,text)
        self.assertNotIn('prior_examples',analysis_windows.scope(snap,[self.chapters[0][0][1]['id']]))
        narrowed['_reference_pool']={**narrowed['_reference_pool'],'allowed':[]}
        self.assertRaises(Conflict,reference_examples.project,narrowed)

    def test_saved_partial_has_no_whole_summary_or_external_proofs_in_audit(self):
        from seed_scene_reference import seed,publish
        import review_state,review_reuse,book_pipeline,chapter_review,finalization
        first=seed(self)
        s=self.s
        locked=self.chapters[0][0][1]['id']
        untouched=s.unit(locked)['selected']
        self.assertIsNotNone(first['analysis'])
        initial=review_state.projection(s,self.book)
        self.assertTrue(initial['issues'])
        review_state.verify_unit(s,locked,{'basis':initial['_unit_basis'][locked]})
        old={locked:{'basis':review_reuse.basis(s,locked),'completion_basis':'human_verified'}}
        result=publish(self,dict(local(),profile_role='understanding',task='review_chapters'),old)
        self.assertEqual(result['data']['analysis_scope'],dict(local=True,windows=1,reused=1,processed=1))
        self.assertIsNone(result['analysis'])
        self.assertEqual(s.db.execute('SELECT id FROM understandings').fetchall()[0][0],first['analysis'])
        self.assertEqual(s.db.execute('SELECT COUNT(*) FROM understandings').fetchone()[0],1)
        self.assertEqual(result['data']['fact_graph']['summary_sentences'],[])
        self.assertNotIn('volume_signal',result['data']['fact_graph'])
        audit=book_pipeline.check_snapshot(s,result['id'],'audit',for_windows=True)
        self.assertEqual(audit['_scene_read'],[self.unit['id']])
        self.assertNotIn('prior_examples',audit)
        self.assertNotIn('_reference_pool',audit)
        self.assertRaises(ValueError,chapter_review.lookup,s,'audit',audit,locked)
        self.assertEqual(s.unit(locked)['selected'],untouched)
        self.assertEqual(finalization.status(s,s.unit(locked))['state'],'finalized')

    def test_similar_spellings_and_incompatible_dialogue_only_suppress_the_example(self):
        import reference_examples as refs
        form=dict(direction='ja-zh',kind='name',match='月島ひかり',source_quote='月島ひかりは走った。')
        self.assertTrue(refs._risk(form,'月島ひかりが月島ひかるを呼んだ。'))
        self.assertIsNone(refs._risk(form,'月島ひかりは本を読んでいた。'))
        name=dict(form,match='ひーちゃん',kind='address',source_quote='「ひーちゃん、おかえり」')
        self.assertTrue(refs._risk(name,'「ひーちゃん、まだ起きていらっしゃいますか」と千夏がたずねた。'))
        self.assertIsNone(refs._risk(name,'「ひーちゃん、おはよう」「今日は晴れですか」'))
        self.bind(self.approved,include_example=True)
        unit=dict(self.unit,source_text='月島ひかりと月島ひかるは別人だ。')
        omitted=[]
        self.assertEqual(refs.pool(self.s,self.book,[unit],'ja',False,'translate',omissions=omitted),[])
        self.assertTrue(omitted)

    def test_actual_wire_is_bounded_and_readonly(self):
        self.bind(self.approved,include_example=True)
        snap=self.assignment()
        self.assertNotIn('prior_examples',self.assignment(config('sakura')))
        self.assertNotIn('prior_examples',self.assignment(config('galtransl')))
        self.assertNotIn('prior_examples',self.assignment(config('plain')))
        bodies=[]
        def api(*args,**kw):
            body=args[2]
            bodies.append(body)
            return chat(translated(['月島光抬頭望月。']))
        with patch.object(providers,'api_call',api):
            cfg=inline_draft.bind(self.s,self.unit,local())
            providers.translate_api(cfg,snap)
        self.assertEqual(len(bodies),1)
        self.assertEqual(data(bodies[0])['prior_examples'],snap['prior_examples'])
        self.assertNotIn(self.approved['id'],dumps(bodies))
        self.assertNotIn('星砂塔',dumps(data(bodies[0])['targets']))
        self.assertRaises(InputBlocked,refs.reject_copy,snap,'月を見た。','月島光走到星砂塔前。')
        self.assertFalse(refs.preview(self.s,self.book,[self.unit],'ja',config('sakura'),'translate',
                                      self.unit['source_text'])['channel'])

    def test_both_sides_checked_on_mcp_lookup_dispatch_and_adoption(self):
        import server
        self.bind(self.approved,include_example=True)
        snap=self.assignment(dict(backend='codex'))
        request_id=self.insert(snap)
        scope=SimpleNamespace(state=SimpleNamespace(scope=dict(request=request_id)))
        def get():
            with patch.object(server,'store',self.s):
                return server._mcp_call(dict(name='epub_get_context',arguments=dict(request_id=request_id)),scope)
        self.assertEqual(get()['prior_examples'],snap['prior_examples'])
        self.assertNotIn(self.approved['id'],dumps(get()))
        with self.s.atomic_write():
            revision=self.s._revision(self.unit,self.unit['source_text'],'model',request=request_id)
        self.save('enabled',dict(source=self.jp['source'],revision=1,enabled=False))
        self.assertRaises(Conflict,get)
        self.assertRaises(Conflict,dispatch_state.check,self.s,request_id,snap)
        self.assertRaises(Conflict,self.s.select,self.unit['id'],revision,self.unit['version'],False)
        self.assertNotIn('prior_examples',self.assignment())
        self.assertFalse(refs.preview(self.s,self.book,[self.unit],'ja',local(),'translate',
                                      self.unit['source_text'])['items'])

    def test_window_permissions_wrong_direction_and_stale_evidence(self):
        end=self.chapters[1][0][0]
        self.bind(self.approved,include_example=True,mode='window',until=end)
        after=self.chapters[1][1][1]
        self.assertFalse(refs.pool(self.s,self.book,[after],'ja',False,'understand'))
        self.assertFalse(refs.pool(self.s,self.book,[self.unit],'zh-Hans',False,'translate'))
        self.assertFalse(refs.pool(self.s,self.book,[self.unit],'ja',False,'audit'))
        self.assertFalse(refs.pool(self.s,self.book,[self.unit],'ja',False,'recheck'))
        self.assertFalse(refs.preview(self.s,self.book,[self.unit,after],'ja',local(),'understand',
                                      self.unit['source_text'])['items'])
        def packet(units):
            snap=dict(draft_chapters=[dict(chapter=0,units=[dict(unit_id=u['id'],source_text=u['source_text'])
                                                           for u in units])],source_language='ja')
            refs.prepare_analysis(self.s,self.book,snap,local())
            return snap
        self.assertFalse(packet([self.unit,after]).get('prior_examples'))
        snap=packet([self.unit])
        self.assertTrue(snap.get('prior_examples'))
        tampered=copy.deepcopy(snap)
        tampered['prior_examples']['items'][0]['target_quote']='改過的句子'
        self.assertRaises(Conflict,refs.guard,self.s,self.book,tampered)
        self.save('decide',dict(claim=pin(self.approved),decision='withdraw'))
        self.assertRaises(Conflict,refs.guard,self.s,self.book,snap)
        self.assertNotIn('prior_examples',packet([self.unit]))

    def test_quote_receipt_required_even_without_rule(self):
        self.bind(self.approved,include_example=True)
        snap=self.assignment()
        snap.pop('_series_references')
        snap['terms']=[]
        req=self.insert(snap)
        refs.guard_receipt(self.s,req,snap)
        self.s.db.execute('DELETE FROM reference_uses WHERE request=?',(req,))
        self.assertRaises(Conflict,refs.guard_receipt,self.s,req,snap)


class ChineseStyle(Cases):
    def test_approved_usage_survives_restart_and_only_follows_the_right_occurrence(self):
        from series_memory import inventory, detail
        self.work('第二卷 序章\n她看向门口，说：“小光，请留步。”\n第二卷 第一章\n小光默默转身。\n')
        book=self.chapters[0][1][1]['book']
        origin=self.make()
        rows=self.extract(self.packet(self.scope(origin),1,2,3),[
            item('月島光','月島光走到星砂塔前。'),
            item('星砂塔','月島光走到星砂塔前。',kind='term'),
            item('小光','「小光，請過來。」千夏叫道。',2,kind='address',form='nickname'),
            item('小光','「小光，請過來。」千夏叫道。',2,kind='style',form='other',note='輕聲請求'),
            item('走到','月島光走到星砂塔前。',kind='style',form='other',note='簡明敘事'),
            item('姊姊','千夏是月島光的姊姊。',3,kind='relation',subject='千夏',predicate='姊姊',object='月島光')])
        self.assertEqual(len(rows),6)
        self.assertTrue(all(not r['issue'] and not r['item']['original'] for r in rows))
        styles={r['item']['surface']:r for r in rows if r['item']['kind']=='style'}
        self.assertRaises(ValueError,self.approve,styles['小光'],confirmed=True,context=dict(style_use='invented'))
        self.assertRaises(ValueError,self.approve,next(r for r in rows if r['item']['kind']=='term'),
                          confirmed=True,context=dict(style_use='dialogue'))
        reply=self.approve(styles['小光'],confirmed=True,context=dict(style_use='dialogue'))
        self.approve(styles['走到'],confirmed=True,context=dict(style_use='narration'))
        self.assertRaises(Conflict,self.bind,reply)
        self.bind(reply,include_example=True)
        self.restart()
        self.assertEqual(detail(self.s,self.sid,pin(reply))['context'],{'style_use':'dialogue'})
        for tag in ('對話語氣','敘述風格'):
            self.assertEqual(inventory(self.s,self.sid,dict(query=tag))['total'],1)
        dialogue,narration=(c[1][1] for c in self.chapters)
        def pool(unit,stage='translate',lang='zh-Hans',remote=False):
            return refs.pool(self.s,book,[unit],lang,remote,stage)
        for stage in ('translate','understand'):
            hit,=pool(dialogue,stage)
            self.assertEqual(hit['example']['style_use'],'dialogue')
            self.assertFalse(pool(narration,stage))
            self.assertFalse(pool(dialogue,stage,'ja'))
            self.assertFalse(pool(dialogue,stage,remote=True))
            self.assertFalse(refs.choose([hit],stage,{dialogue['id']},text='小光的行李。'))
        edited=self.save('decide',dict(claim=pin(reply),decision='edit'))
        self.assertEqual(detail(self.s,self.sid,pin(edited))['context'],{})
        self.assertFalse(pool(dialogue))

    def test_unbalanced_or_mixed_phrasing_does_not_receive_optional_style(self):
        example=dict(style_use='dialogue',match='留步')
        self.assertTrue(refs.style_fits(example,'千夏叫道：「請『留步』。」'))
        narrative=dict(example,style_use='narration')
        self.assertTrue(refs.style_fits(narrative,'「好。」他終於留步。'))
        for text in ('「留步！」他留步。','「請留步。','留步。」','「請留步。』','沒有用到。'):
            for e in (example,narrative):
                self.assertFalse(refs.style_fits(e,text),text)

    def test_unregistered_draft_and_uncitable_reference_are_never_shared(self):
        self.work()
        _,unit=self.chapters[0][1]
        self.s.edit(unit['id'],'人工稿不自動加入。'+unit['source_text'],unit['version'])
        self.assertRaises(ValueError,self.rows,self.scope(self.work_record))
        self.assertFalse(self.s.rows('SELECT * FROM series_claims'))
        record=self.make(cite=False)
        row,=self.extract(self.packet(self.scope(record),1),[item('月島光','月島光走到星砂塔前。')])
        claim=self.approve(row,confirmed=True,entity='new')
        self.assertRaises(Conflict,self.bind,claim,include_example=True)
        self.assertFalse(refs.pool(self.s,unit['book'],[unit],'zh-Hans',False,'understand'))


class ChineseAndScope(Cases):
    def setUp(self):
        super().setUp()
        self.work()
        self.at,self.unit=self.chapters[0][1]
        self.book=self.unit['book']

    def quote(self,source,name,number=1,**more):
        row=self.extract(self.packet(self.scope(source),number),[name])[0]
        claim=self.approve(row,entity='new',confirmed=True,**more)
        return self.bind(claim,include_example=True)

    def hits(self,stage='translate',language='zh-Hans',remote=False,unit=None):
        return refs.pool(self.s,self.book,[unit or self.unit],language,remote,stage)

    def test_private_namesake_blocks_match_then_withdrawal_keeps_independent_source(self):
        public=self.make(send=True)
        self.quote(public,item('月島光','月島光走到星砂塔前。'))
        second=self.make(ZH.replace('星砂塔前','水晶城前'))
        self.quote(second,item('月島光','月島光走到水晶城前。'),label='同名的旅人')
        self.assertFalse(self.hits())
        self.assertFalse(self.hits(remote=True))
        self.save('enabled',dict(source=second['source'],revision=1,enabled=False))
        self.assertEqual(len(self.hits(remote=True)),1)
        self.assertFalse(self.hits(language='ja'))
        self.assertNotIn('source_quote',self.hits()[0]['example'])
        self.assertEqual(self.hits()[0]['example']['direction'],'zh-only')
        self.assertFalse(self.hits(stage='recheck'))

    def test_no_japanese_from_style_and_no_relation_in_draft(self):
        source=self.make()
        self.quote(source,item('月島光','月島光走到星砂塔前。',kind='style',note='第三人稱敘事'))
        self.assertFalse(self.hits(remote=True))
        self.assertFalse(self.hits(language='ja'))
        self.assertEqual(self.hits()[0]['example']['usage'],'第三人稱敘事')
        self.assertFalse(gate.rules(self.s,self.unit,'zh-Hans',False,[]))
        self.quote(source,item('姊姊','千夏是月島光的姊姊。',kind='relation',
                               subject='千夏',predicate='姊姊',object='月島光'),3)
        unit=self.chapters[1][1][1]
        self.assertNotIn('relation',[r['example']['kind'] for r in self.hits(unit=unit)])
        rows=self.hits('understand',unit=unit)
        self.assertEqual([r['example']['relation'] for r in rows if r['example']['kind']=='relation'],
                         [['千夏','姊姊','月島光']])
        self.assertNotIn('relation',[r['example']['kind'] for r in self.hits('understand')])

    def test_full_spelling_wins_when_nickname_only_occurs_inside_it(self):
        self.quote(self.make(),item('月島光','月島光走到星砂塔前。'))
        self.quote(self.make(ZH.replace('月島光','月島')),item('月島','月島走到星砂塔前。'))
        self.assertEqual([x['example']['match'] for x in self.hits()],['月岛光'])
        self.assertEqual(gate._matches(dict(original='',surface='月島‧光'),'zh-Hans','月岛・光'),['月岛・光'])

    def test_caps_deduplication_and_complete_quote_only(self):
        rows=[dict(example=dict(direction='zh-only',target_quote='引句'+str(i),match='光'),
                   pin=dict(unit='u'+str(i))) for i in range(6)]
        rows.insert(0,dict(example=dict(rows[0]['example'],target_quote='文'*3000),pin=dict(unit='u1')))
        keys={r['pin']['unit'] for r in rows}
        self.assertEqual(len(refs.choose([*rows,*rows],'translate',keys)),2)
        self.assertEqual(len(refs.choose(rows,'understand',keys)),4)
        self.assertFalse(refs.choose(rows,'understand',keys,text='其他人物'))
        self.assertEqual(len(refs.choose(rows,'understand',{'u1'})),1)
