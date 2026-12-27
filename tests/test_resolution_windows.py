"""D02/D03. Fixtures are synthetic. Exercise the queue, transports and receipt boundary offline."""
import copy
import json
import unittest
from unittest.mock import patch

import book_pipeline as flow
import chapter_review as review
import check_fragments
import combined_review
import context_plan
import dispatch_state
import local_repair as spans
import machine_resolution as resolution
import output_adapter
import providers
import resolution_graph as graph
import resolution_queue as queue
import review_provider
import review_transport
import server
import test_independent_checks as fixture
from store import Conflict, dumps, uid


def decisions(packet, limit=None, reject=()):
    ctx = packet['resolution_context']
    selected = ctx['graph_items'][:limit]
    values = [dict(id=i['id'], target_version=i['target_version'],
                   verdict='rejected' if i['id'] in reject else 'approved',
                   reason='檢視本項指定的原文與反證',
                   citation_id=i['support_ids'][0]) for i in selected]
    return dict(decisions=values, remaining_ids=[i['id'] for i in ctx['graph_items'][len(selected):]])


class Locations(unittest.TestCase):
    def setUp(self):
        self.base = '𠮷🪷茂先生說：「茂先生？」茂先生點頭。'
        self.rule = dict(before='茂先生', instruction='只修改問句', occurrence=2)

    def test_second_of_three_and_out_of_order_disjoint_replacements(self):
        selected = spans.bind(self.base, [self.rule])
        ab = dict(before='茂先生', after='小茂', span_id=selected[0]['span_id'])
        final, edits = spans.apply(self.base, selected, [ab])
        self.assertEqual(final, '𠮷🪷茂先生說：「小茂？」茂先生點頭。')
        self.assertEqual(edits, [(8, 11, '小茂')])
        pair = spans.bind(self.base, [dict(self.rule, occurrence=n) for n in (1, 3)])
        final, _ = spans.apply(self.base, pair, [dict(ab, span_id=p['span_id']) for p in reversed(pair)])
        self.assertEqual(final, '𠮷🪷小茂說：「茂先生？」小茂點頭。')
        self.assertEqual(spans.locate('人人人', '人人', dict(occurrence=2)), (1, 3))

    def test_coordinates_overlap_format_and_forged_edits(self):
        for where in (None, {}, {'occurrence': True}, {'occurrence': 0}, {'occurrence': 4},
                      {'start_cp': 2}, {'start_cp': 2, 'end_cp': 5, 'occurrence': 2}):
            with self.subTest(where=where), self.assertRaises(Conflict):
                spans.locate(self.base, '茂先生', where)
        with self.assertRaises(Conflict):
            spans.ranges(self.base, [self.rule, self.rule])
        with self.assertRaises(Conflict):
            spans.locate('𠮷[[abc12345:0]]茂先生', 'abc12345')
        rules = spans.bind(self.base, [self.rule])
        change = dict(before=self.rule['before'], span_id=rules[0]['span_id'], after='小茂')
        for edit in (dict(change, occurrence=1), dict(change, span_id='wrong'), dict(change, after='小\n茂'),
                     dict(change, after='[[abcdef12:3]]小茂'), dict(before=change['before'], after='茂')):
            with self.assertRaises(ValueError):
                spans.apply(self.base, rules, [edit])
        with self.assertRaises(Conflict):
            spans.apply(self.base+'。', rules, [change])
        with self.assertRaises(Conflict):
            spans.validate(self.base, self.base.replace('茂先生', '小茂'), rules)

    def test_repair_review_schema_and_legacy_read(self):
        rules = spans.bind(self.base, [self.rule])
        snap = dict(task='repair_review', current_translation=self.base,
                    repair_spec=dict(contract='span_repair.v1', issues=rules), output_contract=spans.CONTRACT)
        shape = output_adapter.schema(snap)
        self.assertEqual(shape['required'], ['replacements'])
        self.assertNotIn('完整段落譯文', providers.prompt(snap))
        text = dumps(dict(replacements=[dict(before='茂先生', span_id=rules[0]['span_id'], after='小茂')]))
        expected = '𠮷🪷茂先生說：「小茂？」茂先生點頭。'
        for backend in ('chat', 'responses'):
            response = {'choices':[{'message':{'content':text}}]} if backend=='chat' else {'output':[{'content':[{'type':'output_text','text':text}]}]}
            with patch.object(providers,'api_call',return_value=response):
                payload = providers.translate_api(dict(backend=backend,model='fixture',output_mode='structured'),snap)
            self.assertEqual(spans.merge_review(snap,payload), expected)
        with self.assertRaises(ValueError):
            spans.merge_review(snap, expected)
        del snap['repair_spec']['contract']
        self.assertEqual(spans.merge_review(snap, expected), expected)

    def test_unique_source_required_for_automatic_choice(self):
        snap = dict(resolution_phase='judge', resolution_context=dict(unit_id='u', current_translation=self.base),
                    _sources={'u':dict(text='シゲさん、シゲさんですか、シゲさん。')})
        response = dict(decision='repair', reason='問的是第二位', spans=[self.rule],
                        evidence=dict(unit_id='u',quote='シゲさん'))
        with self.assertRaisesRegex(ValueError, '原文引句'):
            resolution.parse(snap,response)
        response['evidence']['quote']='シゲさんですか'
        self.assertEqual(resolution.parse(snap,response),response)


