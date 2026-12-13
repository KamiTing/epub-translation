"""H01–H05. Synthetic TXT, EPUB and real dispatch/receipt orchestration, no network."""
from pathlib import Path
import json
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
import test_book_pipeline as pipeline
import test_series_sources as fixtures
import volume_plan
import hierarchy
import hierarchy_context
import source_catalog
import source_visibility
import context_access
import review_state
import book_pipeline as flow
import server
from store import Conflict, dumps, uid


def novel(i):
    return (f'第{i}卷 序章\n城门边的风铃响了。\n小雅在图书馆看书。\n旅人骑着马离开村庄。\n'
            f'第{i}卷 第一章\n他的帮手买了一件大衣。\n第{i}卷 第二章\n带着礼物回家。\n第{i}卷 第三章\n河流上方飞着一只鸟。\n')


def publish(c,i=1):
    body=c.scan(novel(i))
    for a in body['areas']:
        a.update(role='body',language='zh-Hans')
    rec=c.add(body)
    return c.save('publish',fixtures.ref(rec))['book']


def japanese(c):
    return c.body(fixtures.book('<h1>第一章</h1><p>朝日が昇った。</p><p>西へ向かう。</p><p>旅が始まった。</p>'
                            '<h1>第二章</h1><p>森の中へ歩いた。</p><h1>第三章</h1><p>港に着いた。</p>'))['book']


def pick(s,b,chapters=(),rows=()):
    tree=hierarchy.tree(s,b)
    ids={c['number']:c['id'] for v in tree['volumes'] for c in v['chapters']}
    parts={}
    for n,i in rows:
        paragraph=hierarchy.paragraphs(s,b,n)['items'][i]['id']
        parts.setdefault(ids[n],[]).append(paragraph)
    return dict(revision=tree['works'][0]['revision'],chapters=[ids[n] for n in chapters],paragraphs=parts)


def apply_volumes(store,book,**options):
    current=volume_plan.view(store,book)
    body=dict(revision=current['revision'],**options)
    impact=volume_plan.change(store,book,body)
    updated=volume_plan.save(store,book,dict(body,preview_revision=impact['preview_revision']))
    return impact,updated


def rows(plan):
    return [{k:v[k] for k in ('id','title','chapters')} for v in plan['volumes']]


