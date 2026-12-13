"""0.27.1 – isolated cross-connection, cache, selection and delivery contracts."""
import json
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import test_parallel_memory as f
from test_source_coverage import book
from understanding_fixture import fixture
from series_workshop import Workshop
from store import Store,Conflict,uid,dumps
import name_alignment as alignment
import name_consistency
import progress_cache
import review_state
from progress_benchmark import seed


class Alignments(f.Cases):
    def setUp(self):
        super().setUp()
        self.left=self.make()
        self.right=self.make(f.JP+f.JP.replace('第一巻 序章','第一巻 第一章').replace('月島ひかり','橘なつみ'),
                             'ja','original')
        self.first=self.pair(self.left,self.right)
        self.second_params=dict(self.params,right=f.bounds(self.right)['last'])
        self.second=f.align.preview(self.s,self.sid,self.second_params)
        self.peer=Store(self.s.path)
        self.addCleanup(self.peer.db.close)
        self.other=Workshop(self.peer)

    @staticmethod
    def request(params,preview,confirm=(1,)):
        groups=[dict(left=g['left'],right=g['right'],state='confirmed' if i in confirm else 'pending')
                for i,g in enumerate(preview['groups'])]
        return dict(request_key=uid(),action='align',data=dict(params,snapshot=preview['snapshot'],
                    revision=preview['revision'],groups=groups))

    def test_two_connections_compete_for_same_block(self):
        a=self.request(self.params,self.first)
        b=self.request(self.second_params,self.second)
        entered=threading.Event()
        waiting=threading.Event()
        original=f.align._groups
        def hook(*args):
            result=original(*args)
            if args[2]==self.first['id']:
                self.assertTrue(self.s.db.in_transaction)
                entered.set()
                self.assertTrue(waiting.wait(5))
            return result
        def second():
            self.assertTrue(entered.wait(5))
            waiting.set()
            return f.sources.execute(self.other,self.sid,b)
        with patch.object(f.align,'_groups',hook),ThreadPoolExecutor(2) as workers:
            one=workers.submit(f.sources.execute,self.w,self.sid,a)
            two=workers.submit(second)
            result=one.result(timeout=10)
            with self.assertRaises(Conflict):
                two.result(timeout=10)
        self.assertEqual(f.sources.execute(self.other,self.sid,a),result)
        self.assertEqual(len(f.align.records(self.s,self.sid,self.params['pair'])),1)
        self.assertFalse(self.peer.db.execute('SELECT 1 FROM series_source_actions WHERE id=?',
                                            (b['request_key'],)).fetchone())
        with self.assertRaises(Conflict):
            f.sources.execute(self.other,self.sid,dict(b,request_key=a['request_key']))

    def test_same_request_concurrent_and_receipt_failure_rollback(self):
        a=self.request(self.params,self.first)
        with patch.object(f.sources,'remember',side_effect=RuntimeError('receipt')):
            self.assertRaises(RuntimeError,f.sources.execute,self.w,self.sid,a)
        self.assertFalse(f.align.records(self.peer,self.sid,self.params['pair']))
        barrier=threading.Barrier(2)
        def submit(workshop):
            barrier.wait(timeout=5)
            return f.sources.execute(workshop,self.sid,a)
        with ThreadPoolExecutor(2) as workers:
            x,y=workers.map(submit,(self.w,self.other))
        self.assertEqual(x,y)
        self.assertEqual(x['revision'],1)

    def test_historical_conflicts_suspend_only_disputed_groups(self):
        a=self.request(self.params,self.first,[1,2])
        b=self.request(self.second_params,self.second,[1,3])
        x=f.sources.execute(self.w,self.sid,a)
        # Reconstruct two pre-fix independent confirmations. Restore the real
        # query before inspecting any current or historical consumer.
        with patch.object(f.align,'records',return_value=[]):
            y=f.sources.execute(self.other,self.sid,b)
        pair=self.params['pair']
        changes=self.s.db.total_changes
        groups=f.align.preview(self.s,self.sid,dict(pair=pair))['saved']
        self.assertEqual([(g['conflicts'],g['confirmed']) for g in groups],[(1,1),(1,1)])
        for doc in (x,y):
            self.assertEqual(len(f.align.confirmed(self.s,self.sid,f.pin(doc),prior=True)[2]),1)
            self.assertEqual(len(self.rows(dict(alignment=f.pin(doc)))),1)
        v=f.align.preview(self.s,self.sid,self.second_params)
        self.assertEqual([i for i,g in enumerate(v['groups']) if g.get('conflict')],[1])
        self.assertEqual(self.s.db.total_changes,changes)
        self.params=self.second_params
        v['groups'][1]['state']='pending'
        self.save_groups(v)
        self.assertEqual(len(self.rows(dict(alignment=f.pin(x)))),2)
        self.assertEqual(len(f.align.confirmed(self.s,self.sid,f.pin(y),prior=True)[2]),1)
        self.assertEqual(self.s.db.execute('SELECT COUNT(*) FROM parallel_chapters').fetchone()[0],3)

    def test_independent_pair_remains_eligible(self):
        self.save_groups(self.first,[1])
        other=self.make(f.JP.replace('星砂','銀砂'),'ja','original')
        two=self.save_groups(self.pair(self.left,other),[1])
        self.assertEqual(len(self.rows(two)),1)

