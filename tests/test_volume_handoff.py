"""E02. Synthetic book and simulated providers, real worker and persisted receipts."""
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'core'))
import book_pipeline as flow
import dispatch_recovery
import dispatch_state
import hierarchy_context
import review_provider
import server
import understanding
import volume_plan
from store import Store, Conflict, dumps
import test_book_pipeline as suite
from understanding_fixture import fixture


def split(store,book,second,title='下卷'):
    p=volume_plan.view(store,book)
    return volume_plan.save(store,book,dict(revision=p['revision'],starts=[
        dict(at=p['anchors'][0],title='上卷'),dict(at=p['anchors'][second],title=title)]))


def guidance(store,book,allow):
    plan=hierarchy_context.listing(store,book)
    row=plan['items'][-1]
    hierarchy_context.save(store,book,dict(volume=row['volume'],layout=plan['revision'],
        revision=row['revision'],start=row['start'],text='卷內限定設定',remote=allow))


class Handoff(unittest.TestCase):
    wait=suite.PipelineTests.wait
    tearDown=suite.PipelineTests.tearDown
    initial=suite.PipelineTests.initial
    model=suite.PipelineTests.model

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.old=server.store
        self.store=server.store=Store(self.tmp.name)
        self.bid=self.store.import_book(fixture(False),'ja','source')
        self.chapters=[c['id'] for c in understanding.chapter_index(self.store,self.bid)
                       if c['title'] in ('出発','真相')]
        self.profiles={'translation':{'backend':'chat','model':'small'},
                       'understanding':{'backend':'chat','model':'long','max_source_chars':80000}}
        self.calls=[]
        self.fail_once=self.reject_units=self.uncertain_entities=False
        split(self.store,self.bid,self.chapters[1])

    def test_stop_reopen_and_recheck_authority_without_replaying_first_volume(self):
        a,b=self.chapters
        guidance(self.store,self.bid,True)
        sent=[]
        def first(cfg,snap):
            if not sent:
                server.pipeline_action(self.bid,cfg['_pipeline_id'],dict(action='pause_volume',before=b))
            sent.append(snap)
            return self.initial(cfg,snap)
        body=dict(profiles=self.profiles,chapters=self.chapters,scope='selected')
        preview=server.pipeline_preview(self.bid,body)
        self.assertEqual([v['chapters'] for v in preview['volume_visits']],[[a],[b]])
        with patch.object(server,'translate_api',side_effect=first),patch.object(review_provider,'api_call',side_effect=self.model):
            run=server.pipeline_start(self.bid,dict(body,preview_revision=preview['preview_revision']))['id']
            paused=self.wait(run)
            self.assertEqual((paused['state'],[c['stage'] for c in paused['chapters']]),
                             ('paused',['done','translate']),paused.get('error'))
            self.assertEqual(paused['chapters'][0]['state'],'completed',paused['chapters'][0])
            self.assertIsNone(paused['handoff']['visits'][1]['checks'])
            originals=[self.store.unit(s['unit_id']) for s in sent]
            self.assertTrue(originals and all(u['chapter']==a for u in originals))
            before=len(sent)
            self.store.db.close()
            self.store=server.store=Store(self.tmp.name)
            flow.recover(self.store)
            split(self.store,self.bid,b,'後篇')
            guidance(self.store,self.bid,False)
            server.pipeline_action(self.bid,run,dict(action='resume',profiles=paused['config']))
            done=self.wait(run)
        self.assertEqual(done['state'],'completed',done)
        self.assertEqual([self.store.unit(u['id']) for u in originals],originals)
        self.assertTrue(sent[before:] and all(self.store.unit(s['unit_id'])['chapter']==b for s in sent[before:]))
        self.assertNotIn('卷內限定設定',dumps(sent[before:]))
        visit=done['handoff']['visits'][1]
        self.assertEqual((visit['title'],visit['checks']['guidance']),('後篇',[]))
        self.assertEqual(visit['checks']['memory_chapters'],1)
        self.assertEqual([k for k,_ in self.calls if k!='translate'],['understand','audit','recheck']*2)

    def test_layout_change_requires_fresh_consent_and_hides_later_volume(self):
        a,b=self.chapters
        run=flow.create(self.store,self.bid,self.profiles,self.chapters)
        p=volume_plan.view(self.store,self.bid)
        rows=[{k:v[k] for k in ('id','chapters','title')} for v in reversed(p['volumes'])]
        body=dict(revision=p['revision'],volumes=rows)
        volume_plan.save(self.store,self.bid,dict(body,preview_revision=volume_plan.change(self.store,self.bid,body)['preview_revision']))
        with self.assertRaises(Conflict):
            flow.launch(self.store,run,self.profiles,server.pipeline_execute)
        plan=flow.snapshot(self.store,self.bid)[0]['handoff']
        self.assertEqual([v['chapters'] for v in plan['visits']],[[a],[b]])
        sent=[]
        def draft(cfg,snap):
            if cfg['_pipeline_chapter']==b:sent.append(snap)
            return self.initial(cfg,snap)
        with patch.object(server,'translate_api',side_effect=draft),patch.object(review_provider,'api_call',side_effect=self.model):
            server.pipeline_action(self.bid,run,dict(action='resume',profiles=self.profiles,
                                                    volume_confirmation=plan['confirmation']))
            done=self.wait(run)
        self.assertEqual(done['state'],'completed',done)
        self.assertTrue(sent)
        self.assertFalse(any(s.get('previous_chapter_summary') for s in sent))
        self.assertEqual(done['handoff']['visits'][-1]['checks']['memory_chapters'],0)

    def test_unknown_turn_cannot_be_skipped_or_resent_and_duplicate_preserves_selection(self):
        self.profiles['translation']=dict(backend='codex',model='small')
        run=flow.create(self.store,self.bid,self.profiles,self.chapters)
        with patch.object(server,'Codex') as client,patch.object(server,'archive_saved_chats'), \
             patch.object(dispatch_recovery,'inspect_codex') as lookup:
            provider=client.return_value.__enter__.return_value
            provider.origin,provider.principal='workshop-v1-test','test-account'
            provider.usage=None
            def lost(model,rid,*args,**kwargs):
                provider.remote_callback('codex','one','turn')
                raise ValueError('模擬中斷')
            provider.translate.side_effect=lost
            flow.launch(self.store,run,self.profiles,server.pipeline_execute)
            self.assertEqual(self.wait(run)['state'],'paused')
            with self.assertRaises(Conflict):
                flow.action(self.store,run,'skip')
            lookup.return_value=dict(state='unknown')
            with self.assertRaises(Conflict):
                server.pipeline_action(self.bid,run,dict(action='resume',profiles=self.profiles))
            lookup.assert_called_once()
            provider.translate.assert_called_once()
            rid,unit=self.store.db.execute('SELECT id,unit FROM requests').fetchone()
            text='初譯結果'
            lookup.return_value=dict(state='terminal',remote_status='completed',candidates=[text])
            result=server.pipeline_recover(self.bid,run)
            self.assertEqual(result['jobs'][0]['results'][0]['state'],'recovered',result)
            provider.translate.assert_called_once()
            chosen=self.store.edit(unit,'自行修訂',self.store.unit(unit)['version'])
            self.assertTrue(server.submit(rid,text)['saved'])
            with self.assertRaises(Conflict):
                server.submit(rid,'不同的晚到結果')
            self.assertEqual(self.store.unit(unit)['selected'],chosen)

    def test_revoked_summary_blocks_an_inflight_second_volume_answer(self):
        a,b=self.chapters
        db=self.store.db
        data=dict(overview='全文',chapters=[dict(chapter=a,summary='前卷的摘要')],relationships=[],uncertainties=[])
        u=self.store.units(self.bid,b)['items'][0]
        with db:
            db.execute("INSERT INTO understandings(id,book,chapters,data,source_hashes,version) VALUES('a',?,?,?,'{}',1)",
                       (self.bid,dumps([a]),dumps(data)))
            db.execute("INSERT INTO understanding_context VALUES(?,?,'a')",(self.bid,a))
            cfg=dict(language='ja',backend='chat',model='small',task='translate')
            snap=server.assignment('j',0,self.store.unit(u['id']),cfg,[])
            self.assertEqual(snap['previous_chapter_summary']['chapter'],a)
            db.execute("INSERT INTO jobs(id,book,config,state,total,created) VALUES('j',?,?,'running',1,1)",(self.bid,dumps(cfg)))
            db.execute("INSERT INTO requests VALUES('r','j',0,?,?,NULL)",(u['id'],dumps(snap)))
            dispatch_state.pin(self.store,'r',snap,'scope')
            dispatch_state.event(self.store,'r','started')
        understanding.revise(self.store,self.bid,'a',dict(action='disable',version=1))
        with self.assertRaisesRegex(Conflict,'前情摘要'):
            server.submit('r','晚到的回覆')
        self.assertIsNone(self.store.unit(u['id'])['selected'])
        self.assertIsNone(db.execute("SELECT receipt FROM requests WHERE id='r'").fetchone()[0])
