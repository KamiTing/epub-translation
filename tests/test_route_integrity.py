"""Synthetic integration cases. Do not use real books or model services."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
import book_pipeline
import chapter_routes
import context_access
import language_signals
import project_state
import review_state
import server
from store import Conflict, Store, dumps
from test_model_roles import JA, TRAD, SIMPLE, profiles, sample


def mixed(start=4):
    parts=[JA]*21
    parts[start:start+3]=[TRAD]*3
    return '</p><p>'.join(parts)


class RouteIntegrity(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.s=s=Store(tmp.name)
        self.addCleanup(s.db.close)
        swap=patch.object(server,'store',s)
        swap.start()
        self.addCleanup(swap.stop)
        self.body=dict(scope='book',profiles=profiles(),language_overrides={})

    def settle(self,bid,chapter=0):
        s=self.s
        for item in s.units(bid,chapter)['items']:
            key=item['id']
            import segmentation
            u=s.unit(key)
            s.edit(key,segmentation.join_parts(u,['已確認的譯文。']*len(u['parts'])) if u.get('parts') else '已確認的譯文。',item['version'])
            review_state.verify_unit(s,key,dict(basis=review_state.projection(s,bid)['_unit_basis'][key]))

    def test_every_paragraph_in_both_modes_and_old_books(self):
        for mode in ('source','context'):
            for n in (0,4,18):
                with self.subTest(mode=mode,start=n):
                    bid=self.s.import_book(sample(mixed(n),JA),'ja',mode)
                    rows=server.chapter_languages(bid)
                    self.assertEqual(rows[0]['detected'],'mixed')
                    self.assertEqual(rows[0]['confidence'],'low')
                    self.assertIn(n+1,[e['paragraph'] for e in rows[0]['evidence'] if e['language']=='zh-Hant'])
                    self.assertEqual(rows[1]['confidence'],'high')
                    self.assertNotIn(TRAD, self.s.db.execute('SELECT chapters FROM books WHERE id=?',(bid,)).fetchone()[0])
                    with self.s.db:
                        self.s.db.execute("UPDATE books SET chapters=json_remove(chapters,'$[0].route_scan') WHERE id=?",(bid,))
                    self.assertEqual(rows,server.chapter_languages(bid))
                    with self.assertRaisesRegex(ValueError,'指定語言'):
                        server.pipeline_preview(bid,self.body)

    def test_long_paragraph_and_monolingual_controls(self):
        for text,label in [(JA,'ja'),(SIMPLE,'zh-Hans'),(TRAD,'zh-Hant')]:
            result=language_signals.scan([text]*10)
            self.assertEqual((result['detected'],result['confidence']),(label,'high'))
        for chinese in (SIMPLE,TRAD):
            text=JA*13+chinese+JA*66
            result=language_signals.scan([text])
            self.assertEqual(result['detected'],'mixed')
            self.assertTrue(any(chinese in r['text'] for r in language_signals.excerpts([text],result['hits'])))

    def test_no_unconfirmed_remote_job_or_frozen_resume(self):
        bid=self.s.import_book(sample(mixed(),JA),'ja')
        with patch.object(server,'worker') as worker,patch.object(book_pipeline,'loop') as loop:
            with self.assertRaisesRegex(ValueError,'指定語言'):
                server.pipeline_start(bid,self.body)
            with self.assertRaisesRegex(ValueError,'指定語言'):
                server.start_job(dict(book=bid,config=profiles()['translation'],scope='chapter'))
            with self.assertRaisesRegex(ValueError,'指定語言'):
                server.start_understanding_job(dict(book=bid,chapters=[0],
                    config=dict(profiles()['understanding'],task='understand_chapters')))
            old=profiles()
            old.pop('reference')
            old['chapter_languages']={'0':'ja'}
            rid=book_pipeline.create(self.s,bid,old,[0])
            with self.assertRaisesRegex(Conflict,'指定語言'):
                book_pipeline.launch(self.s,rid,old,server.pipeline_execute)
            self.assertEqual(self.s.db.execute('SELECT state FROM book_pipelines WHERE id=?',(rid,)).fetchone()[0],'paused')
            self.assertFalse(server.jobs())
            worker.assert_not_called()
            loop.assert_not_called()

    def test_confirmation_is_not_inferred_from_preview_or_saved_run(self):
        s=self.s
        bid=s.import_book(sample(mixed(),JA),'ja')
        body=dict(self.body,language_overrides={'0':'ja'})
        plan=server.pipeline_preview(bid,body)
        self.assertEqual(plan['chapter_languages'],{'0':'ja','1':'ja'})
        self.assertFalse(context_access.allowed(context_access.scope(s,bid,[1]),0))
        with patch.object(book_pipeline,'launch'):
            server.pipeline_start(bid,dict(body,preview_revision=plan['preview_revision']))
        chapter_routes.require_model(s,bid,[0])
        after=project_state.get(s,bid,'setup')
        after['data']['language_overrides']={}
        project_state.save(s,bid,'setup',after)
        with self.assertRaises(Conflict):
            chapter_routes.require_model(s,bid,[0])

    def test_earlier_uncertain_chapter_is_not_background_or_recoverable_input(self):
        s=self.s
        bid=s.import_book(sample(mixed(),JA),'ja')
        self.settle(bid)
        u=s.unit(s.units(bid,1)['items'][0]['id'])
        cfg=dict(profiles()['translation'],language='ja',
                 chapter_contexts={0:dict(chapter_summary='敏感摘要',scope_chapters=[0])})
        snap=server.assignment('test',0,u,cfg,[])
        for forbidden in (TRAD,'敏感摘要','已確認的譯文'):
            self.assertNotIn(forbidden,dumps(snap))
        chapter_routes.guard_packet(s,bid,snap,u['id'])
        with self.assertRaises(Conflict):
            chapter_routes.guard_packet(s,bid,dict(snap,previous_chapter_summary={'chapter':0}),u['id'])
        with self.assertRaises(Conflict):
            chapter_routes.guard_packet(s,bid,dict(snap,source_chapters=[{'chapter':0}]),u['id'])
        other=s.units(bid,0)['items'][0]['id']
        for fields in ({'source_hashes':{other:'hidden'}},{'_sources':{other:{}}},
                       {'analysis_window':{'recoverable_source_ids':[other]}}):
            with self.assertRaises(Conflict):
                chapter_routes.guard_packet(s,bid,dict(snap,**fields),u['id'])

    def test_remaining_preview_and_actual_scope_only_second(self):
        s=self.s
        bid=s.import_book(sample('花。',JA),'ja')
        self.settle(bid)
        body=dict(self.body,scope='remaining')
        orig=s.units(bid,0)['items'][0]
        self.assertEqual(server.pipeline_remaining(bid,body),dict(chapters=[1],excluded=[0]))
        plan=server.pipeline_preview(bid,body)
        self.assertEqual(plan['chapters'],[1])
        self.assertEqual(plan['chapter_languages'],{'1':'ja'})
        self.assertEqual(plan['draft_counts']['translate'],1)
        with patch.object(book_pipeline,'launch') as start:
            rid=server.pipeline_start(bid,dict(body,preview_revision=plan['preview_revision']))['id']
        start.assert_called_once()
        self.assertEqual([r[0] for r in s.db.execute('SELECT chapter FROM pipeline_chapters WHERE run=?',(rid,))],[1])
        self.assertEqual(orig,s.units(bid,0)['items'][0])

    def test_remaining_includes_only_missing_units_and_reopens_invalidated_work(self):
        bid=self.s.import_book(sample(JA+'</p><p>'+JA,JA),'ja','source')
        s=self.s
        item=s.units(bid,0)['items'][0]
        s.edit(item['id'],'定案。',item['version'])
        review_state.verify_unit(s,item['id'],dict(basis=review_state.projection(s,bid)['_unit_basis'][item['id']]))
        body=dict(self.body,scope='remaining')
        plan=server.pipeline_preview(bid,body)
        self.assertEqual(plan['chapters'],[0,1])
        self.assertEqual(plan['draft_counts']['protected'],1)
        self.assertEqual(plan['execution_plan'][0]['processing_units'],1)
        self.settle(bid,1)
        self.assertEqual(server.pipeline_remaining(bid,body)['chapters'],[0])
        key=s.units(bid,1)['items'][0]['id']
        s.edit(key,'已確認的譯文。',s.unit(key)['version'])
        self.assertEqual(server.pipeline_remaining(bid,body)['chapters'],[0])
        s.edit(key,'不同的譯文。',s.unit(key)['version'])
        self.assertEqual(server.pipeline_remaining(bid,body)['chapters'],[0,1])
        with self.assertRaises(Conflict):
            server.pipeline_start(bid,dict(body,preview_revision=plan['preview_revision']))


    def test_short_chinese_sentences_and_japanese_kanji_titles(self):
        for text in ['「你還好嗎？」','我說。她說了。你們呢？','打開這扇門。']:
            self.assertEqual(language_signals.scan([JA*12+text+JA*10])['detected'],'mixed')
        result=language_signals.scan([JA,'「王立魔法研究院、近衛騎士團」','無事帰還','誰一人動かなかった。','出没地点：世界中',JA])
        self.assertEqual(result['detected'],'ja')
        result=language_signals.scan([JA]+[TRAD]*3+[JA])
        self.assertEqual([n for n,_,label in result['hits'] if label=='zh-Hant'],[2,3,4])

    def test_old_paused_run_does_not_block_on_settled_ambiguous_chapter(self):
        bid=self.s.import_book(sample('花。',JA),'ja')
        old=profiles()
        old.pop('reference')
        old['chapter_languages']={'0':'ja'}
        rid=book_pipeline.create(self.s,bid,old,[0])
        self.settle(bid)
        with patch.object(server,'pipeline_execute') as execute:
            book_pipeline.launch(self.s,rid,old,execute)
            book_pipeline.RUNTIME[rid]['thread'].join(8)
            self.assertFalse(book_pipeline.RUNTIME[rid]['thread'].is_alive())
            execute.assert_not_called()
        self.assertEqual(book_pipeline.snapshot(self.s,bid)[0]['state'],'completed')

    def test_twbook_signals_are_per_block_and_visibility_changes_the_verdict(self):
        import json,manuscript
        from series_workshop import Workshop
        bid=self.s.import_book(sample(mixed(),JA),'ja','context')
        scan,settings,version=manuscript.current(self.s,bid)
        path=manuscript.original_path(self.s,bid,scan)
        with manuscript.open_book(path,scan) as db:
            rows=list(db.execute('''SELECT b.document,b.node,l.signals FROM blocks b
                         JOIN block_languages l ON b.id=l.block
                         WHERE b.section=? ORDER BY b.node''',(scan['chapters'][0]['id'],)))
        self.assertEqual(len(rows),21)
        for i,row in enumerate(rows):
            signal=json.loads(row[2])
            self.assertEqual(signal,language_signals.measure(TRAD if 4<=i<=6 else JA))
            self.assertNotIn(TRAD,row[2])
        self.assertEqual(server.chapter_languages(bid)[0]['detected'],'mixed')
        tool=Workshop(self.s)
        tool.publish_layout(bid,dict(version=version,hidden_paragraphs={rows[0][0]:[x[1] for x in rows[4:7]]}))
        self.assertEqual(server.chapter_languages(bid)[0]['detected'],'ja')
        tool.publish_layout(bid,dict(version=version+1,hidden_paragraphs={}))
        self.assertEqual(server.chapter_languages(bid)[0]['detected'],'mixed')
