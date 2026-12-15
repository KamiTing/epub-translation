"""K10b offline checks. Only synthetic data, no provider or personal library."""
import json
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import analysis_windows
import knowledge_route
import memory_context
import memory_pages
import paragraph_drafts
import providers
import reference_delivery
import scene_analysis
from input_integrity import InputBlocked
from store import Conflict,dumps
import test_parallel_memory as parallel


def history(n=1,person='カナ',chapter=0):
    entities=[dict(id='p',canonical_source=person)]
    edges=[]
    for i in range(n):
        name='ミオ' if not i else '友人'+str(i)
        key='q'+str(i)
        entities.append(dict(id=key,canonical_source=name))
        edges.append(dict(subject_id='p',object_id=key,relation='旧友' if not i else '同僚',
                          evidence=dict(unit_id=str(i),quote=name+'と同じ学校だった。')))
    return dict(chapter=chapter,graph=dict(entities=entities,aliases=[],relations=edges))


class Routing(unittest.TestCase):
    def test_sakura_real_adapter_keeps_guidance_without_graph_noise(self):
        config=dict(backend='chat',output_mode='sakura',local_only=True,base_url='http://127.0.0.1:11434/v1',model='sakura')
        prompts=[]
        for n in (0,8,10):
            snap=dict(task='translate',source_language='ja',source_text='ミオが来た。',
                terms=[dict(source='ミオ',target='美緒')],book_guidance=['不要加敬稱'],
                human_checked_context=dict(items=[{'value':'旁人'*300}]*n))
            with patch('providers.api_call',return_value=dict(done=True,done_reason='stop',response='美緒來了。')) as call:
                providers.translate_api(config,snap)
                prompts.append(call.call_args.args[2]['prompt'])
        self.assertEqual(len(set(prompts)),1)
        self.assertIn('不要加敬稱',prompts[0])
        self.assertIn('ミオ->美緒',prompts[0])
        with patch('providers.api_call') as call:
            with self.assertRaises((ValueError,RuntimeError,InputBlocked)):
                providers.translate_api(config,dict(snap,book_guidance=['必須'*5000]))
            call.assert_not_called()

    def test_override_conflict_and_extraction(self):
        row=dict(source='ミオ',target='小美',context='ミオが来た。')
        a=dict(terms=[dict(source='ミオ',target=t) for t in ['美緒','美央']],
               person_context=dict(confirmed_occurrences=[row]))
        pairs,choices,reasons=knowledge_route.draft_rules(a,'ミオが来た。')
        self.assertEqual((pairs,choices),([],[row]))
        self.assertIn(('forbidden','conflicting_identity'),knowledge_route.draft_rules(a,'ミオが去った。')[2])
        import reference_scope
        with self.assertRaises(Conflict):
            reference_scope.packet(dict(direction='ja-index',rows=[dict(target=[],other=['wrong side'])]))

    def test_readonly_prior_only_and_not_a_new_target(self):
        for previous,count in [('カナが言った。',1),('カナとユキが話した。',2)]:
            units=[dict(unit_id=str(i),revision=1,version=1,source_text=t)
                   for i,t in enumerate([previous,'彼女は帰った。','ミナが来た。'])]
            pool=[history(),history(person='ユキ',chapter=1),history(person='ミナ',chapter=2)]
            s=dict(_sources={u['unit_id']:dict(text=u['source_text'],source_sha256='0') for u in units},
                   draft_chapters=[dict(chapter=3,units=units)],output_contract='',
                   machine_reviewed_context=[],_knowledge_pool={'machine':pool})
            scene_analysis.prepare(None,s)
            s['machine_reviewed_context']=[]
            w=analysis_windows.scope(s,{'1'})
            self.assertEqual(w['analysis_window']['target_unit_ids'],['1'])
            self.assertEqual(len(w['machine_reviewed_context']),count)
            self.assertEqual(w['machine_context_coverage']['prior_candidates'],count)
            self.assertFalse(analysis_windows.scope(s,{'1'},include_neighbors=False)['machine_reviewed_context'])

    def test_dense_direct_and_one_endpoint_counter_evidence(self):
        m=history(101)
        m['graph']['relations'].append(dict(subject_id='q0',object_id='p',relation='否定',
                                        evidence=dict(unit_id='later',quote='今は違う。')))
        for source in ('カナとミオ','カナの旧友'):
            chosen,stats=memory_context.select([m],source,max_bytes=600)
            self.assertLessEqual(stats['included_bytes'],600)
            self.assertEqual({r['relation'] for r in chosen[0]['graph']['relations']},{'旧友','否定'})
            self.assertTrue(stats['proof_queries'])
            self.assertEqual(knowledge_route.size(chosen),stats['included_bytes'])
        self.assertEqual(len(memory_context.select([m],'カナとミオ')[0]),1)
        pool=[history(chapter=i) for i in range(100)]
        self.assertEqual(memory_context.select(pool,'カナ'),memory_context.select(pool[::-1],'カナ'))
        self.assertFalse(memory_context.select([m],'ミオ',max_bytes=200)[0])

    def test_active_claims_only_and_separate_events(self):
        import fact_memory
        from test_entity_contract_v3 import fixture
        from entity_contract_v3 import normalize
        value,sources=fixture()
        for i in range(18):
            key=str(i)
            name='任務'+key+'號'
            quote='星砂塔で夜明けを待つと約束した。' if i==17 else name
            sources[key]=quote
            value['evidence'].append(dict(id='evx'+key,unit_id=key,start_cp=0,end_cp=len(quote),quote=quote))
            value['claims'].append(dict(id='cx'+key,kind='event',subject='e1',object=name,
                statement='完成'+name,certainty='explicit',evidence_refs=['evx'+key]))
        graph,facts=normalize(value,sources)
        graph['claims']=facts['claims']
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        store=SimpleNamespace(db=db)
        fact_memory.save(store,'r','b',facts)
        fact_memory.activate(store,'r',{c['id'] for c in facts['claims']})
        m=dict(chapter=0,graph=graph,facts=fact_memory.active(store,'r'),review_id='r')
        text='涼は日の出前に星砂塔へ向かった。'
        view=memory_context.relevant_view(store,m,text)
        rows,stats=memory_context.select([view],text,max_bytes=4000)
        self.assertTrue(stats['omitted_groups'])
        self.assertIn('cx17',[c['id'] for c in rows[0]['facts']['claims']])
        self.assertIn('evx17',[e['id'] for e in rows[0]['facts']['evidence']])
        self.assertIn('c1',[c['id'] for c in rows[0]['facts']['claims']])

    def test_scoped_exact_page_receipt_revocation_and_limit(self):
        records=[history(2)]
        records[0]['graph']['relations'][0]['evidence']['quote']='依據'*2500
        store=SimpleNamespace(db=sqlite3.connect(':memory:'))
        self.addCleanup(store.db.close)
        index={}
        chosen,stats=memory_context.select(records,'カナとミオ',index=index)
        query=stats['proof_queries'][0]['query']
        snap=dict(_book='b',_memory_catalog=memory_pages.pin(store,'b',records),
                  _proof_index=index,machine_context_coverage=stats,machine_reviewed_context=chosen)
        store.db.execute('CREATE TABLE requests(id TEXT,snapshot TEXT)')
        store.db.execute('INSERT INTO requests VALUES(?,?)',('r',dumps(snap)))
        with patch('book_pipeline.memory',return_value=records):
            with self.assertRaises(Conflict):memory_pages.read(store,'other',snap,query)
            with self.assertRaises(Conflict):memory_pages.read(store,'r',snap,'@proof:unknown')
            self.assertEqual(memory_pages.usage(store,'r')['pages'],0)
            page=memory_pages.read(store,'r',snap,query,record=False)
            self.assertEqual(memory_pages.usage(store,'r')['pages'],0)
            import mcp_wire
            mcp_wire.setup(store)
            memory_pages.pending(store,'r','ticket',page)
            store.db.execute("INSERT INTO mcp_writes VALUES(1,'r','memory','ticket',10,100,NULL,NULL,NULL,6144,'pending')")
            self.assertFalse(mcp_wire.confirm(store,'r',dict(nonce='ticket',elapsed_ms=2,bytes=99))['ok'])
            self.assertEqual(memory_pages.usage(store,'r')['pages'],0)
            with patch('input_integrity.resolve'):
                self.assertTrue(mcp_wire.confirm(store,'r',dict(nonce='ticket',elapsed_ms=2,bytes=100))['ok'])
            chunks=[page['json_text']]
            with self.assertRaises(InputBlocked):memory_pages.require_complete(store,'r',snap)
            with patch('book_pipeline.memory',return_value=[]):
                with self.assertRaises(Conflict):memory_pages.read(store,'r',snap,query,page['next_offset'])
            self.assertEqual(memory_pages.usage(store,'r')['pages'],1)
            while page['next_offset'] is not None:
                page=memory_pages.read(store,'r',snap,query,page['next_offset'])
                chunks.append(page['json_text'])
            memory_pages.require_complete(store,'r',snap)
            result=json.loads(''.join(chunks))
            self.assertEqual(result['matches'],[index[query]])
            usage=memory_pages.usage(store,'r')
            self.assertEqual(usage['window_bytes'],usage['first_bytes']+usage['lookup_bytes'])
            self.assertEqual(usage['pages'],len(chunks))
            limited=dict(snap,max_lookup_calls=0)
            store.db.execute('INSERT INTO requests VALUES(?,?)',('limited',dumps(limited)))
            with self.assertRaises(InputBlocked):memory_pages.read(store,'limited',limited,query)
            self.assertFalse(memory_pages.usage(store,'limited')['pages'])

    def test_human_cap_after_matching_and_resume_basis(self):
        import analysis_resume
        entries=[dict(value={'source':'別人'},evidence={'quote':'遠處'*9000},chapter=0),
                 dict(value={'source':'ミオ'},chapter=1)]
        selected=knowledge_route.human_view(dict(items=entries),'ミオ')
        self.assertEqual(selected['items'],entries[1:])
        old=dict(_sources={},draft_chapters=[],human_checked_context=selected,
                 machine_reviewed_context=memory_context.select([history()],'カナ')[0])
        other=history(person='無關',chapter=42)
        current=dict(old,machine_reviewed_context=memory_context.select([other,history()],'カナ')[0])
        self.assertTrue(analysis_resume._same_context(old,current))
        self.assertFalse(analysis_resume._same_context(old,dict(current,human_checked_context={})))

    def test_partial_occurrence_position_has_no_external_quote(self):
        unit=dict(parts=[dict(id='a',source_text='秘密',mapping={}),
                         dict(id='b',source_text='ミオです',mapping={})])
        rows=[dict(source='ミオ',target='小美',start_cp=4,end_cp=6,context='秘密\n\nミオです')]
        mapped=knowledge_route.paragraph_choices(unit,['b'],rows)
        self.assertEqual((mapped[0]['start_cp'],mapped[0]['context']),(0,'ミオです'))
        self.assertEqual(knowledge_route.paragraph_choices(unit,['a'],rows),[])

    def test_partial_has_same_binding_and_no_neighbour(self):
        case=parallel.FirstUse()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.bind(case.claim)
        unit=case.unit
        cfg=dict(language='zh-Hans',backend='chat',base_url='http://127.0.0.1:8080/v1',local_only=True)
        part=paragraph_drafts.block_id(unit['parts'][0])
        terms=[dict(kind='記憶',source='風格',target='簡潔')]
        result=paragraph_drafts.snapshot(case.s,unit,[part],cfg,terms)
        self.assertEqual(result['_series_references'],case.snapshot()['_series_references'])
        self.assertEqual(result['book_guidance'],terms)
        self.assertNotIn('小光',dumps(result))
        self.assertFalse(result.get('prior_examples'))
        reference_delivery.guard(case.s,case.book,result,unit['id'])
        second=paragraph_drafts.block_id(unit['parts'][1])
        self.assertNotIn('_series_references',paragraph_drafts.snapshot(case.s,unit,[second],cfg,terms))