class Hierarchy(fixtures.SourceFixture):
    def test_stable_work_origin_reopen_and_real_alignment(self):
        for bid in (publish(self),japanese(self)):
            before=hierarchy.paragraphs(self.s,bid,0)
            items=before['items']
            self.assertEqual(len(items),4)
            self.assertEqual(len({p['unit'] for p in items}),2)
            self.assertEqual(len({p['id'] for p in items}),4)
            self.assertTrue(items[-1]['location']['evidence_eligible'])
            unit=items[0]['unit']
            self.s.edit(unit,'章名',0)
            basis=review_state.projection(self.s,bid)['_unit_basis'][unit]
            review_state.verify_unit(self.s,unit,{'basis':basis})
            revision=self.s.unit(unit)['selected']
            self.restart()
            after=hierarchy.paragraphs(self.s,bid,0,limit=2,anchor=items[3]['id'])
            self.assertEqual(after['offset'],2)
            self.assertEqual(after['items'][1]['location'],items[3]['location'])
            self.assertEqual(hierarchy.paragraphs(self.s,bid,0)['items'][0]['protection'],'finalized')
            self.assertEqual(self.s.unit(unit)['selected'],revision)
            self.assertEqual(hierarchy.tree(self.s,bid)['progress']['human_verified'],1)
        self.assertIn('working',after['items'][1]['location'])

    def test_multi_work_tree_union_is_exact_and_scoped(self):
        a,b=publish(self),publish(self,2)
        tree=hierarchy.tree(self.s,a,series=True)
        self.assertEqual((tree['progress']['paragraphs'],tree['progress']['units']),(20,16))
        first=tree['volumes'][0]
        child=first['chapters'][0]['id']
        page=hierarchy.paragraphs(self.s,a,0)
        self.assertIn('bytes',page['items'][1]['location'])
        self.assertEqual(page['series'],self.sid)
        body=dict(revision=tree['revision'],all=True,volumes=[first['id'],first['id']],
                  chapters=[child,child],paragraphs={child:[page['items'][1]['id']]*2})
        plan=hierarchy.selection_preview(self.s,a,body)
        self.assertEqual([w['book'] for w in plan['works']],[a,b])
        self.assertEqual(plan['totals']['units'],16)
        self.assertEqual(plan['totals']['paragraphs'],20)
        self.assertEqual(plan['works'][0]['selection']['paragraphs'],{})
        with self.assertRaises(Conflict):hierarchy.for_book(self.s,a,plan['works'][1]['selection'])
        with self.assertRaises(Conflict):hierarchy.selection_preview(self.s,a,dict(body,paragraphs={child:['foreign']}))
        with self.assertRaises(Conflict):hierarchy.selection_preview(self.s,a,dict(body,revision='expired'))

    def test_legacy_book_and_web_order_survive_move(self):
        # Seed the original pre-TWBook schema. Store.import_book now always
        # creates a TWBook, so calling it here would not test compatibility.
        bid=uid()
        data=fixtures.epub.parse(pipeline.fixture())
        with self.s.db:
            self.s.db.execute('INSERT INTO books VALUES(?,?,?,?,?,1)',(bid,data['title'],'ja',data['opf'],dumps(data['chapters'])))
            self.s.db.execute("INSERT INTO book_segmentation VALUES(?,'source',1)",(bid,))
            self.s.db.executemany('INSERT INTO units(id,book,chapter,ordinal,data) VALUES(?,?,?,?,?)',
                ((u['id'],bid,u['chapter'],u['ordinal'],dumps(u)) for u in data['units']))
        tree=hierarchy.tree(self.s,bid)
        self.assertTrue(tree['standalone'])
        n=next(c['number'] for c in tree['volumes'][0]['chapters'] if c['units'])
        page=hierarchy.paragraphs(self.s,bid,n)
        self.assertFalse(page['items'][0]['location']['evidence_eligible'])
        self.restart()
        self.assertEqual(hierarchy.paragraphs(self.s,bid,n),page)
        work=self.body(fixtures.book(''.join(f'<h1>第{i}章</h1><p>今日は旅の始まりだ。</p>' for i in range(1,22))))
        web=hierarchy.tree(self.s,work['book'])
        self.assertTrue(web['volumes'][0]['unassigned'])
        self.assertEqual(self.s.db.execute('SELECT count(*) FROM requests').fetchone()[0],0)

    def test_move_first_chapter_keeps_volume_identity_and_undo(self):
        b=publish(self)
        before=hierarchy.paragraphs(self.s,b,0)
        current=volume_plan.view(self.s,b)
        proposal=rows(current)
        proposal[0].update(title='舊都',chapters=[0,1])
        proposal.append(dict(title='王城',chapters=[2,3]))
        impact,plan=apply_volumes(self.s,b,volumes=proposal)
        self.assertEqual(len(impact['changes']),2)
        existing=rows(plan)
        moved=rows(plan)
        moved[0]['chapters']=[1]
        moved[1]['chapters']=[0,2,3]
        stale_choice=pick(self.s,b,[0])
        body=dict(revision=plan['revision'],volumes=moved)
        with self.assertRaises(Conflict):volume_plan.save(self.s,b,body)
        self.assertEqual(rows(volume_plan.view(self.s,b)),existing)
        with self.assertRaises(ValueError):volume_plan.change(self.s,b,dict(body,volumes=[*moved,moved[0]]))
        with self.assertRaises(ValueError):volume_plan.change(self.s,b,dict(body,volumes=moved[:1]))
        impact,plan2=apply_volumes(self.s,b,volumes=moved)
        self.assertEqual([c['chapter'] for c in impact['changes']],[0])
        self.assertEqual(rows(plan2),moved)
        self.assertEqual(hierarchy.paragraphs(self.s,b,0)['items'],before['items'])
        self.assertEqual(hierarchy.paragraphs(self.s,b,0)['volume'],existing[1]['id'])
        import chapter_routes
        # Override the local TXT language gate in this read-only preview so
        # the extra volume boundary is the only reason for exclusion.
        with chapter_routes.preview_scope(b,{'0':'ja'}):
            self.assertIn(0,context_access.scope(self.s,b,[1])['excluded'])
        with self.assertRaises(Conflict):hierarchy.for_book(self.s,b,stale_choice)
        self.restart()
        self.assertEqual(rows(apply_volumes(self.s,b,restore=True)[1]),existing)
        with chapter_routes.preview_scope(b,{'0':'ja'}):
            self.assertFalse(context_access.scope(self.s,b,[1])['excluded'])
        merged=[dict(existing[0],chapters=[0,1,2,3])]
        self.assertEqual(rows(apply_volumes(self.s,b,volumes=merged)[1]),merged)

    def test_rename_and_unrelated_move_preserve_grant(self):
        reference=self.reference(read=True,cite=True,trusted=True)
        w=self.body()
        b=w['book']
        proof=self.proof(reference)
        points=[self.point(w,i,0) for i in range(3)]
        def grant(i):
            return self.save('disclosure',dict(origin=proof,target=points[i],confirmed=True,mode='mapping'))
        def allowed(rule,at):
            return source_visibility.check(self.s,self.sid,dict(id=rule['id'],revision=rule['revision'],at=points[at]))['eligible']
        first,second=grant(0),grant(1)
        old=volume_plan.view(self.s,b)
        updated=rows(old)
        updated[0]['title']='最初の街'
        impact,plan=apply_volumes(self.s,b,volumes=updated)
        self.assertEqual((impact['changes'],impact['rules']),([],0))
        self.assertTrue(allowed(first,0))
        self.assertTrue(allowed(second,1))
        updated[0]['chapters']=[0,2]
        updated.append(dict(title='別冊',chapters=[1]))
        impact,_=apply_volumes(self.s,b,volumes=updated)
        self.assertTrue(allowed(first,0))
        self.assertTrue(allowed(first,2))
        self.assertFalse(allowed(first,1))
        self.assertFalse(allowed(second,1))
        rules={r['id']:r for r in self.index()['rules']}
        self.assertTrue(rules[first['id']]['valid'])
        self.assertEqual(len(rules[first['id']]['moved_sections']),1)
        self.assertFalse(rules[second['id']]['valid'])
        self.assertEqual(impact['rules'],2)
        self.assertEqual(source_catalog.work(self.s,self.sid,b)['version'],w['version'])
        apply_volumes(self.s,b,restore=True)
        self.assertFalse(allowed(second,1)) # Never silently renew a withdrawn boundary.
        self.assertTrue(allowed(grant(1),1))

    def test_volume_note_permissions_revision_and_move(self):
        b=publish(self)
        plan=volume_plan.view(self.s,b)
        vid=plan['volumes'][0]['id']
        body=dict(layout=plan['revision'],volume=vid,start=plan['anchors'][1],
                  text='宮廷語氣',revision=0,remote=False)
        hierarchy_context.save(self.s,b,body)
        local=dict(backend='chat',base_url='http://127.0.0.1:8080/v1',local_only=True)
        def attach(n,stage='translate',cfg=local):
            snap={}
            hierarchy_context.attach(self.s,b,snap,stage,cfg,[n])
            return snap
        self.assertNotIn('宮廷語氣',dumps(attach(0)))
        self.assertNotIn('宮廷語氣',dumps(attach(2,'audit',{'backend':'antigravity'})))
        for stage in hierarchy_context.STAGES:
            self.assertIn('宮廷語氣',dumps(attach(1,stage)))
        saved=attach(2)
        with self.assertRaises(Conflict):hierarchy_context.verify(self.s,saved,{'backend':'codex'})
        with self.assertRaises(Conflict):hierarchy_context.save(self.s,b,body)
        proposed=[dict(id=vid,title='甲',chapters=[0,1,3]),dict(title='乙',chapters=[2])]
        impact,_=apply_volumes(self.s,b,volumes=proposed)
        self.assertEqual(impact['notes'],1)
        self.assertIn('宮廷語氣',dumps(attach(1)))
        self.assertNotIn('宮廷語氣',dumps(attach(2)))
        with self.assertRaises(Conflict):hierarchy_context.verify(self.s,saved)
        apply_volumes(self.s,b,restore=True)
        self.assertNotIn('宮廷語氣',dumps(attach(2)))
        valid=attach(1)
        layout=volume_plan.view(self.s,b)['revision']
        hierarchy_context.save(self.s,b,dict(body,text='',revision=1,layout=layout))
        with self.assertRaises(Conflict):hierarchy_context.verify(self.s,valid)


