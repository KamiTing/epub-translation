"""T01–M01. Synthetic data only. Live subscription checks are separate."""
import json,sys,sqlite3,unittest,types,copy,tempfile
from pathlib import Path
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'core')]
import server,review_state,review_transport,workflow_policy
import manual_review,book_pipeline as flow
import mcp_wire as wire,context_plan,page_capacity,risk_locations as locations
import input_integrity,review_render,chapter_review
from store import Store,Conflict
import test_chapter_products as products
import test_independent_checks as fixture
import test_work_obligations as suite


class Delivery(unittest.TestCase):
    def test_wire_accounting_and_missing_ack(self):
        db=sqlite3.connect(':memory:');self.addCleanup(db.close)
        st=types.SimpleNamespace(db=db)
        payload=dict(_presentation_kind='review_text',page=0,text='白い塔。「水晶」\n"反斜線\\"'*93)
        old=dict(text=payload['text'],page=0)
        args=dict(request_id='r',page=0)
        self.assertLess(wire.reserved(payload),wire.reserved(old))
        context_plan.save(st,'r',{'budget':{'effective_input_budget_tokens':wire.reserved(payload)*3}})
        def send(n):
            meta=dict(nonce=str(n)*32,version=wire.VERSION,id_bytes=wire.length(n))
            context_plan.charge_read(st,'r',wire.PAGE,args,payload,meta=meta)
            return dict(nonce=meta['nonce'],bytes=wire.length(dict(jsonrpc='2.0',id=n,result=wire.tool_result(payload))),elapsed_ms=3)
        lost=send(1)
        self.assertFalse(wire.evidence_ready(st,'r'))
        used=db.execute("SELECT delivered_proxy FROM context_delivery_usage WHERE request='r'").fetchone()[0]
        self.assertEqual(used,lost['bytes']+context_plan.size([wire.PAGE,args]))
        self.assertFalse(wire.confirm(st,'r',dict(lost,bytes=1))['ok'])
        with self.assertRaises(input_integrity.InputBlocked):input_integrity.require_ready(st,'r')
        receipt=send(2)
        with self.assertRaises(ValueError):wire.confirm(st,'wrong',receipt)
        self.assertTrue(wire.confirm(st,'r',receipt)['ok'])
        self.assertTrue(wire.evidence_ready(st,'r'))
        wire.confirm(st,'r',receipt)
        totals=context_plan.delivery_summary(st,'r')
        self.assertEqual((totals['calls'],totals['failed_calls'],totals['written_bytes']),(1,1,receipt['bytes']))
        self.assertEqual(totals['measurement'],wire.VERSION)
        self.assertNotIn('白い塔',str(db.execute('SELECT * FROM mcp_writes').fetchall()))
        self.assertNotIn('白い塔',str(totals))

    def test_continue_pinned_pages_after_upgrade(self):
        cfg=dict(backend='codex',model='test',input_presentation='markdown')
        block=dict(kind='source',id='u',path='data.0',payload='山。'*6000,
                   source=dict(unit_id='u',source_sha256='0'*64))
        with tempfile.TemporaryDirectory() as tmp,patch.object(page_capacity,'client',return_value='v1'),patch.object(
                review_render,'build_context',return_value=dict(blocks=[block],semantic_hash='x')):
            root=Path(tmp)
            path=root/'.runtime'/'mcp-pages.json'
            path.parent.mkdir()
            key=page_capacity.identity(cfg,root)
            rows=[dict(identity=key,fixture='same',cap=c,verified=True,pages=9-i,
                       written_pages=9-i,seconds=10-i) for i,c in enumerate(wire.LADDER[:3])]
            path.write_text(json.dumps(rows[:2]),encoding='utf8')
            cap=page_capacity.profile(cfg,root)['cap']
            snap=dict(_transport_limits=dict(version='bounded_legacy.1',max_tool_result_bytes=6144))
            snap['_render']=review_render.render_bundle(snap,'markdown',cap,page_limit=cap)
            snap['_render'].update(page_limit=cap,capability=key)
            pages=copy.deepcopy(snap['_render']['pages'])
            self.assertGreater(len(pages),1)
            page_capacity.verify(snap,root)
            path.write_text(json.dumps(rows),encoding='utf8')
            page_capacity.verify(snap,root)
            self.assertEqual(wire.limit_for(snap),12288)
            self.assertEqual(snap['_render']['pages'],pages)
            self.assertEqual(page_capacity.profile(cfg,root)['cap'],24576)
            path.write_text(json.dumps(rows[::2]),encoding='utf8')
            with self.assertRaises(input_integrity.InputBlocked):
                page_capacity.verify(snap,root)

    def test_fixed_caps_and_paging(self):
        records=[dict(identity='machine',fixture='same',cap=c,verified=True,pages=9-i,
                      written_pages=9-i,seconds=10-i) for i,c in enumerate(wire.LADDER)]
        self.assertEqual(page_capacity.choose(records,'other'),6144)
        self.assertEqual(page_capacity.choose(records,'machine'),65536)
        records[2]['verified']=False
        self.assertEqual(page_capacity.choose(records,'machine'),12288)
        self.assertEqual(page_capacity.choose(records[1:],'machine'),6144)
        text='行頭　𠮷「蒼之魔法」\n「\\」"\\n' * 1600
        snap={'_transport_limits':dict(version='bounded_legacy.1',max_tool_result_bytes=6144)}
        block=dict(kind='source',id='u',path='data.0',payload=text,source=dict(unit_id='u',source_sha256='0'*64))
        with patch.object(review_render,'build_context',return_value=dict(blocks=[block],semantic_hash='x')):
            for presentation in ('json','markdown'):
                for cap in wire.LADDER:
                    b=review_render.render_bundle(snap,presentation,cap,page_limit=cap)
                    self.assertEqual(''.join(s['text'] for page in b['pages'] for s in page['source_spans']),text)
                    for p in b['pages']:
                        res={k:p[k] for k in ('page','content_type','content_sha256','text')}
                        res.update(_presentation_kind='review_text',render_hash=b['render_hash'],total_pages=len(b['pages']))
                        self.assertLessEqual(wire.reserved(res),cap)
        cfg=dict(backend='codex',model='test',input_presentation='markdown')
        with tempfile.TemporaryDirectory() as tmp,patch.object(page_capacity,'client',return_value='v1'):
            root=Path(tmp)
            (root/'.runtime').mkdir()
            identity=page_capacity.identity(cfg,root)
            path=root/'.runtime'/'mcp-pages.json'
            path.write_text(json.dumps([dict(row,identity=identity) for row in records]),encoding='utf8')
            pinned=dict(_render=dict(page_limit=12288,capability=identity))
            page_capacity.verify(pinned,root)
            self.assertEqual(page_capacity.profile(dict(cfg,input_presentation='json'),root),{})
            with patch.object(page_capacity,'client',return_value='v2'),self.assertRaises(input_integrity.InputBlocked):
                page_capacity.verify(pinned,root)
        with self.assertRaises(input_integrity.InputBlocked):
            page_capacity.verify(dict(_render=dict(page_limit=24576,capability={})),Path('missing-client'))


