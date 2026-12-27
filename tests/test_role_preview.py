"""Real local TWBook, visibility and receipts. No remote model or real library."""
import json
from test_parallel_memory import Cases, item, pin, JP, ZH
import context_preview
import native_knowledge
import native_lookup
import reference_delivery as gate
from store import Conflict, uid


class Projection(Cases):
    def japan(self):
        self.book = self.work("第二巻 序章\n月島ひかりは窓を開けた。\n第二巻 第一章\n月島ひかりは帰った。\n"
                              "第二巻 第二章\n月島ひかりは振り向いた。\n", "ja")['book']
        self.hits = [{k:v for k,v in hit.items() if k in ('chapter','unit','paragraph')}
                     for hit in native_lookup.handle(self.s, self.book, dict(query="月島ひかり"))['items']]
        self.assertEqual(len(self.hits), 3)
        self.unit = self.s.unit(self.hits[1]['unit'])

    def roles(self, stage, mode='structured', remote=False):
        profile = dict(backend='chat', base_url='http://127.0.0.1:8080/v1',
                       local_only=not remote, output_mode=mode, draft_policy='retranslate')
        return context_preview.preview(self.s, self.book, dict(chapter=1, unit=self.unit['id'],
                                                              stage=stage, profile=profile))

    def lookup(self, index=1, query=''):
        return native_lookup.handle(self.s, self.book, dict(action='reference_search',query=query,**self.hits[index]))

    def assign(self, option, **edits):
        return dict(dict(self.hits[1], action='assign_reference', spelling='月島ひかり', command_id=uid(),
                         version=self.unit['version'], confirmed=True, id=option['id'], revision=option['revision']), **edits)

    def test_source_only_sakura_and_staged_citations(self):
        zh, jp = self.make(), self.make(JP,'ja','original')
        pair = self.save_groups(self.pair(zh, jp), [1])
        claim, = self.extract(self.packet(pair, 0), [item('月島光', '月島光走到星砂塔前。',original='月島ひかり',
                                                       original_quote='月島ひかりは星砂の塔に着いた。')])
        approved = self.approve(claim, entity='new', confirmed=True)
        self.japan()
        self.bind(approved, include_example=True)
        with self.s.atomic_write():
            rev = self.s._revision(self.unit, '此句初稿不可進入原文預讀。', 'manual')
        self.s.select(self.unit['id'], rev, self.unit['version'], False)
        before = list(self.s.db.iterdump())
        for stage in ('preread', 'translate', 'understand', 'audit', 'repair', 'recheck'):
            data = self.roles(stage)
            role = data['projection']
            self.assertFalse(role['dispatched'])
            self.assertEqual(role['role'],stage)
            self.assertEqual(role['series_terms'], int(stage=='translate'))
            if stage == 'preread':
                self.assertEqual((role['drafts'],data['proposable'],data['evidence']), (0,[],[]))
                self.assertNotIn('此句初稿', json.dumps(data,ensure_ascii=False))
                self.assertNotIn('月島光', json.dumps(data,ensure_ascii=False))
            if stage not in ('translate','understand'):
                self.assertNotIn('星砂塔', json.dumps(data,ensure_ascii=False))
            else:
                self.assertEqual(role['examples'],1)
        result = self.roles('translate','sakura')
        self.assertEqual((result['projection']['series_terms'],result['references']['items']), (1, []))
        self.assertNotIn('星砂塔', json.dumps(result, ensure_ascii=False))
        self.assertNotIn('月島光', json.dumps(self.roles('translate',remote=True),ensure_ascii=False))
        self.assertEqual(before,list(self.s.db.iterdump()))

    def test_zh_only_lookup_never_pairs_or_releases_quotes(self):
        source=self.make(send=True)
        claim,=self.extract(self.packet(self.scope(source),1),[item('月島光','月島光走到星砂塔前。')])
        approved=self.approve(claim,entity='new')
        self.japan()
        limits = dict(mode='window', target=self.chapters[1][0][0], until=self.chapters[2][0][0])
        self.assertRaises(Conflict,self.bind,approved,**limits)
        self.assertRaises(Conflict,self.bind,approved,lookup_only=True,include_example=True,**limits)
        binding = self.bind(approved,lookup_only=True,**limits)
        self.assertFalse(self.lookup(0)['items'] or self.lookup(2)['items'])
        self.assertFalse(self.lookup(query='月島洸')['items'])
        result = self.lookup()
        choice,=result['items']
        self.assertFalse(result['choices'] or result['dispatched'])
        self.assertNotIn('星砂塔', json.dumps(result,ensure_ascii=False))
        self.assertFalse(gate.rules(self.s,self.unit,'ja',False,[]))
        self.assertRaises(Conflict,native_knowledge.execute,self.s,self.book,self.assign(choice,spelling='月島ヒカリ'))
        command = self.assign(choice)
        save=lambda data:native_knowledge.execute(self.s,self.book,data)
        saved=save(command)
        self.assertTrue(save(command)['replayed'])
        self.assertEqual(len(self.lookup()['choices']),1)
        shown = native_lookup.handle(self.s,self.book,dict(self.hits[1],action='preview'))
        self.assertTrue(shown['items'][0]['manual'])
        self.assertFalse(any('另行指定' in reason for reason in shown['exceptions']))
        config=dict(backend='chat',base_url='http://127.0.0.1:8080/v1',local_only=True,output_mode='sakura')
        snap=dict(task='translate',source_language='ja',terms=[])
        gate.attach(self.s,self.unit,config,[],snap)
        self.assertEqual([t['target'] for t in snap['terms']],['月島光'])
        self.assertNotIn('prior_examples',snap)
        gate.guard(self.s,self.book,snap,self.unit['id'])
        self.assertFalse(gate.rules(self.s,self.unit,'ja',True,[]))
        self.assertFalse(gate.rules(self.s,self.s.unit(self.hits[2]['unit']),'ja',False,[]))
        self.restart()
        self.assertEqual(self.roles('translate','sakura')['projection']['series_terms'],1)
        save(dict(self.hits[1], action='withdraw_reference', command_id=uid(), id=saved['result']['id'],
                  version=self.unit['version'],confirmed=True))
        self.assertFalse(self.lookup()['choices'])
        save(self.assign(choice))
        self.assertRaises(Conflict,gate.guard,self.s,self.book,snap,self.unit['id'])
        self.save('unbind',pin(binding))
        self.assertFalse(self.lookup()['items'])
        self.assertIsNone(self.lookup()['choices'][0]['word'])
        self.assertFalse(gate.rules(self.s,self.unit,'ja',False,[]))
        self.assertRaises(Conflict,save,self.assign(choice))
        self.assertEqual(self.unit['version'], self.s.unit(self.unit['id'])['version'])

    def test_single_paragraph_designation_never_widens_to_the_group(self):
        import paragraph_drafts
        source=self.make(send=True)
        claim,=self.extract(self.packet(self.scope(source),1),[item('月島光','月島光走到星砂塔前。')])
        approved=self.approve(claim,entity='new')
        self.book=self.work("第二巻 第一章\n海は静かだった。\n月島ひかりは手紙を開いた。\n夜が明けた。\n","ja")['book']
        hit,=native_lookup.handle(self.s,self.book,dict(query='月島ひかり'))['items']
        self.hits=[None,{k:hit[k] for k in ('chapter','unit','paragraph')}]
        self.unit=self.s.unit(hit['unit'])
        first,end=self.chapters[0][-2][0],self.chapters[0][-1][0]
        self.assertTrue(self.unit.get('parts'))
        self.bind(approved,lookup_only=True,mode='window',target=first,until=end)
        saved=native_knowledge.execute(self.s,self.book,self.assign(self.lookup()['items'][0]))
        report=native_lookup.handle(self.s,self.book,dict(self.hits[1],action='preview'))
        self.assertFalse(report['items'])
        self.assertEqual([x['term']['target'] for x in report['paragraph_items']],['月島光'])
        self.assertFalse(gate.rules(self.s,self.unit,'ja',False,[]))
        view=paragraph_drafts.project(self.unit,[first['block']])
        self.assertFalse(gate.rules(self.s,view,'ja',True,[]))
        cfg=dict(backend='chat',language='ja',base_url='http://127.0.0.1:8080/v1',local_only=True,output_mode='structured')
        snap=paragraph_drafts.snapshot(self.s,self.unit,[first['block']],cfg,[])
        self.assertEqual([x['target']for x in snap['terms']],['月島光'])
        gate.guard(self.s,self.book,snap,self.unit['id'])
        native_knowledge.execute(self.s,self.book,dict(self.hits[1],action='withdraw_reference',command_id=uid(),
                                 id=saved['result']['id'],version=self.unit['version'],confirmed=True))
        self.assertRaises(Conflict,gate.guard,self.s,self.book,snap,self.unit['id'])

    def test_local_choice_keeps_conflicting_bilingual_example_out_of_remote_preview(self):
        source=self.make(send=True)
        claim,=self.extract(self.packet(self.scope(source),1),[item('月島光','月島光走到星砂塔前。')])
        approved=self.approve(claim,entity='new')
        zh=self.make(ZH.replace('月島光','月島洸'),send=True)
        jp=self.make(JP,'ja','original',send=True)
        pair=self.save_groups(self.pair(zh,jp),[1])
        other,=self.extract(self.packet(pair,0),[item('月島洸','月島洸走到星砂塔前。',original='月島ひかり',
                                                    original_quote='月島ひかりは星砂の塔に着いた。')])
        self.japan()
        self.bind(approved,lookup_only=True)
        native_knowledge.execute(self.s,self.book,self.assign(self.lookup()['items'][0]))
        self.bind(self.approve(other,entity='new',confirmed=True),include_example=True)
        def external():
            return native_lookup.handle(self.s,self.book,dict(self.hits[1],action='preview',remote=True))
        self.assertFalse(external()['items'] or external()['examples'])
        saved=self.lookup()['choices'][0]
        native_knowledge.execute(self.s,self.book,dict(self.hits[1],action='withdraw_reference',command_id=uid(),
                                                      id=saved['id'],version=self.unit['version'],confirmed=True))
        available=external()
        self.assertEqual(available['items'][0]['term']['target'],'月島洸')
        self.assertEqual(len(available['examples']),1)

    def test_chapter_language_controls_conversion_even_in_japanese_book(self):
        import chapter_routes
        self.japan()
        with self.s.atomic_write():
            chapter_routes.record_choice(self.s,self.book,{'1':'zh-Hans'},{'1':'zh-Hans'})
        converted = self.roles('translate')
        self.assertEqual(converted['projection']['role'],'convert')
        self.assertEqual(converted['language'],'zh-Hans')
        self.assertFalse(converted['references']['items'] or converted['hierarchy']['prior_chapters'])
        self.assertRaises(Conflict,self.lookup)