class ScopedPipeline(fixtures.SourceFixture):
    def setUp(self):
        super().setUp()
        self.old=server.store
        server.store=self.s
        self.addCleanup(setattr,server,'store',self.old)
        self.profiles=dict(translation=dict(backend='chat',model='test'),
                           understanding=dict(backend='chat',model='test-long',max_source_chars=80000))
        self.fake=pipeline.PipelineTests()
        self.fake.calls=[]
        self.fake.reject_units=self.fake.uncertain_entities=self.fake.fail_once=False

    def request(self,b,chapters=(),rows=(),local=False,mode='reuse'):
        config=dict(self.profiles,translation=dict(self.profiles['translation'],draft_policy=mode))
        body=dict(scope='hierarchy',selection=pick(self.s,b,chapters,rows),profiles=config)
        if local:body['language_overrides']={str(n):'zh-Hans' for n in set(chapters)|{i for i,j in rows}}
        return body

    def wait(self,b,rid):
        thread=flow.RUNTIME[rid]['thread']
        thread.join(15)
        self.assertFalse(thread.is_alive())
        return flow.snapshot(self.s,b)[0]

    def execute(self,b,body):
        plan=server.pipeline_preview(b,body)
        args=dict(body,preview_revision=plan['preview_revision'],request_key=uid())
        rid=server.pipeline_start(b,args)['id']
        result=self.wait(b,rid)
        self.assertEqual(result['state'],'completed',str(result.get('error'))+' '+str(result['chapters'][0].get('error')))
        self.assertTrue(server.pipeline_start(b,args)['reused'])
        return result

    def test_one_original_paragraph_restart_fill_and_retranslate(self):
        b=publish(self)
        spec=self.request(b,rows=[(0,2)],local=True)
        view=server.pipeline_preview(b,spec)
        self.assertEqual(view['counts']['paragraphs'],1)
        self.assertEqual(view['execution_plan'][0]['draft_only_units'],1)
        self.execute(b,spec)
        body=hierarchy.paragraphs(self.s,b,0)['items']
        self.assertIsNone(body[1]['partial_text'])
        self.assertIn('圖書館',body[2]['partial_text'])
        self.assertIsNone(body[3]['partial_text'])
        self.assertIsNone(self.s.unit(body[2]['unit'])['selected'])
        self.assertFalse(review_state.overview(self.s,b)['chapters'][0]['workflow_complete'])
        self.restart()
        server.store=self.s
        counts=server.pipeline_preview(b,spec)['counts']
        self.assertEqual((counts['processing'],counts['reused'],counts['missing']),(0,1,0))
        tree=hierarchy.tree(self.s,b,series=True)
        for c in (tree['progress'],tree['volumes'][0]['progress'],tree['volumes'][0]['chapters'][0]):
            self.assertEqual((c['translated_paragraphs'],c['partial_saved']),(1,1))
        self.execute(b,spec)
        self.assertEqual(self.s.db.execute('SELECT count(*) FROM requests').fetchone()[0],1)
        self.execute(b,self.request(b,chapters=[0],local=True))
        units=self.s.units(b,0)['items']
        self.assertIn('圖書館',units[1]['translation'])
        self.assertIn('風鈴',units[1]['translation'])
        self.assertTrue(review_state.overview(self.s,b)['chapters'][0]['workflow_complete'])
        packets=[json.loads(r[0]) for r in self.s.db.execute('SELECT snapshot FROM requests ORDER BY rowid')]
        self.assertEqual(sum('图书馆' in p['source_text'] for p in packets),1)
        self.assertNotIn('城门',packets[0]['source_text'])
        self.assertNotIn('旅人',packets[0]['source_text'])
        before=units[1]['translation']
        self.execute(b,self.request(b,rows=[(0,2)],local=True,mode='retranslate'))
        self.assertEqual(self.s.units(b,0)['items'][1]['translation'],before)

    def test_independent_partial_results_and_manual_protection(self):
        b=publish(self)
        unit=hierarchy.paragraphs(self.s,b,0)['items'][0]['unit']
        self.s.edit(unit,'〈人工定名〉',0)
        review_state.verify_unit(self.s,unit,dict(basis=review_state.projection(self.s,b)['_unit_basis'][unit]))
        chosen=self.s.unit(unit)['selected']
        request=self.request(b,rows=[(0,0)],local=True,mode='retranslate')
        preview=server.pipeline_preview(b,request)
        self.assertEqual(preview['counts']['human_verified'],1)
        self.assertEqual(preview['counts']['processing'],0)
        self.execute(b,request)
        self.assertFalse(review_state.overview(self.s,b)['chapters'][0]['workflow_complete'])
        self.execute(b,self.request(b,rows=[(0,i) for i in (1,2,3)],local=True))
        self.assertEqual(self.s.unit(unit)['selected'],chosen)
        self.assertEqual(self.s.db.execute('SELECT COUNT(*) FROM requests WHERE unit=?',(unit,)).fetchone()[0],0)
        self.assertTrue(review_state.overview(self.s,b)['chapters'][0]['workflow_complete'])

    def test_single_unit_long_pipeline_pause_resume_reuse_and_no_outside_lookup(self):
        b=japanese(self)
        request=self.request(b,rows=[(0,0)])
        def initial(config,packet):
            flow.action(self.s,config['_pipeline_id'],'pause')
            return self.fake.initial(config,packet)
        with patch.object(server,'translate_api',side_effect=initial),patch.object(
                pipeline.review_provider,'api_call',side_effect=self.fake.model):
            plan=server.pipeline_preview(b,request)
            rid=server.pipeline_start(b,dict(request,preview_revision=plan['preview_revision']))['id']
            result=self.wait(b,rid)
            self.assertEqual(result['state'],'paused',result.get('error'))
            self.assertEqual(len(self.fake.calls),1)
            with self.assertRaises(Conflict):flow.launch(self.s,rid,dict(result['config'],unit_scope={}),server.pipeline_execute)
            flow.launch(self.s,rid,result['config'],server.pipeline_execute)
            result=self.wait(b,rid)
            self.assertEqual(result['state'],'completed',result.get('error') or result['chapters'][0]['error'])
            self.assertEqual([k for k,v in self.fake.calls],['translate','understand','audit','recheck'])
            self.assertFalse(review_state.overview(self.s,b)['chapters'][0]['workflow_complete'])
            packets=[json.loads(r[0]) for r in self.s.db.execute('SELECT snapshot FROM requests')]
            self.assertEqual(len(packets),4)
            for packet in packets:
                self.assertNotIn('旅が始まった',dumps(packet))
                if '_sources' in packet:self.assertEqual(len(packet['_sources']),1)
            self.execute(b,request)
            self.assertEqual(len(self.fake.calls),4)

    def test_whole_group_after_one_part_simulates_model_output(self):
        b=japanese(self)
        with patch.object(server,'translate_api',side_effect=self.fake.initial),patch.object(
                pipeline.review_provider,'api_call',side_effect=self.fake.model):
            self.execute(b,self.request(b,rows=[(0,2)]))
            self.assertEqual([k for k,_ in self.fake.calls],['translate'])
            self.assertIn('初稿：西へ',hierarchy.paragraphs(self.s,b,0)['items'][2]['partial_text'])
            self.execute(b,self.request(b,chapters=[0]))
            self.assertEqual([k for k,_ in self.fake.calls],['translate']*3+['understand','audit','recheck'])
            source=[json.loads(r[0])['source_text'] for r in self.s.db.execute(
                "SELECT snapshot FROM requests WHERE json_extract(snapshot,'$.task')='translate'")]
            self.assertEqual(sum('西へ' in s for s in source),1)

    def test_privileged_range_options_do_not_cross_manual_or_model_boundaries(self):
        b=publish(self)
        body=self.request(b,rows=[(0,0)],local=True)
        bad=dict(_blocks={'wrong':['foreign']},_pipeline_stage='translate',backend='chat')
        with self.assertRaises(ValueError):
            server.start_job(dict(book=b,config=bad))
        body['profiles']['translation'].update(bad)
        with self.assertRaises(ValueError):server.pipeline_preview(b,body)
        self.assertFalse(self.s.db.execute('SELECT 1 FROM requests').fetchone())

    def test_analysis_obeys_later_remote_audit_and_partial_scope(self):
        b=japanese(self)
        plan=volume_plan.view(self.s,b)
        vid=plan['volumes'][0]['id']
        hierarchy_context.save(self.s,b,dict(layout=plan['revision'],volume=vid,start=plan['anchors'][0],
                  text='不得外送的卷內指引',revision=0,remote=False))
        self.profiles['understanding'].update(local_only=True,base_url='http://127.0.0.1:8080/v1')
        self.profiles['audit']=dict(backend='chat',model='reviewer')
        request=self.request(b,rows=[(0,1),(0,2),(0,3)])
        with patch.object(server,'translate_api',side_effect=self.fake.initial),patch.object(
                pipeline.review_provider,'api_call',side_effect=self.fake.model):
            self.execute(b,request)
        packets=[json.loads(r[0]) for r in self.s.db.execute('SELECT snapshot FROM requests ORDER BY rowid')]
        self.assertEqual([k for k,v in self.fake.calls],['translate','understand','audit','recheck'])
        self.assertEqual(packets[0]['previous_source'],'')
        for p in packets[:3]:
            self.assertNotIn('不得外送的卷內指引',dumps(p))
        self.assertIn('不得外送的卷內指引',dumps(packets[-1]))
        self.assertTrue(all(len(p.get('_sources',{}))<=1 for p in packets))

    def test_revoke_volume_after_machine_completion_rechecks_only_unsettled_review(self):
        import machine_resolution,review_reuse
        b=japanese(self)
        layout=volume_plan.view(self.s,b)
        old=rows(layout)
        old[0]['chapters']=[0]
        old.append(dict(title='後卷',chapters=[1,2]))
        _,layout=apply_volumes(self.s,b,volumes=old)
        grant=dict(layout=layout['revision'],volume=old[0]['id'],start=layout['anchors'][0],
                   text='第一卷的特定稱呼',revision=0,remote=True)
        hierarchy_context.save(self.s,b,grant)
        body=dict(self.request(b,chapters=[0,1]),workflow=dict(review_mode='machine'),
                  language_overrides={'0':'ja','1':'ja'})
        with patch.object(server,'translate_api',side_effect=self.fake.initial),patch.object(
                pipeline.review_provider,'api_call',side_effect=self.fake.model):
            run=self.execute(b,body)
        k=hierarchy.paragraphs(self.s,b,0)['items'][0]['unit']
        profile=run['config']['workflow']
        proofs=machine_resolution.evidence(self.s,b,0,profile)
        self.assertIn(k,proofs)
        self.assertEqual(server.pipeline_preview(b,body)['counts']['processing'],0)
        review_reuse.verify(self.s,{'_reused_units':proofs})
        review_state.verify_unit(self.s,k,dict(basis=review_state.projection(self.s,b)['_unit_basis'][k]))
        old_text=self.s.unit(k)['selected']
        before=review_state.overview(self.s,b)
        self.assertTrue(before['chapters'][0]['workflow_complete'])
        hierarchy_context.save(self.s,b,dict(grant,text='',revision=1))
        with self.assertRaises(Conflict):
            review_reuse.verify(self.s,{'_reused_units':proofs})
        self.assertFalse(machine_resolution.evidence(self.s,b,0,profile))
        after=review_state.overview(self.s,b)
        self.assertFalse(after['chapters'][0]['workflow_complete'])
        self.assertTrue(after['chapters'][1]['workflow_complete'])
        plan=server.pipeline_preview(b,body)
        self.assertEqual(plan['draft_counts']['translate'],0)
        self.assertEqual(plan['counts']['human_verified'],1)
        self.assertEqual(plan['counts']['processing'],1)
        self.assertEqual([p['next_stage'] for p in plan['execution_plan']],['understand','done'])
        self.assertEqual(self.s.unit(k)['selected'],old_text)

    def test_stale_scope_rejects_start_after_layout_change(self):
        b=publish(self)
        body=self.request(b,rows=[(0,0)],local=True)
        plan=server.pipeline_preview(b,body)
        v=volume_plan.view(self.s,b)
        groups=rows(v)
        groups[0]['title']='新名'
        apply_volumes(self.s,b,volumes=groups)
        self.assertEqual(server.pipeline_preview(b,body)['preview_revision'],plan['preview_revision'])
        groups[0]['chapters']=[0,1,2]
        groups.append(dict(title='續篇',chapters=[3]))
        apply_volumes(self.s,b,volumes=groups)
        with self.assertRaises(Conflict):
            server.pipeline_start(b,dict(body,preview_revision=plan['preview_revision']))
        self.assertFalse(self.s.db.execute('SELECT 1 FROM requests').fetchone())