class Proofs(unittest.TestCase):
    check = fixture.Projection.check

    def setUp(self):
        fixture.Projection.setUp(self)
        self.row = dict(chapter=0, review=self.review)
        self.plan = graph.catalog(self.store, self.row, self.snap, self.data,
                                  flow.items(self.data['entity_graph']))
        self.ids = list(self.plan['context']['items'])

    def test_repeated_long_analysis_before_keeps_exact_candidate_position(self):
        u = review.units(self.snap)[self.keys[1]]
        u['editable_translation'] = '𠮷涼說，涼問，涼答。'
        value = fixture.graph_reply(self.keys)
        value.pop('counter_evidence')
        item = value['patches'][0]
        item.update(before='涼', after='小涼', occurrence=2)
        result = combined_review.parse(self.store, self.snap, value)
        candidate = result['candidates'][0]
        self.assertEqual(candidate['text'], '𠮷涼說，小涼問，涼答。')
        self.assertEqual(candidate['patch_positions'], [4])
        self.assertEqual(check_fragments.candidate_edits(u['editable_translation'],candidate['text'],candidate),
                         [(4,5,'小涼')])
        item.pop('occurrence')
        deferred = combined_review.parse(self.store,self.snap,value)
        self.assertFalse(deferred['candidates'])
        self.assertTrue(deferred['issues'][0]['needs_position'])
        self.assertIn('指定修正位置',deferred['issues'][0]['instruction'])

    def test_local_window_is_read_only_outside_one_target_and_no_later_reveal(self):
        snap = spans.read_window(self.audit, self.keys[0])
        self.assertEqual(list(review.units(snap)), [self.keys[0]])
        self.assertGreater(snap['max_lookup_calls'], 0)
        self.assertNotIn(self.keys[5], snap['_sources'])
        self.assertIn(self.keys[2], snap['window_scope']['lookup_ids'])
        rid = uid()
        self.store.db.execute('INSERT INTO requests(id,snapshot) VALUES(?,?)',(rid,dumps(snap)))
        self.assertEqual(review.lookup(self.store,rid,snap,self.keys[2])['source_text'],fixture.LINES[2])
        with self.assertRaises(ValueError):
            review.lookup(self.store,rid,snap,self.keys[5])
        self.assertNotIn(fixture.DRAFTS[2],dumps(review.public(snap)))

    def test_shared_proofs_deduplicated_and_no_foreign_prose_or_votes(self):
        p = graph.packet(self.plan,'audit',['entities:1','claims:c2','claims:open'])
        ctx = p['resolution_context']
        self.assertEqual(len(ctx['citations']), 2)
        self.assertEqual(set(p['_sources']), {self.keys[2],self.keys[4]})
        self.assertFalse(review.units(p))
        self.assertEqual(dispatch_state.targets(p,'unrelated'), set(p['_sources']))
        for config in ({}, {'input_presentation':'json'}, {'input_presentation':'markdown'}):
            snap = review_transport.prepare(p,config)
            text = dumps(review.public(snap)) if not config else dumps(review_transport.messages(snap,graph.CONTRACT))
            for forbidden in (fixture.LINES[1], fixture.LINES[5], fixture.DRAFTS[2], '提案者', '舊判定', '初譯模型臆測'):
                self.assertNotIn(forbidden,text)
            self.assertEqual(text.count(fixture.LINES[2]),1)
            self.assertIn(fixture.LINES[4],text)
        info = context_plan.build(p,self.config)
        self.assertFalse(info['scope']['target_unit_ids'])
        self.assertEqual(len(info['required_coverage']), 2)
        self.assertEqual(set(info['check_versions']), set(p['window_scope']['graph_ids']))
        with self.assertRaises(ValueError):
            review.lookup(self.store,uid(),p,self.keys[2])
        with self.assertRaises(ValueError):
            review.search(self.store,uid(),p,'門を')

    def test_wrong_stage_evidence_remaining_ids_and_target_version_cannot_pass(self):
        snap = graph.packet(self.plan,'audit',self.ids)
        one = decisions(snap,1)
        self.assertEqual(graph.parse(snap,one)['remaining_ids'], self.ids[1:])
        first = one['decisions'][0]
        other = decisions(graph.packet(self.plan,'recheck',self.ids),1)
        foreign = snap['resolution_context']['citations']
        ref = next(k for k,e in foreign.items() if e['unit_id']==self.keys[4])
        for bad in (dict(one,remaining_ids=[]), dict(one,remaining_ids=self.ids[1:][::-1]),
                    dict(one,decisions=[]),dict(one,decisions=[first, first]),
                    dict(one,decisions=[dict(first,citation_id=ref)]),
                    dict(one,edits=['oops']),other):
            with self.assertRaises(ValueError):
                graph.parse(snap,bad)
        data = copy.deepcopy(self.data)
        data['entity_graph']['entities'][0]['target']='別人'
        self.store.db.execute('UPDATE chapter_reviews SET data=? WHERE id=?',(dumps(data),self.review))
        with self.assertRaises(Conflict):
            review.parse(self.store,uid(),snap,dumps(one))

    def test_independent_splitting_and_dependency_gating(self):
        config = dict(self.config, output_reserve_tokens=512)
        batches = graph.windows(self.plan,config,'audit',self.ids)
        self.assertGreater(len(batches),1)
        self.assertCountEqual([key for batch in batches for key in batch], self.ids)
        self.assertIn('claims:c1',batches[0])
        self.plan['stages']=['audit','recheck']
        checks = {stage:graph.parse(p,decisions(p,reject=['claims:c1'] if stage=='audit' else []))['decisions']
                  for stage in self.plan['stages'] for p in [graph.packet(self.plan,stage,self.ids)]}
        final = queue.combine(self.plan,checks,{})
        votes = {d['id']:d for d in final['graph']}
        self.assertEqual(votes['entities:0']['verdict'],'uncertain')
        self.assertEqual(votes['entities:0']['blocked_by'],['claims:c1'])
        self.assertEqual(votes['entities:1']['verdict'],'approved')
        self.assertEqual(votes['claims:open']['verdict'],'uncertain')
        self.plan['context']['items']['entities:0']['value']['description']='字'*8000
        groups = graph.windows(self.plan,dict(config,max_source_chars=5000),'audit',self.ids)
        self.assertIn('entities:0',self.plan['blocked'])
        self.assertIn('entities:1',sum(groups,[]))

    def test_mandatory_counterquote_pages_must_be_delivered_without_gaps(self):
        key = self.keys[4]
        text = '反證'*1600
        raw = '不可讀的前言'+text+'不可讀的結尾'
        start = raw.index(text)
        # A unit of the exact size is unnecessary for this transport test. The
        # real source-basis and graph guards remain enabled on the request.
        self.plan['snapshot']['_sources'][key]['text'] = raw
        for q in self.plan['context']['citations'].values():
            if q['unit_id'] == key:
                q.update(start_cp=start,end_cp=start+len(text),quote=text)
        for cfg in (dict(input_presentation='markdown'),{}):
            snap = review_transport.prepare(graph.packet(self.plan,'audit',['claims:open']),cfg)
            rid = uid()
            self.store.db.execute('INSERT INTO requests(id,snapshot) VALUES(?,?)',(rid,dumps(snap)))
            if cfg:
                review_transport.deliver_initial(self.store,rid,snap)
            else:
                for n in range(len(review.pages(snap))):
                    review.page(self.store,rid,snap,n)
            value = dumps(decisions(snap))
            def submit():
                return review.parse(self.store,rid,snap,value,True)
            with self.assertRaisesRegex(ValueError,'完整交付'):
                submit()
            for invalid in (start-1,start+len(text)):
                with self.assertRaises(ValueError):
                    review.lookup(self.store,rid,snap,key,invalid)
            first = review.lookup(self.store,rid,snap,key,start)
            self.assertTrue(first['next_offset'])
            if cfg:
                with self.assertRaisesRegex(ValueError,'offset='+str(start)):
                    submit()
                review_transport.deliver_lookup(self.store,rid,snap,first)
            offset = first['next_offset']+1
            while offset is not None:
                page = review.lookup(self.store,rid,snap,key,offset)
                self.assertNotIn('不可讀', page['source_text'])
                if cfg:
                    review_transport.deliver_lookup(self.store,rid,snap,page)
                offset=page['next_offset']
            with self.assertRaisesRegex(ValueError,'offset='+str(first['next_offset'])):
                submit()
            bridge = review.lookup(self.store,rid,snap,key,first['next_offset'])
            if cfg:
                review_transport.deliver_lookup(self.store,rid,snap,bridge)
            self.assertEqual(len(submit()['decisions']),1)


