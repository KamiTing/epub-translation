"""K10b-10/11. Frozen v3 facts, actual renderers, page and delivery contracts."""
import copy
import json
import threading
import unittest
from unittest.mock import patch

import chapter_review
import memory_context
import memory_events
import memory_pages
import memory_wire
import review_provider
from evidence_paging import envelope_bytes
from input_integrity import InputBlocked
from knowledge_route import size
from review_render import render_bundle
from store import Conflict,Store,dumps
import sqlite3
from test_knowledge_events import covers,events,objects,prepare,relation_case


def snapshot(store,item,text='涼は星砂塔に行った。'):
    view=memory_context.relevant_view(store,item,text)
    index={}
    chosen,stats=memory_context.select([view],text,index=index)
    stats['lookup_instruction']=memory_events.GUIDE
    return dict(_book='b',_memory_catalog=memory_pages.pin(store,'b',[item]),
                _proof_index=index,machine_context_coverage=stats,machine_reviewed_context=chosen,
                max_lookup_calls=24,lookup_limit=60000)


class SharedProof(unittest.TestCase):
    def test_v3_round_trip_and_delivery_cost(self):
        store,item=prepare(*relation_case())
        self.addCleanup(store.db.close)
        snap=snapshot(store,item,'涼とミオ')
        source=snap['machine_reviewed_context']
        before=copy.deepcopy(source)
        delivery=chapter_review.public(snap)
        wire=delivery['machine_reviewed_context']
        self.assertEqual(wire['format'],memory_wire.FORMAT)
        self.assertLess(size(wire),size(source))
        self.assertEqual(memory_wire.restore(json.loads(dumps(wire))),before)
        self.assertEqual(before,source)
        self.assertEqual(size(wire),snap['machine_context_coverage']['included_bytes'])
        self.assertTrue(any(r.get('action') for r in snap['machine_context_coverage']['proof_queries']))
        # Compare the exact same set, including the extra directory and wrappers.
        previous=copy.deepcopy(snap)
        meta=previous['machine_context_coverage']
        for field in ['wire','unshared_bytes','event_lookup','ambiguous_top']:
            meta.pop(field)
        for card in meta['proof_queries']:
            for k in list(card):
                if k not in ('query','bytes','chapter','people'):card.pop(k)
        meta['included_bytes']=size(source)
        meta['lookup_instruction']='依 proof_queries 查證。'
        old=chapter_review.public(previous)
        self.assertLess(size(delivery),size(old))
        print('window',len(source),'groups, bytes:',size(source),size(wire),'public including guide:',size(old),size(delivery))
        views=[]
        for kind in ('markdown','json'):
            bundle=render_bundle(dict(snap,draft_chapters=[]),kind)
            views.append(bundle['semantic_hash'])
            payload='\n'.join(p['text'] for p in bundle['pages'])
            self.assertIn('shared_evidence.v1',payload)
            print(kind,'bytes including metadata',len(payload.encode()))
        self.assertEqual(*views)
        broken=copy.deepcopy(wire)
        broken['shared'].pop(next(iter(broken['shared'])))
        with self.assertRaises(InputBlocked):memory_wire.restore(broken)

    def test_same_spelling_does_not_merge_people_or_sources(self):
        store,item=prepare(*relation_case())
        self.addCleanup(store.db.close)
        data=snapshot(store,item,'涼とミオ')['machine_reviewed_context']
        other=copy.deepcopy(data[0])
        other.update(chapter=8,review_id='different')
        other['facts']['evidence'][0]['unit_id']='later'
        data.append(other)
        packed=memory_wire.compact(data)
        restored=memory_wire.restore(json.loads(dumps(packed)))
        self.assertEqual(data,restored)
        self.assertNotEqual(packed['groups'][0]['graph']['entities'][0],
                            packed['groups'][-1]['graph']['entities'][0])
        self.assertEqual(restored[-1]['facts']['evidence'][0]['unit_id'],'later')
        self.assertNotEqual(restored[0]['facts']['evidence'][0]['unit_id'],'later')