class Risks(unittest.TestCase):
    def test_polarity_names_speakers_and_boundaries(self):
        source='雨は降らない。シゲさんが来た。彼女は笑った。'
        item=dict(target_version='pinned')
        terms={'シゲさん':{'阿茂先生'}}
        def scan(text):
            return locations.locate(dict(source_text=source,proposed_translation=text),item,terms,['negation'])
        normal=scan('沒有下雨。阿茂先生來了。她笑了。')
        self.assertTrue(all(not h['mandatory'] for h in normal['locations']))
        changed=scan('下雨了。阿信來了。他笑了。')
        self.assertEqual([h['mandatory'][0] for h in changed['locations']],['polarity','name_conflict','speaker_conflict'])
        self.assertEqual(changed['write_ranges'],[])
        self.assertNotEqual(changed['target_hash'],normal['target_hash'])
        self.assertEqual(scan('「天空陰暗。」')['alignment'],'unit')
        self.assertEqual(changed['locations'][1]['read_source'],[0,len(source)])

    def test_counters_dependency_and_ambiguity(self):
        snap=dict(_check_zones={'a':1,'b':1,'c':2,'d':3},_sources={k:dict(text='稱呼') for k in 'abcd'})
        data=dict(fact_graph=dict(claims=[dict(id='x',evidence_refs=['s'])],
                      evidence=[dict(id='s',unit_id='a',quote='稱呼'),dict(id='r',unit_id='c',quote='稱呼')]),
                  text_dependencies=[dict(unit_id='b',claim_refs=['x'],start_cp=0,end_cp=1)],
                  counter_evidence=[dict(claim_id='x',evidence_refs=['r'])])
        r=locations.dependents(data,snap,{'claims:x':dict(verdict='rejected')},[dict(id='claims:x',value={})])
        self.assertEqual(r['affected'],list('abc'))
        self.assertFalse(r['whole'])
        data['context']=dict(uncertainties=[{'zone':1}])
        data['counter_evidence']=[]
        self.assertEqual(locations.dependents(data,snap,{},[])['affected'],['a','b'])
        data['context']=dict(uncertainties=['無法定位的代詞'])
        self.assertTrue(locations.dependents(data,snap,{},[])['whole'])
        data['context']={'uncertainties':'身分不明'}
        snap['_scene_index']={k:dict(chapter=0,scene=z) for k,z in snap['_check_zones'].items()}
        data['scene_evidence']=[dict(text='身分不明',claim=None,scenes=[dict(chapter=0,scene=1)])]
        local=locations.dependents(data,snap,{},[])
        self.assertEqual([r['scope'] for r in local['reasons']],['scene'])
        self.assertEqual(local['affected'],['a','b'])
        data.update(scene_evidence=[],context={},text_dependencies=[])
        memory=locations.dependents(data,snap,{'claims:x':dict(verdict='uncertain')},
                                               [dict(id='claims:x',value=dict(kind='event'))])
        self.assertEqual(memory['reasons'][0]['scope'],'memory')
        self.assertFalse(memory['affected'])

    def test_graph_follow_up_respects_scope(self):
        import check_coverage
        entries={'unit:'+k:dict(bucket='skipped',reasons=[],zone=1,kind='narration',
                                  comparison=dict(source_chars=15)) for k in 'ab'}
        entries['claims:q']=dict(bucket='mandatory',reasons=['graph'])
        ledger=dict(entries=entries,events=[],follow_up={},protected=['c','e'],
                    carried={'d':dict(zone=4,kind='narration',version='v',outside=True)},
                    risk_map=dict(graph_routes={'claims:q':dict(scope='evidence',units=['a','c','d'])}))
        vote=[dict(id='claims:q',verdict='rejected')]
        self.assertEqual(check_coverage.promote(ledger,vote),['unit:a'])
        self.assertEqual(ledger['events'][0]['additional_chars'],15)
        self.assertEqual(ledger['notices'],['c'])
        self.assertEqual(list(ledger['follow_up']),['d'])
        self.assertEqual(check_coverage.promote(ledger,vote),[])