class GraphWorkflow(unittest.TestCase):
    """Replace only inference, never the worker, delivery ledger, storage or apply."""
    initialize = fixture.Delivery.initialize
    initial = fixture.Delivery.initial

    def setUp(self):
        fixture.Delivery.setUp(self)
        self.profiles['workflow'] = dict(review_mode='machine')
        self.packets = []
        self.behavior = 'partial'

    def provider(self, base, route, payload, *args, **kwargs):
        p = json.loads(self.store.db.execute('SELECT snapshot FROM requests ORDER BY rowid DESC LIMIT 1').fetchone()[0])
        phase = p.get('resolution_phase')
        if not phase:
            if not p.get('check_stage'):
                val = fixture.graph_reply(self.keys)
                val['patches'] = []
            else:
                val = fixture.reply(p, uncertain=[i['id'] for i in p['check_items'] if i['kind']!='unit'])
            self.calls.append(p.get('check_stage','understand'))
        else:
            self.assertEqual(phase,'graph')
            stage = p['_verification_stage']
            self.assertEqual(payload['model'],'independent' if stage=='audit' else 'long')
            self.assertNotIn(fixture.LINES[5],dumps(payload))
            self.assertNotIn(fixture.DRAFTS[1],dumps(payload))
            self.packets.append((stage,p['window_scope']['graph_ids']))
            if self.behavior=='partial' and len(self.packets)==1:
                val = decisions(p,1)
                run = self.store.db.execute("SELECT id FROM book_pipelines WHERE state='running'").fetchone()[0]
                flow.action(self.store,run,'pause')
            elif self.behavior=='truncate' and len(self.packets)==1:
                return dict(choices=[dict(finish_reason='length',message={'content':'{"decisions":['})])
            elif self.behavior=='invalid' and len(self.packets)==1:
                val = decisions(p)
                val['decisions'][0]['target_version']='mismatch'
            else:
                val = decisions(p)
        return dict(choices=[dict(message=dict(content=dumps(val)))])

    def run_queue(self, run=None):
        with patch.object(server, 'translate_api', side_effect=self.initial), \
                patch.object(review_provider, 'api_call', side_effect=self.provider):
            run = run or flow.create(self.store, self.bid, self.profiles, [0])
            flow.launch(self.store, run, self.profiles, server.pipeline_execute)
            flow.RUNTIME[run]['thread'].join(20)
            self.assertFalse(flow.RUNTIME[run]['thread'].is_alive())
        return flow.snapshot(self.store,self.bid)[0]

    def test_pause_restart_only_remaining_and_dependency_aware_adoption(self):
        self.profiles['audit']['input_presentation']='markdown'
        self.profiles['understanding']['input_presentation']='json'
        first = self.run_queue()
        self.assertEqual(first['state'],'paused',first.get('error'))
        p = first['chapters'][0]['progress']['graph_resolution']
        self.assertEqual((p['counts'],p['batches']),({'audit':1,'recheck':0},1))
        ids = self.packets[0][1]
        self.assertGreater(len(ids),1)
        calls = self.calls[:]
        saved = self.store.db.execute("""SELECT receipt FROM requests WHERE
                       json_extract(snapshot,'$.resolution_phase')='graph'""").fetchone()
        progress = json.loads(saved[0])['graph_progress']
        self.assertEqual(progress['completed_ids'],ids[:1])
        self.assertEqual(progress['remaining_ids'],ids[1:])
        flow.recover(self.store)
        final = self.run_queue(first['id'])
        self.assertIn(final['state'],('completed','completed_with_warnings'),final.get('error'))
        self.assertEqual(calls,self.calls)
        self.assertEqual(self.packets,[('audit',ids),('audit',ids[1:]),('recheck',ids)])
        result = final['chapters'][0]['result']
        self.assertEqual(len(result['machine_reviewed_graph']['entities']),2)
        self.assertFalse(result['pending_units'])
        self.assertIn('claims:open',[i['id'] for i in result['pending_relationships']])
        detail = resolution.details(self.store,first['id'],0)[0]['graph_detail']
        self.assertEqual(len(detail['batches']),3)
        self.assertTrue(any(i['counter'] for i in detail['items']))
        import review_state
        item = next(i for i in review_state.projection(self.store,self.bid)['issues']
                    if i['origin'][-1]=='claims:open')
        self.assertEqual(item['reason'],'原主張仍是推測，未作為已確認關係')

    def test_only_verified_output_truncation_bisects(self):
        self.behavior='truncate'
        final = self.run_queue()
        self.assertEqual(final['chapters'][0]['stage'],'done',final.get('error'))
        self.assertEqual(len(self.packets),4,self.packets)
        a,b,c,d = self.packets
        self.assertEqual(a[1], b[1]+c[1])
        self.assertEqual(a[1], d[1])
        self.assertFalse(set(b[1]) & set(c[1]))

    def test_malformed_reply_is_not_resent_or_promoted(self):
        self.behavior='invalid'
        run = self.run_queue()
        self.assertEqual(len(self.packets),1)
        row = run['chapters'][0]
        if row['stage']=='done':
            self.assertFalse(row['result']['machine_reviewed_graph']['entities'])
            self.assertTrue(row['result']['pending_relationships'])
        else:
            self.assertEqual(row['stage'],'resolve')
            self.assertNotEqual(run['state'],'completed')

    def test_bad_seal_on_resume_blocks_publication_before_any_new_call(self):
        first = self.run_queue()
        self.assertEqual(first['state'],'paused',first.get('error'))
        with self.store.db:
            self.store.db.execute("""UPDATE requests SET receipt=json_set(receipt,'$.graph_progress.decision_hash','wrong')
                WHERE json_extract(snapshot,'$.resolution_phase')='graph'""")
        run = self.run_queue(first['id'])
        self.assertEqual(len(self.packets),1)
        self.assertEqual(run['chapters'][0]['state'],'needs_attention')
        self.assertIn('回執',run['chapters'][0]['error'])
        self.assertFalse(self.store.rows('SELECT * FROM pipeline_memory'))


    def test_unknown_outcome_blocks_automatic_redispatch(self):
        first = self.run_queue()
        self.assertEqual(first['state'],'paused', first.get('error'))
        with self.store.db:
            saved = self.store.db.execute('SELECT job FROM machine_resolution_steps').fetchone()
            rid = self.store.db.execute('SELECT id FROM requests WHERE job=?',(saved[0],)).fetchone()[0]
            self.store.db.execute('UPDATE requests SET receipt=NULL WHERE id=?',(rid,))
            self.store.db.execute('UPDATE machine_resolution_steps SET result=NULL WHERE job=?',(saved[0],))
            self.store.db.execute("INSERT INTO request_dispatches VALUES(?,?,'started',0,0)",(uid(),rid))
        resumed = self.run_queue(first['id'])
        self.assertEqual(len(self.packets),1)
        self.assertEqual(resumed['state'],'paused')
        self.assertIn('未知',resumed['error'])
        self.assertFalse(self.store.rows('SELECT * FROM pipeline_memory'))