class Projection(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store=Store(tmp.name)
        self.addCleanup(self.store.db.close)
        self.peer=Store(tmp.name)
        self.addCleanup(self.peer.db.close)

    def pronoun(self):
        s=self.store
        b=s.import_book(fixture(long=False),'ja','source')
        before='春人は星霧の都を出発した。賢者レイは春人の師だった。'
        after='春人離開星霧之都。賢者雷是他的師父。'
        s.save_term(b,{'kind':'人物','source':'春人','target':'春人'})
        k=next(u['id'] for u in s.units(b,0)['items'] if before in u['source_text'])
        u=s.unit(k)
        text=u['source_text'].replace(before,after)
        s.edit(k,text,0)
        u=s.unit(k)
        req=alignment.requirement(name_consistency.check(s,u,text),u['source_text'],text)
        mentions=req['mentions']
        choice=dict(mentions=[
         dict(mention_id=mentions[0]['id'],kind='translated',start_cp=text.index('春人'),end_cp=text.index('春人')+2,quote='春人',reason='保留第一次人物稱呼'),
         dict(mention_id=mentions[1]['id'],kind='pronominal',start_cp=text.index('他'),end_cp=text.index('他')+1,quote='他',reason='同句師徒關係仍明確指向春人')],extras=[])
        proof=alignment.validate_review(req,text,choice,'approved')
        result=dict(status='approved',checks={'audit':dict(verdict='approved',name_alignment_basis=proof,name_alignments=choice)},requirements=['audit'])
        self.book,self.key,self.req,self.result=b,k,req,result
        self.cid=u['chapter']

    def check_count(self,n):
        value=review_state.projection(self.store,self.book)
        self.assertEqual(value['pending'],n)
        self.assertEqual(value,review_state.build(self.store,self.book))

    def record(self,writer):
        alignment.record(writer,self.key,self.req,self.result)

    def test_insert_update_delete_changed_chapter_only(self):
        self.pronoun()
        self.check_count(1)
        for writer in (self.store,self.peer):
            for fn,n in [(self.record,0),(lambda s:alignment.invalidate(s,self.key),1),
                         (self.record,0),(lambda s:s.db.execute(
                          'DELETE FROM name_alignment_reviews WHERE unit=?',(self.key,)),1)]:
                before=progress_cache.versions(self.store,self.book)
                with writer.atomic_write():
                    fn(writer)
                after=progress_cache.versions(self.store,self.book)
                self.assertEqual([k for k in after if after[k]!=before.get(k)],['c'+str(self.cid)])
                self.check_count(n)

    def test_moving_a_review_invalidates_both_chapter_tokens_only(self):
        s=self.store
        seed(s,'a',5,2)
        seed(s,'b',1,1)
        first,last=['a'+f'{i:031x}' for i in (0,4)]
        with s.atomic_write():
            s.db.execute("INSERT INTO name_alignment_reviews VALUES(?,?,?,'approved')",(first,'old','{}'))
        before=progress_cache.versions(s,'a')
        other=progress_cache.versions(s,'b')
        with self.peer.atomic_write():
            self.peer.db.execute('UPDATE name_alignment_reviews SET unit=? WHERE unit=?',(last,first))
        after=progress_cache.versions(s,'a')
        self.assertEqual({k for k in after if after[k]!=before.get(k)},{'c0','c2'})
        self.assertEqual(progress_cache.versions(s,'b'),other)

    def test_rollback_and_savepoint_never_resurrect_approval(self):
        self.pronoun()
        self.check_count(1)
        with self.assertRaises(RuntimeError):
            with self.store.atomic_write():
                self.record(self.store)
                self.check_count(0)
                with self.assertRaises(ValueError):
                    with self.store.atomic_write():
                        alignment.invalidate(self.store,self.key)
                        self.check_count(1)
                        raise ValueError()
                self.check_count(0)
                self.assertEqual(review_state.projection(self.peer,self.book)['pending'],1)
                raise RuntimeError()
        self.check_count(1)

    def test_finalized_unit_preserves_approval_even_after_alignment_removed(self):
        self.pronoun()
        with self.store.atomic_write():self.record(self.store)
        before=review_state.projection(self.store,self.book)
        review_state.verify_unit(self.store,self.key,dict(basis=before['_unit_basis'][self.key]))
        with self.peer.atomic_write():alignment.invalidate(self.peer,self.key)
        self.check_count(0)
        chapter=review_state.projection(self.store,self.book)['chapters'][self.cid]
        self.assertEqual(chapter['human_verified'],1)

    def test_names_index_and_unit_specific_choices_match_direct_check(self):
        self.pronoun()
        s=self.store
        s.save_term(self.book,dict(kind='人物',source='星霧',target='霧都'))
        s.save_term(self.book,dict(kind='人物',source='賢者レイ',target='賢者雷',
                                   name_forms=[dict(kind='簡稱',source='レイ',target='雷')]))
        from review_context import digest
        import understanding
        u=s.unit(self.key)
        text=s.db.execute('SELECT text FROM revisions WHERE id=?',(u['selected'],)).fetchone()[0]
        raw=understanding.plain(u)
        a=raw.index('春人')
        choice=dict(unit_id=u['id'],source='春人',target='阿春',start_cp=a,end_cp=a+2)
        with s.atomic_write():
            for view in (digest(raw),'outdated'):
                s.db.execute('INSERT INTO person_occurrence_choices VALUES(?,?,?,?,?,?,?)',
                             (self.book,self.key,view,a,a+2,1,dumps(choice)))
        direct=name_consistency.check(s,u,text)
        actual={}
        original=name_consistency.check
        def observe(store,unit,*args,**kwargs):
            actual[unit['id']]=original(store,unit,*args,**kwargs)
            return actual[unit['id']]
        with patch.object(name_consistency,'check',observe):
            review_state.projection(s,self.book)
        self.assertTrue(direct)
        self.assertEqual(actual[self.key],direct)

    def test_one_proof_read_for_many_applicable_names(self):
        s=self.store
        seed(s,'a',25,25)
        s.save_term('a',dict(kind='人物',source='春人',target='春人'))
        with s.atomic_write():
            s.db.execute("""UPDATE units SET data=json_set(data,'$.source_text','春人が笑った。春人は寝た。')
                         WHERE book='a'""")
            s.db.execute("INSERT INTO revisions SELECT 'r'||id,id,'春人笑了。他睡了。','初譯',?,NULL FROM units WHERE book='a'",(time.time(),))
            s.db.execute("UPDATE units SET selected='r'||id,version=version+1 WHERE book='a'")
        queries=[]
        s.db.set_trace_callback(queries.append)
        try:
            p=review_state.projection(s,'a')
        finally:
            s.db.set_trace_callback(None)
        self.assertEqual(p['pending'],25)
        self.assertEqual(sum('name_alignment_reviews' in q for q in queries),1)
        self.assertFalse([q for q in queries if 'CREATE TABLE' in q or 'CREATE INDEX' in q])

    def test_bulk_reads_for_200_selected_units_and_50_names(self):
        s=self.store
        seed(s,'a',200,200)
        for i in range(50):
            s.save_term('a',dict(kind='人物',source='旅人第%d号'%i,target='旅人第%d號'%i))
        with s.atomic_write():
            s.db.execute("INSERT INTO revisions SELECT 'r'||id,id,'請開窗。','初譯',?,NULL FROM units WHERE book='a'",(time.time(),))
            s.db.execute("UPDATE units SET selected='r'||id,version=version+1 WHERE book='a'")
        statements=[]
        s.db.set_trace_callback(statements.append)
        try:p=review_state.projection(s,'a')
        finally:s.db.set_trace_callback(None)
        self.assertEqual((p['missing'],p['pending']),(0,0))
        self.assertLessEqual(sum('term_name_forms' in q for q in statements),1)
        self.assertLess(len(statements),60)
        self.assertEqual(p,review_state.build(s,'a'))

class ReferenceBoundary(f.Cases):
    def test_txt_gaps_and_position_preserved_on_reopen(self):
        raw='第一卷 序章\n小雅今天站在塔前。\n\n十年後，小雅成了旅店主人。\n'
        scope=self.scope(self.make(raw))
        params=self.packet(scope,1,2)
        rows=f.witness.scope(self.s,self.sid,scope)['rows']
        b=rows[2]['target'][0]
        self.assertEqual((b.gap_lines,b.gap,b.hard_break,b.possible_shift),(1,True,False,True))
        at=b.text.index('小雅')
        a,z=b.locate(at,at+2)['bytes']
        self.assertEqual(raw.encode()[a:z].decode(),'小雅')
        preview=self.preview(params)
        self.assertTrue(preview['warnings'])
        self.assertNotIn('異常留白',dumps(preview['messages']))
        self.restart()
        self.assertEqual(self.preview(params),preview)
        self.assertFalse(self.preview(self.packet(scope,2))['warnings'])

    def test_regular_layout_and_extra_gap(self):
        body='第一卷 序章\n門開了。\n\n小雅來了。\n\n十年後，小雅回來了。\n\n下雪了。\n\n\n【月島視角】天亮了。\n'
        spec=self.scope(self.make(body))
        self.assertFalse(self.preview(self.packet(spec,1,2,3,4))['warnings'])
        self.assertTrue(self.preview(self.packet(spec,4,5))['warnings'])

    def test_epub_page_mark_not_scene(self):
        for i,(mid,hard,soft) in enumerate([
                ('<hr/>',True,False),('<div epub:type="transition"></div>',True,False),
                ('<p>＊＊＊</p>',True,False),('<p>　</p><p>　</p>',False,True),
                ('<span epub:type="pagebreak" id="p2"/>',False,False)]):
            with self.subTest(mid=mid):
                spec=self.scope(self.make(book(f'<h1>第一章</h1><p>小雅在塔前等候。{i}</p>{mid}<p>十年後，小雅回到塔前。</p>')))
                params=self.packet(spec,1,2)
                if hard:
                    self.assertRaises(Conflict,self.preview,params)
                    self.assertTrue(self.preview(self.packet(spec,2)))
                else:
                    self.assertEqual(bool(self.preview(params)['warnings']),soft)

    def test_reopening_a_previously_extracted_scene_checks_boundaries_again(self):
        spec=self.scope(self.make(book('<h1>第一章</h1><p>小雅在塔前等候。</p><hr/><p>小雅走了。</p>')))
        params=self.packet(spec,1,2)
        # Reproduce a historical receipt from before structural separators
        # were consulted. The real gate must reject reuse and resubmission.
        with patch('reference_boundaries._transition',return_value=False):
            self.extract(params,[])
            previous=f.memory.run(self.s,self.sid,self.run_id)
        self.assertRaises(Conflict,f.memory.material,self.s,self.sid,previous)
        self.assertRaises(Conflict,self.preview,params)
        self.assertEqual(len(self.calls),1)
        self.assertEqual(f.memory.run(self.s,self.sid,self.run_id)['state'],'completed')

    def test_bilingual_other_side_and_merged_group(self):
        left=self.make('第一卷 序章\n小雅回家了。\n大家笑了。\n')
        right=self.make(book('<h1>第一章</h1><p>雅は家に帰った。</p><hr/><p>皆が笑った。</p>'),'ja','original')
        a=self.pair(left,right)
        self.assertEqual(len(a['left']),len(a['right']))
        a['groups']=[dict(left=[x['id']],right=[y['id']],state='pending')
                     for x,y in zip(a['left'],a['right'])]
        spec=self.save_groups(a,[1,2])
        self.assertRaises(Conflict,self.preview,self.packet(spec,0,1))
        self.assertTrue(self.preview(self.packet(spec,0)))
        b=f.align.preview(self.s,self.sid,self.params)
        b['groups']=[b['groups'][0],dict(left=[x['id'] for x in b['left'][1:]],
                   right=[y['id'] for y in b['right'][1:]],state='pending')]
        merged=self.save_groups(b,[1])
        self.assertRaises(Conflict,self.preview,self.packet(merged,0))

class Delivery(unittest.TestCase):
    def test_verified_inputs_shared_only_for_one_read(self):
        import manuscript
        import test_reference_examples as ref
        case=ref.Bilingual()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.bind(case.approved,include_example=True)
        calls=[]
        original=manuscript.checksum
        def check(path):
            calls.append(str(path))
            return original(path)
        with patch.object(manuscript,'checksum',check):
            old=case.assignment()
            self.assertEqual(len(old['prior_examples']['items']),1)
            self.assertTrue(old['_series_references'])
            self.assertEqual(len(calls),len(set(calls)))
            seen=set(calls)
            self.assertGreaterEqual(len(seen),5)
            calls.clear()
            def guard():return ref.gate.guard(case.s,case.book,old,case.unit['id'])
            guard()
            self.assertEqual(set(calls),seen)
            self.assertEqual(len(calls),len(seen))
            case.save('enabled',dict(source=case.jp['source'],revision=1,enabled=False))
            self.assertRaises(Conflict,guard)
            self.assertNotIn('prior_examples',case.assignment())
            self.assertIsNone(f.visibility._reads.get())

    def test_revoking_the_translation_side_also_blocks_earlier_receipts(self):
        import test_reference_examples as ref
        case=ref.Bilingual()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.bind(case.approved,include_example=True)
        old=case.assignment()
        self.assertEqual(len(old['prior_examples']['items']),1)
        case.save('enabled',dict(source=case.zh['source'],revision=1,enabled=False))
        self.assertRaises(Conflict,ref.gate.guard,case.s,case.book,old,case.unit['id'])
        self.assertNotIn('prior_examples',case.assignment())

    def test_receipt_write_failure_rolls_back_candidates_and_completion(self):
        case=f.Cases()
        self.addCleanup(case.doCleanups)
        case.setUp()
        params=case.packet(case.scope(case.make()),1)
        original=f.runs._update
        completions=[]
        def break_write(store,series,ident,state,message,stats):
            original(store,series,ident,state,message,stats)
            if state=='completed':
                completions.append(stats['candidates'])
                if len(completions)==1:
                    raise OSError('simulated write failure')
        with patch.object(f.runs,'_update',break_write):
            items=case.extract(params,[f.item('月島光','月島光走到星砂塔前。')],expected='failed')
        self.assertEqual(completions,[1])
        self.assertEqual(items,[])
        self.assertNotIn('candidates',case.preview(params)['previous']['metrics'])
        self.assertEqual(len(case.calls),1)

    def test_multiple_confirmations_reuse_service_not_grants(self):
        import test_local_services as services
        from pathlib import Path
        host=services.host
        pool=host.Pool(ttl=10,timeout=2)
        events=[]
        self.addCleanup(pool.close)
        case=f.Cases()
        self.addCleanup(case.doCleanups)
        case.setUp()
        spec=case.scope(case.make())
        packets=[case.packet(spec,i) for i in (1,2,3)]
        responses=[]
        def send(url,route,body,key,local_only,timeout,dispatch):
            self.assertTrue(local_only)
            dispatch('started')
            responses.append(body)
            if len(responses)==3:
                active=case.s.db.execute("SELECT id FROM reference_runs WHERE state='sent'").fetchone()
                f.runs.status(case.s,case.sid,dict(id=active[0],cancel=True))
            dispatch('returned')
            return f.render([])
        def launch(root,name):return services.FakeChild(name,events)
        def run(packet):
            plan=case.preview(packet)
            body=dict(packet,signature=plan['signature'],request_key=uid(),confirmed=True)
            ident=f.runs.start(case.s,case.root,case.sid,body)['id']
            end=time.monotonic()+5
            while ident in f.runs._cancels and time.monotonic()<end:time.sleep(.01)
            return f.runs.status(case.s,case.sid,dict(id=ident))
        with patch.object(host,'pool',pool),patch.object(host,'launch',launch),\
             patch.object(host,'probe',lambda cfg:('ready' if pool.child else 'offline',[])),\
             patch.object(f.runs.providers,'api_call',send):
            a=run(packets[0])
            self.assertEqual(a['state'],'completed',a)
            self.assertFalse(a['metrics']['service_reused'])
            b=run(packets[1])
            self.assertEqual(b['state'],'completed',b)
            self.assertTrue(b['metrics']['service_reused'])
            self.assertEqual(a['id'],run(packets[0])['id'])
            self.assertEqual(len(responses),2)
            self.assertEqual(events,['start qwen4'])
            with pool.hold(Path.cwd(),services.profiles()['translation'],threading.Event(),{},release=True):
                self.assertEqual(events[1],'stop qwen4')
            self.assertEqual(run(packets[2])['state'],'cancelled')
            self.assertIsNone(pool.child)
            self.assertEqual(len(responses),3)