MANUAL=dict(review_mode='human',adoption='manual',manual_scope='all_units')
AUTO=dict(review_mode='machine')


class Modes(unittest.TestCase):
    initialize=fixture.Delivery.initialize
    provider=products.Workflow.provider
    run_queue=products.Workflow.run_queue
    result=products.Workflow.result

    def initial(self,config,snap):
        self.calls.append('translate')
        return json.dumps(dict(text=self.drafts[self.keys.index(snap['unit_id'])]))

    def setUp(self):
        products.Workflow.setUp(self)
        self.behavior='finish';self.reject={'claims:c2'}
        answer=products.answer
        def proposals(keys,dep):
            data=answer(keys,dep)
            edits=[(1,'回答','答道','答えた'),(2,'守門人','看門人','門の番'),
                   (4,'並非','並不是','ではなく'),(5,'隔天早上','翌晨','翌朝')]
            edits.extend((i,'黎明時分','天亮了','夜が明けた') for i in range(6,10))
            data['patches'].extend(dict(unit_id=keys[i],before=a,after=b,reason='用字',evidence=q)
                                   for i,a,b,q in edits)
            return data
        self.enterContext(patch.object(products,'answer',side_effect=proposals))
        self.drafts=fixture.DRAFTS+['黎明時分。'+chr(19968+i) for i in range(6)]
        self.bid=self.store.import_book(fixture.source(fixture.LINES+['夜が明けた。'+chr(19968+i) for i in range(6)]),'ja','source')
        self.keys=[u['id'] for u in self.store.units(self.bid,0)['items']]
        self.assertEqual(len(self.keys),12)
        for key in self.keys[-2:]:
            self.store.edit(key,'先前已定案。',0)
            self.approve(key)

    def basis(self,key):
        return review_state.projection(self.store,self.bid)['_unit_basis'][key]

    def approve(self,key):
        review_state.verify_unit(self.store,key,dict(basis=self.basis(key)))

    def change(self,rid,mode):
        plan=flow.change_policy(self.store,rid,dict(workflow=mode))
        flow.change_policy(self.store,rid,dict(workflow=mode,preview_revision=plan['preview_revision']),True)
        self.profiles=json.loads(self.store.db.execute('SELECT config FROM book_pipelines WHERE id=?',(rid,)).fetchone()[0])
        return plan['chapters'][0]

    def test_twelve(self):
        first=self.run_queue()
        self.assertEqual(first['state'],'completed_with_warnings',first.get('error'))
        run=first['id'];res=self.result(run)
        self.assertEqual(len(res['products']['text']['waiting']),1)
        self.assertEqual(set(res['applied']),set(self.keys[1:10]))
        trace=server.pipeline_detail(self.bid,run,0)['comparison']
        self.assertEqual(trace['stats']['unselected'],0)
        self.assertEqual(len([k for k in trace['entries'] if k.startswith('unit:')]),10)
        self.assertIn(self.keys[0],trace['risk_map']['affected'])
        self.assertEqual(len(set(res['unit_outcomes'])-set(res['pending_units'])),9)
        self.assertEqual(self.calls.count('translate'),10)
        self.calls.clear();self.packets.clear()
        # Represents the boundary with another chapter still queued.
        with self.store.db:self.store.db.execute("UPDATE book_pipelines SET state='paused' WHERE id=?",(run,))
        preview=self.change(run,MANUAL)
        self.assertEqual(preview['impact']['personal'],10)
        self.assertEqual(preview['long_calls'],0,preview['next_stage'])
        prior=[self.store.unit(k)['selected'] for k in self.keys]
        new=Store(self.store.path)
        self.addCleanup(new.db.close)
        self.store=server.store=new
        flow.recover(new)
        paused=flow.snapshot(new,self.bid)[0]
        self.assertEqual(paused['state'],'paused')
        q=paused['personal']
        self.assertEqual((q['confirmed'],q['remaining'],q['held']),(2,10,1))
        overview=review_state.projection(new,self.bid)['chapters'][0]
        self.assertEqual(overview['personal_remaining'],10)
        self.assertFalse(overview['text_complete'])
        self.assertEqual(prior,[self.store.unit(k)['selected'] for k in self.keys])
        self.approve(self.keys[2])
        for k,action in zip(self.keys[4:6],['hold','reject']):
            manual_review.save(new,k,dict(action=action,basis=self.basis(k),note='待核對稱呼'))
            with self.assertRaises(Conflict):manual_review.save(new,k,dict(action='release',basis=self.basis(k)))
        self.change(run,AUTO)
        q=flow.snapshot(new,self.bid)[0]['personal']
        self.assertEqual({i['unit'] for i in q['pending']},set(self.keys[4:6]))
        import finalization
        for k in self.keys[4:6]:
            self.assertIn(server.unit_detail(k)['attention']['action'],('hold','reject'))
            with self.assertRaises(Conflict):finalization.guard_model_edit(new,new.unit(k))
        self.assertEqual(review_state.projection(new,self.bid)['chapters'][0]['personal_remaining'],2)
        self.run_queue(run)
        self.assertEqual(self.calls,[])
        self.assertEqual(self.packets,[])
        self.assertEqual(prior,[self.store.unit(k)['selected'] for k in self.keys])

    def test_stop_and_resume(self):
        self.profiles['workflow']=dict(MANUAL,pause_at=['draft','names'])
        paused=self.run_queue()
        self.assertEqual(paused['state'],'paused',paused.get('error'))
        self.assertIn('初稿',paused['manual_stop'])
        self.assertEqual(paused['chapters'][0]['stage'],'understand')
        self.assertEqual(self.calls.count('translate'),10)
        self.run_queue(paused['id'])
        self.assertEqual(self.calls.count('translate'),10)
        self.assertEqual(self.calls.count('understand'),1)
        self.assertEqual(manual_review.stop_reason(self.store,dict(config=json.dumps({'workflow':AUTO})),0,'translate',self.keys,None),None)

    def test_name_stop(self):
        k=self.keys[1]
        self.store.edit(k,self.drafts[1],0)
        self.store.save_term(self.bid,dict(kind='人物',source='三原涼',target='三原亮'))
        cfg=dict(config=json.dumps(dict(workflow=dict(MANUAL,pause_at=['names']))))
        self.assertIn('稱呼衝突',manual_review.stop_reason(self.store,cfg,0,'translate',[k],None))

class Stops(unittest.TestCase):
    def test_stop_before_next_volume(self):
        from test_volume_handoff import Handoff
        import review_provider
        case=Handoff()
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.addCleanup(case.tearDown)
        case.profiles['workflow']=dict(review_mode='human',pause_at=['volume'])
        body=dict(profiles=case.profiles,chapters=case.chapters,scope='selected')
        preview=server.pipeline_preview(case.bid,body)
        with patch.object(server,'translate_api',side_effect=case.initial),patch.object(review_provider,'api_call',side_effect=case.model):
            run=server.pipeline_start(case.bid,dict(body,preview_revision=preview['preview_revision']))['id']
            paused=case.wait(run)
        self.assertEqual((paused['state'],[c['stage'] for c in paused['chapters']]),
                         ('paused',['done','translate']),paused.get('error'))