class EventPages(unittest.TestCase):
    def setUp(self):
        self.store,self.entry,_=events()
        self.addCleanup(self.store.db.close)
        self.snap=snapshot(self.store,self.entry)
        self.db=self.store.db
        self.db.execute('CREATE TABLE requests(id TEXT PRIMARY KEY,snapshot TEXT)')
        # Share the production source/search allowance rather than testing a
        # memory-only connection with no review_access table.
        self.db.row_factory=sqlite3.Row
        self.store.rows=Store.rows.__get__(self.store)
        chapter_review.setup(self.db)
        for rid in ('mcp','api','human','other'):
            self.register(rid,self.snap)
        mock=patch('book_pipeline.memory',return_value=[self.entry])
        self.current=mock.start()
        self.addCleanup(mock.stop)
        present=self.snap['machine_reviewed_context']+list(self.snap['_proof_index'].values())
        self.missing=[n for n in range(len(objects)) if not any(covers(p,'ur'+str(n)) for p in present)]
        self.assertTrue(self.missing)
        self.n=self.missing[-1]
        self.query='@event:涼|'+objects[self.n]+'|#1'

    def register(self,rid,snap):
        self.db.execute('INSERT INTO requests VALUES(?,?)',(rid,dumps(snap)))

    def read(self,q,offset=0,rid='mcp',record=True):
        return memory_pages.read(self.store,rid,self.snap,q,offset,record=record)

    def ready(self,rid='mcp'):
        memory_pages.require_complete(self.store,rid,self.snap)

    def selected(self,page):
        self.assertLessEqual(envelope_bytes(page),6144)
        cards=json.loads(page['json_text'])['events']
        self.assertEqual(len(cards),1)
        self.assertIn(objects[self.n],cards[0]['cue'])
        return cards[0]['query']

    def test_scoped_cursors_and_partial_directory(self):
        first=self.read('@event:涼')
        self.assertIsNotNone(first['next_offset'])
        self.ready()
        self.assertLessEqual(envelope_bytes(first),6144)
        cards=json.loads(first['json_text'])['events']
        end=first['next_offset']
        for invalid in [lambda:self.read('@event:涼',end,'other'),
                        lambda:self.read(self.query,end),
                        lambda:self.read('@event:涼',end+1)]:
            with self.assertRaises(InputBlocked):invalid()
        while end is not None:
            page=self.read('@event:涼',end)
            cards.extend(json.loads(page['json_text'])['events'])
            end=page['next_offset']
        self.assertEqual(len({c['query'] for c in cards}),18)
        for q in ['@event:涼|秘密','@event:涼||#2','@event:旁人|鉄鎖']:
            self.assertEqual(json.loads(self.read(q)['json_text'])['events'],[])
        with self.assertRaises(ValueError):self.read('@event:|鉄鎖')
        self.ready()

    def test_compare_name_with_mcp_and_api(self):
        offset=0
        with self.assertRaises(InputBlocked):
            while offset is not None:
                offset=self.read('涼',offset,'human')['next_offset']
        with self.assertRaises(InputBlocked):self.ready('human')
        # A planned page is not a receipt, even if its opaque identifier is known.
        first=self.read(self.query,record=False)
        handle=self.selected(first)
        with self.assertRaises(Conflict):self.read(handle)
        memory_pages.pending(self.store,'mcp','nonce',first)
        memory_pages.acknowledge(self.store,'mcp','nonce')
        with self.assertRaises(Conflict):self.read(handle,rid='api')
        parts=[]
        offset=0
        while offset is not None:
            page=self.read(handle,offset)
            parts.append(page['json_text'])
            offset=page['next_offset']
            if offset is not None:
                with self.assertRaises(InputBlocked):self.ready()
        self.ready()
        packet,=json.loads(''.join(parts))['matches']
        self.assertTrue(covers(packet,'ur'+str(self.n)))
        self.assertEqual([c['id'] for c in packet['facts']['claims'] if c['kind']=='event'],['event'+str(self.n)])
        self.assertGreater(len(parts),1)
        # Use the production Chat Completions loop with only the model stubbed.
        received=[]
        def access(kind,args):
            self.assertEqual(kind,'memory')
            return self.read(args['query'],args['offset'],'api',False)
        def deliver(pages):
            for p in pages:memory_pages.confirm(self.store,'api',self.snap,p)
        def api(*args,**kw):
            messages=args[2]['messages']
            value={'need_memory':dict(query=self.query,offset=0)}
            if len(messages)>1:
                page=json.loads(messages[-1]['content'].split('\n',1)[1])
                if page['query']==self.query:
                    value={'need_memory':dict(query=self.selected(page),offset=0)}
                else:
                    received.append(page['json_text'])
                    value=({'need_memory':dict(query=page['query'],offset=page['next_offset'])}
                           if page['next_offset'] is not None else {'overview':'讀完'})
            return {'choices':[{'message':{'content':dumps(value)}}]}
        with patch.object(review_provider,'api_call',side_effect=api):
            review_provider.review_api(dict(backend='chat',model='stub'),self.snap,access,
                                       lambda _:None,threading.Event(),deliver=deliver)
        self.ready('api')
        self.assertEqual(parts,received)
        results={r:memory_pages.usage(self.store,r) for r in ('human','mcp','api')}
        self.assertEqual(results['api'],results['mcp'])
        for rid,totals in results.items():
            ledger=self.store.rows("SELECT data FROM review_access WHERE kind='lookup_call' AND request=?",(rid,))
            self.assertEqual(len(ledger),totals['pages'])
            self.assertEqual(sum(json.loads(row['data'])['charged_chars'] for row in ledger),totals['lookup_chars'])
        self.assertLess(results['api']['window_bytes'],results['human']['window_bytes'])
        print('event query',objects[self.n],len(self.missing),'not listed',results)

    def test_unopened_directory_sources_still_have_disclosure_limits(self):
        import context_access
        snap=dict(self.snap,draft_chapters=[dict(chapter=1,units=[])],machine_reviewed_context=[])
        scope=dict(book='b',before=1,excluded=[])
        snap['_memory_catalog']=memory_pages.pin(self.store,'b',[self.entry],access=scope)
        with patch('context_access.scope',return_value=scope):
            context_access.check_snapshot(self.store,'b',snap)
            self.current.return_value=[]
            with self.assertRaises(Conflict):
                context_access.check_snapshot(self.store,'b',snap)
        with patch('context_access.scope',return_value=dict(scope,excluded=[0])):
            with self.assertRaises(Conflict):
                context_access.check_snapshot(self.store,'b',snap)

    def test_stale_delivery_cannot_issue_grant(self):
        page=self.read(self.query,record=False)
        handle=self.selected(page)
        with self.assertRaises(Conflict):
            memory_pages.confirm(self.store,'mcp',self.snap,dict(page,json_text='{}'))
        self.assertEqual(memory_pages.usage(self.store,'mcp')['pages'],0)
        with self.assertRaises(Conflict):
            self.read(handle)

    def test_revocation_and_budgets(self):
        handle=self.selected(self.read(self.query))
        p=self.read(handle)
        self.current.return_value=[]
        with self.assertRaises(Conflict):self.read(handle,p['next_offset'])
        with self.assertRaises(Conflict):self.ready()
        with self.assertRaises(Conflict):self.read(self.query,rid='other')
        self.current.return_value=[self.entry]
        with self.assertRaises(Conflict):
            memory_pages.read(self.store,'mcp',dict(self.snap,check_stage='audit'),self.query)
        for i,policy in enumerate([dict(lookup_limit=4),dict(max_lookup_calls=0),
                                   dict(_transport_limits=dict(memory_window_bytes=100))]):
            changed=dict(self.snap,**policy)
            self.register(str(i),changed)
            with self.assertRaises(InputBlocked):memory_pages.read(self.store,str(i),changed,self.query)
            self.assertEqual(memory_pages.usage(self.store,str(i))['pages'],0)
        self.assertEqual(memory_pages.usage(self.store,'mcp')['pages'],2)
        chapter_review.charge_lookup(self.store,'other',self.snap,self.snap['lookup_limit'])
        with self.assertRaises(InputBlocked):self.read(self.query,rid='other')
        self.assertEqual(memory_pages.usage(self.store,'other')['pages'],0)