class LocalWorkflow(unittest.TestCase):
    """Two disputed passages, one chosen edit, one deferred, plus independent graph votes."""
    initialize = fixture.Delivery.initialize
    run_queue = GraphWorkflow.run_queue
    original = '𠮷說：「涼先生，涼先生有帶鑰匙嗎？」涼先生點頭。'
    corrected = '𠮷說：「涼先生，小涼有帶鑰匙嗎？」涼先生點頭。'
    pending = '𠮷聽見：「涼先生？」涼先生搖頭，涼先生答道：「沒有。」'

    def configure(self):
        self.profiles['workflow'] = dict(review_mode='machine')
        self.phases = []
        self.packets = []
        self.behavior = 'full'
        self.pause_phase = None
        self.profiles['audit']['input_presentation'] = 'markdown'
        self.profiles['understanding']['input_presentation'] = 'json'

    def setUp(self):
        fixture.Delivery.setUp(self)
        self.configure()

    def initial(self, config, snap):
        self.calls.append('translate')
        n = self.keys.index(snap['unit_id'])
        return dumps(dict(text=[self.original,self.pending,*fixture.DRAFTS[2:]][n]))

    def provider(self, base, route, payload, *args, **kwargs):
        snap = json.loads(self.store.db.execute('SELECT snapshot FROM requests ORDER BY rowid DESC LIMIT 1').fetchone()[0])
        phase = snap.get('resolution_phase')
        if phase == 'graph':
            return GraphWorkflow.provider(self,base,route,payload,*args,**kwargs)
        if not phase:
            if not snap.get('check_stage'):
                self.calls.append('understand')
                value = fixture.graph_reply(self.keys)
                value['patches'] = [dict(unit_id=self.keys[0],before='涼先生',after='小涼',reason='暱稱',
                                        evidence=fixture.LINES[0])] if self.behavior=='ambiguous' else []
            else:
                self.calls.append(snap['check_stage'])
                value = fixture.reply(snap, rejected=['unit:'+k for k in self.keys[:2]],
                                      uncertain=[i['id'] for i in snap['check_items'] if i['kind']!='unit'])
        else:
            ctx = snap['resolution_context']
            key = ctx['unit_id']
            self.phases.append((phase,key,payload['model']))
            self.assertEqual(list(review.units(snap)),[key])
            self.assertNotIn(self.keys[5],snap['_sources'])
            self.assertNotIn(fixture.LINES[5],dumps(payload))
            evidence = dict(unit_id=key,quote=fixture.LINES[self.keys.index(key)])
            if phase=='judge':
                if key==self.keys[1]:
                    value = dict(decision='defer',reason='稱呼有歧義，需要核對說話人',evidence=evidence,spans=[])
                else:
                    value = dict(decision='repair',reason='只有問句中的第二次稱呼需要修改',evidence=evidence,
                                 spans=[dict(before='涼先生',occurrence=2,instruction='問句改用暱稱')])
            elif phase=='repair':
                span = ctx['spans'][0]
                self.assertNotIn('prior_checks',ctx)
                self.assertEqual(self.original[span['start_cp']:span['end_cp']],'涼先生')
                value = dict(replacements=[dict(before='涼先生',after='小涼',span_id=span['span_id'])])
            else:
                self.assertEqual(phase,'verify')
                self.assertEqual(ctx['proposed_translation'],self.corrected)
                value = dict(verdict='approved',reason='已核對問句',evidence=evidence)
                from test_machine_resolution import answer_issues
                answer_issues(snap['resolution_context'],value)
            if phase == self.pause_phase:
                self.pause_phase = None
                run = self.store.db.execute("SELECT id FROM book_pipelines WHERE state='running'").fetchone()[0]
                flow.action(self.store,run,'pause')
        return dict(choices=[dict(message=dict(content=dumps(value)))])

    def selected(self,key):
        return self.store.db.execute('SELECT text FROM revisions WHERE id=?',(self.store.unit(key)['selected'],)).fetchone()[0]

    def pending_item(self):
        import review_state
        return next(i for i in review_state.projection(self.store,self.bid)['issues']
                    if i['kind']=='translation' and i['unit_id']==self.keys[1])

    def test_paused_after_repair_does_not_reissue_or_expand_a_repeated_name(self):
        self.pause_phase='repair'
        part = self.run_queue()
        self.assertEqual(part['state'],'paused',part.get('error'))
        final = self.run_queue(part['id'])
        self.assertEqual(final['state'],'completed_with_warnings',final.get('error'))
        self.assertEqual(self.selected(self.keys[0]),self.corrected)
        self.assertEqual(self.selected(self.keys[1]),self.pending)
        self.assertEqual([(p, model) for p,k,model in self.phases if k == self.keys[0]],
                         [('judge','independent'),('repair','long'),('verify','independent'),('verify','long')])
        details = resolution.details(self.store,final['id'],0)
        edits = next(i for i in details if i['unit_id']==self.keys[0])['result']['edits']
        self.assertEqual(edits,[dict(start_cp=self.original.index('涼先生有'),end_cp=self.original.index('涼先生有')+3,
                                     before='涼先生',after='小涼')])
        self.assertEqual(self.pending_item()['state'],'warning')
        with self.store.db:
            self.store.db.execute("""UPDATE machine_resolution_attempts SET result=json_set(result,'$.edits[0].start_cp',1)
                WHERE run=? AND unit=?""",(final['id'],self.keys[0]))
        run=self.store.db.execute('SELECT * FROM book_pipelines WHERE id=?',(final['id'],)).fetchone()
        row=self.store.db.execute('SELECT * FROM pipeline_chapters WHERE run=?',(final['id'],)).fetchone()
        with self.assertRaisesRegex(Conflict,'指定位置'):
            resolution.results(self.store, run, row)

    def test_no_coordinate_never_guesses_or_retries_a_whole_chapter(self):
        self.behavior='ambiguous'
        run = self.run_queue()
        self.assertEqual(run['state'],'completed_with_warnings',run.get('error'))
        self.assertEqual(self.selected(self.keys[0]),self.original)
        self.assertEqual(self.calls.count('understand'),1)
        self.assertNotIn(self.keys[0],[key for _,key,_ in self.phases])
        self.assertIn(self.keys[1],[key for _,key,_ in self.phases])
        self.assertTrue(self.packets)
        outcome=run['chapters'][0]['result']['unit_outcomes'][self.keys[0]]
        self.assertEqual(outcome['reason'],'position_required')
        import review_state
        item=next(i for i in review_state.projection(self.store,self.bid)['issues'] if i['unit_id']==self.keys[0])
        self.assertIn('指定修正位置',item['reason'])
        f=next(f for f in review.list_results(self.store,self.bid)[0]['findings'] if f['unit']==self.keys[0])
        self.assertTrue(f['position_required'])
        with self.assertRaises(Conflict):
            review.revise_finding(self.store,self.bid,f['id'],dict(version=f['version'],action='accept'))
        review.revise_finding(self.store,self.bid,f['id'],dict(version=f['version'],action='accept',occurrence=2))
        fixed=review.repair_plan(self.store,self.bid,[f['id']])[self.keys[0]]['issues'][0]
        self.assertEqual(fixed['start_cp'],self.original.index('涼先生有'))

    def test_warning_can_be_addressed_by_manual_position_without_finalizing_unit(self):
        self.run_queue()
        item = self.pending_item()
        self.assertIn('稱呼有歧義，需要核對說話人', item['reason'])
        self.assertIn('區塊內第 1 段',item['reason'])
        import review_state
        historical='原文「いいえ」表示否定。候選把回答改成肯定，顛倒了原意。'
        self.assertEqual(item['id'],review_state.digest([self.bid,'translation-evidence-v1',item['unit_id'],
                                                         item['evidence'],'；'.join([historical,historical])]))
        u = self.store.unit(item['unit_id'])
        start = self.pending.index('涼先生搖頭')
        body = dict(basis=item['basis'],decision_version=item['decision_version'],before='涼先生',
                    config=dict(backend='chat',model='long'),start_cp=start,end_cp=start+3,
                    revision=u['selected'],unit_version=u['version'])
        with self.assertRaises(Conflict):
            server.local_issue_repair(self.bid,item['id'],dict(body,unit_version=u['version']+1))
        with self.assertRaises(Conflict):
            server.local_issue_repair(self.bid,item['id'],dict(body,start_cp=start+1,end_cp=start+4))
        with patch.object(server.threading,'Thread') as thread:
            job = server.local_issue_repair(self.bid,item['id'],body)
            args = thread.call_args.kwargs['args']
        with patch.object(server,'translate_api',return_value='三原涼') as provider:
            server.worker(*args)
        self.assertEqual(provider.call_count,1)
        res = server.local_repair_result(job['id'])
        self.assertEqual(res['state'],'completed',res['error'])
        self.assertEqual(res['candidate']['text'],self.pending.replace('涼先生搖頭','三原涼搖頭'))
        result = server.apply_local_repair(job['id'],dict(version=u['version']))
        self.assertFalse(result['whole_unit_finalized'])
        self.assertEqual(self.selected(u['id']),res['candidate']['text'])
        with self.assertRaises(Conflict):
            server.apply_local_repair(job['id'],dict(version=u['version']))
