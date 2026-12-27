"""D01. The model may decide on the issued version only, with its own primary evidence."""
import copy
import io
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'core'))
import test_book_pipeline as fixtures
from test_core import make_epub
import analysis_planning
import book_pipeline as flow
import chapter_review
import check_evidence
import check_projection
import check_targets
import combined_review
import context_plan
import finalization
import machine_resolution
import review_provider
import review_state
import review_transport
import scene_evidence
import server
import stage_windows
from input_integrity import InputBlocked
from reuse_evidence import fingerprint
from store import Conflict, Store, dumps, uid

LINES = ['「涼、鍵を持っている？」', '「いいえ」と三原涼が答えた。', '「私は門の番だ」と田中涼が言った。',
         '鐘が二度鳴った。', '門を守るのは田中涼ではなく、別人だった。', '翌朝、真の名はリオだと明かした。']
DRAFTS = ['「涼，你有帶鑰匙嗎？」', '「沒有。」三原涼回答。', '「我是守門人。」田中涼說。',
          '鐘響了兩次。', '守門人另有其人，並非田中涼。', '隔天早上，才揭露本名是里歐。']


def source(lines=LINES):
    raw = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(make_epub('ja'))) as z, zipfile.ZipFile(raw, 'w') as target:
        for info in z.infolist():
            payload = z.read(info.filename)
            if info.filename == 'OEBPS/chapter.xhtml':
                payload = ('<html xmlns="http://www.w3.org/1999/xhtml"><head><title>鍵と門</title></head><body>'
                           + ''.join('<p>'+t+'</p>' for t in lines) + '</body></html>').encode()
            target.writestr(info, payload)
    return raw.getvalue()


def graph_reply(keys):
    def location(n):
        return dict(unit_id=keys[n], quote=LINES[n])
    def proof(n):
        return dict(location(n), id='ev'+str(n), start_cp=0, end_cp=len(LINES[n]))
    def claim(n, name):
        return dict(id='c'+str(n), kind='identity', subject='e'+str(n), object=name,
                    statement='名字是'+name, certainty='explicit', evidence_refs=['ev'+str(n)])
    def person(n, name):
        return dict(id='e'+str(n), kind='person', canonical_source=name, target=name,
                    description='名為'+name+'的角色', evidence=location(n), claim_refs=['c'+str(n)])
    other = dict(id='open', kind='event', subject='e2', object='門', statement='是否是守門人',
                 certainty='hypothesis', evidence_refs=['ev2'])
    return dict(contract_version='entity-relations-v3', outline='', chapters=[{'chapter': 0, 'summary': ''}],
                entities=[person(1, '三原涼'), person(2, '田中涼')], aliases=[], relations=[],
                uncertainties=[], evidence=[proof(n) for n in (1, 2, 4)],
                claims=[claim(1, '三原涼'), claim(2, '田中涼'), other], summary_sentences=[],
                patches=[dict(unit_id=keys[1], before='沒有。', after='有。', reason='提案者結論僅供長篇',
                              evidence='いいえ')], counter_evidence=[
                    dict(claim_id='open', evidence_refs=['ev4'], reason='提案者的反證解讀不應轉述')])


def reply(packet, rejected=(), uncertain=()):
    by_id = chapter_review.units(packet)
    decisions = []
    for item in packet['check_items']:
        key = item['id']
        if item['kind'] == 'unit':
            u = by_id[item['unit_id']]
            proof = dict(unit_id=item['unit_id'], quote=u['source_text'][:25])
        else:
            proof = item['value']['evidence']
        decision = ('rejected' if key in rejected else 'uncertain' if key in uncertain else 'approved')
        decisions.append(dict(id=key, verdict=decision, target_version=item['target_version'],
                              reason='原文「いいえ」表示否定。候選把回答改成肯定，顛倒了原意。' if decision != 'approved' else '已核對指定版本',
                              evidence=proof))
    return dict(decisions=decisions)


def verified(packet, **kwargs):
    answer = flow.parse_check(packet, reply(packet, **kwargs))
    for d in answer['decisions']:
        check_targets.stamp(packet, d, chapter_review.units(packet), {i['id']: i for i in packet['check_items']})
    return answer


def record(store, book, snap, data):
    review = uid()
    store.db.execute('INSERT INTO chapter_reviews VALUES(?,?,?,?,?,?,?)',
                     (review, book, None, dumps(snap), dumps(data), None, time.time()))
    return review


class Projection(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        s = self.store = Store(temp.name)
        self.addCleanup(s.db.close)
        flow.recover(s)
        self.bid = s.import_book(source(), 'ja', 'source')
        keys = self.keys = [r['id'] for r in s.units(self.bid, 0)['items']]
        self.assertEqual(len(keys), len(LINES))
        for k, t in zip(keys, DRAFTS):
            s.edit(k, t, 0)
        s.db.execute("UPDATE units SET locked=0 WHERE book=?", (self.bid,))
        self.config = dict(backend='chat', model='offline', max_source_chars=80000)
        self.snap = snap = analysis_planning.prepare(s, self.bid, [0], self.config)
        raw, counter = scene_evidence.extract(graph_reply(keys))
        data = self.data = combined_review.parse(s, snap, raw)
        scene_evidence.attach(data, counter)
        scene_evidence.finalize(snap, data)
        scene_evidence.pending(data)
        snap['prior_examples'] = {'items': []}
        snap['draft_chapters'][0]['units'][1]['draft_signals'] = {'doubts': ['初譯模型臆測'], 'names': []}
        self.review = record(s, self.bid, snap, data)
        self.audit = self.check()

    def check(self, stage='audit', audit=None):
        # Exercise the renderer's exclusion list without persisting a forged
        # reading boundary in the review used by the dispatch tests.
        import check_windows
        build = check_windows.build
        def with_sentinel(store, review, snap, *args):
            snap['machine_reviewed_context'] = [{'chapter': -1, 'danger': '舊判定不能直接餵給審核'}]
            return build(store, review, snap, *args)
        with patch.object(check_windows, 'build', with_sentinel):
            return flow.check_snapshot(self.store, self.review, stage, audit, for_windows=True)

    def scoped(self, packet, *ids):
        return stage_windows.scope(packet, [i for i in packet['check_items'] if i['id'] in ids])

    def test_distinct_current_proposal_and_recheck_only_at_every_wire(self):
        key = self.keys[1]
        audit = self.scoped(self.audit, 'unit:'+key)
        current = chapter_review.public(audit)['draft_chapters'][0]['units'][0]
        self.assertEqual(check_projection.current(current), DRAFTS[1])
        self.assertNotIn('editable_translation',current)
        self.assertEqual(current['changes'], [dict(current_cp=[1, 4], target_cp=[1, 3], before='沒有。')])
        for prev, kind, target in ((None, 'candidate', '「有。」'), (verified(self.audit), 'candidate', '「有。」'),
                (verified(self.audit, rejected=['unit:'+key]), 'retained', '「沒有。」'),
                (verified(self.audit, uncertain=['unit:'+key]), 'retained', '「沒有。」')):
            packet = self.scoped(self.check('recheck', prev), 'unit:'+key)
            visible = chapter_review.public(packet)
            row = chapter_review.units(visible)[key]
            self.assertTrue(row['proposed_translation'].startswith(target))
            self.assertEqual(visible['check_items'][0]['target_kind'], kind)
            self.assertNotIn('editable_translation', row)
            self.assertNotIn('translation', row)
            self.assertEqual('prior_objection' in visible['check_items'][0], kind == 'retained')
            for mode in (None, 'markdown', 'json'):
                if mode:
                    rendered = review_transport.prepare(packet, dict(input_presentation=mode))
                    wire = ''.join(p['text'] for p in rendered['_render']['pages'])
                else:
                    wire = dumps(visible)
                self.assertIn(target, wire)
                self.assertNotIn('「沒有。」' if kind == 'candidate' else '「有。」', wire)
                self.assertNotIn('提案者', wire)
                self.assertNotIn('初譯模型臆測', wire)
                self.assertNotIn('舊判定不能直接餵給審核', wire)
                self.assertNotIn('prior_examples', wire)
            plan = context_plan.build(packet, self.config)
            self.assertEqual(plan['targets'][0]['candidate_ref'], packet['check_items'][0]['target_version'])
        for secret in ('提案者', '初譯模型臆測', '舊判定不能直接餵給審核', 'certainty', 'summary_sentences'):
            self.assertNotIn(secret, dumps(chapter_review.public(self.audit)))

    def test_same_name_speaker_turns_and_cross_window_contradiction(self):
        a, b, c, d, e, late = self.keys
        for stage in ('audit', 'recheck'):
            full = self.check(stage)
            packet = self.scoped(full, 'unit:'+b)
            self.assertEqual(chapter_review.units(packet)[b]['boundary'], dict(previous=a, next=c))
            self.assertEqual([r['unit_id'] for ch in packet['readonly_context'] for r in ch['units']], [a, c])
            self.assertNotIn(e, packet['_scene_read'])
            p = self.scoped(full, 'entities:0')
            q = self.scoped(full, 'entities:1')
            self.assertIn('三原涼', dumps(chapter_review.public(p)))
            self.assertNotIn('田中涼', dumps(chapter_review.public(p)))
            self.assertNotIn('三原涼', dumps(chapter_review.public(q)))
            self.assertIn('田中涼', dumps(chapter_review.public(q)))
            bad = reply(p)
            bad['decisions'][0]['evidence'] = dict(unit_id=c, quote=LINES[2])
            self.assertRaisesRegex(ValueError, '該項', flow.parse_check, p, bad)
            packets = stage_windows.plan(full, dict(self.config, output_reserve_tokens=240))
            self.assertGreater(len(packets), 2)
            seen = {}
            for window in packets:
                if late not in chapter_review.units(window):
                    self.assertNotIn(LINES[-1], dumps(chapter_review.public(window)))
                    self.assertNotIn(late, window['_scene_read'])
                for item in window['check_items']:
                    self.assertNotIn(item['id'], seen)
                    seen[item['id']] = (item['target_version'], list(check_evidence.rows(window, item)))
            self.assertEqual(seen, {i['id']: (i['target_version'], list(check_evidence.rows(full, i)))
                                    for i in full['check_items']})
            for key in ('unit:'+c, 'claims:open'):
                self.assertIn(LINES[4], [ev['quote'] for ev in seen[key][1]])
            # An item linked only to a position in a discarded intermediate window.
            self.data.pop('counter_evidence', None)
            self.data['scene_evidence'][-1]['node'] = 2
            self.review = record(self.store, self.bid, self.snap, self.data)

    def test_missing_required_pages_and_wrong_version_or_unsupported_writes_are_refused(self):
        key = self.keys[2]
        snap = self.scoped(self.audit, 'unit:'+key, 'claims:open')
        packet = review_transport.prepare(snap, dict(input_presentation='markdown'))
        rid = 'bounded'
        self.store.db.execute("INSERT INTO requests(id,snapshot) VALUES(?,?)", (rid, dumps(packet)))
        pages = len(packet['_render']['pages'])
        self.assertGreater(pages, 1)
        for n in range(pages-1):
            review_transport.page(self.store, rid, packet, n)
        self.assertRaisesRegex(ValueError, '讀完', chapter_review.parse, self.store, rid, packet, dumps(reply(packet)), True)
        review_transport.page(self.store, rid, packet, pages-1)
        self.assertEqual(chapter_review.parse(self.store, rid, packet, dumps(reply(packet)), True), reply(packet))
        for extra in (dict(text='嘗試直接覆寫'), dict(target_version='old'), dict(needed_source_ids=[key])):
            bad = reply(packet)
            bad['decisions'][0].update(extra)
            self.assertRaises(ValueError, flow.parse_check, packet, bad)
        bad = reply(packet)
        bad['decisions'][0]['evidence']['start_cp'] = 2
        self.assertRaises(ValueError, flow.parse_check, packet, bad)
        bad = reply(packet, uncertain=['unit:'+key])
        bad['decisions'][0]['needed_source_ids'] = [self.keys[4]]
        self.assertEqual(flow.parse_check(packet, bad), bad)
        bad['decisions'][0]['needed_source_ids'] = [self.keys[5]]
        self.assertRaises(ValueError, flow.parse_check, packet, bad)
        original = reply(packet)
        another = self.scoped(self.check('recheck'), 'unit:'+key, 'claims:open')
        self.assertRaisesRegex(ValueError, '版本', flow.parse_check, another, original)
        self.assertRaises(InputBlocked, stage_windows.plan, snap, dict(self.config, max_source_chars=100))

    def test_local_retry_reads_verified_opposition_but_cannot_recheck_settled_speaker_or_reveal(self):
        a, b, c, d, e, late = self.keys
        s = self.store
        s.db.execute("INSERT INTO pipeline_chapters(run,chapter,stage,state,review) VALUES('old',0,'done','completed',?)",
                     (self.review,))
        for key in (a, b, d, e, late):
            review_state.verify_unit(s, key, {'basis': review_state.projection(s, self.bid)['_unit_basis'][key]})
        settled = finalization.evidence(s, self.bid, 0)
        snap = analysis_planning.prepare(s, self.bid, [0], self.config, settled)
        self.assertNotIn(e, snap['_scene_read'])
        self.review = record(s, self.bid, snap, dict(candidates=[], entity_graph=dict(entities=[], aliases=[], relations=[])))
        for stage in ('audit', 'recheck'):
            packet = self.check(stage)
            self.assertEqual([i['id'] for i in packet['check_items']], ['unit:'+c])
            self.assertEqual(packet['_scene_read'], [b, c, d, e])
            self.assertTrue(any(p['counter'] for p in packet['proofs'].values()))
            self.assertNotIn('提案者', dumps(chapter_review.public(packet)))
            self.assertNotIn(DRAFTS[4], dumps(chapter_review.public(packet)))
            s.db.execute("INSERT INTO requests(id,snapshot) VALUES(?,?)", (stage, dumps(packet)))
            self.assertEqual(chapter_review.lookup(s, stage, packet, e)['source_text'], LINES[4])
            self.assertRaises(ValueError, chapter_review.lookup, s, stage, packet, late)
            self.assertFalse(chapter_review.search(s, stage, packet, '真の名')['hits'])
            forged = reply(packet)
            forged['decisions'][0]['id'] = 'unit:'+e
            self.assertRaises(ValueError, flow.parse_check, packet, forged)
        self.assertEqual(finalization.evidence(s, self.bid, 0), settled)
        # Explicit selections can never be expanded by a historical trace.
        selected = analysis_planning.prepare(s, self.bid, [0], dict(self.config, _only_units=[c]))
        self.review = record(s, self.bid, selected, dict(candidates=[], entity_graph=dict(entities=[], aliases=[], relations=[])))
        narrow = self.check()
        self.assertEqual(narrow['_scene_read'], [c])
        self.assertFalse(narrow['proofs'])
        self.assertRaises(ValueError, chapter_review.lookup, s, 'limited', narrow, e)
        review_transport.prepare(narrow, dict(input_presentation='markdown'))

    def test_candidate_swap_after_dispatch_or_during_pause_cannot_reuse(self):
        s = self.store
        received = verified(self.audit)
        args = s, 'run', 0, 'audit', self.review
        pid = stage_windows.create(*args, self.audit, self.config)
        self.assertEqual(stage_windows.create(*args, self.audit, self.config), pid)
        self.data['candidates'][0]['text'] = '改為另一份候選。'
        s.db.execute("UPDATE chapter_reviews SET data=? WHERE id=?", (dumps(self.data), self.review))
        self.assertRaises(Conflict, chapter_review.verify, s, self.audit)
        self.assertRaisesRegex(Conflict, '版本', self.check, 'recheck', received)
        new = self.check()
        self.assertRaises(Conflict, stage_windows.create, *args, new, self.config)
        self.assertRaisesRegex(ValueError, '版本', flow.parse_check, new, reply(self.audit))
        self.assertEqual(s.db.execute("SELECT count(*) FROM pipeline_checks").fetchone()[0], 0)

    def test_changed_graph_ordinals_cannot_borrow_an_old_verdict(self):
        verdicts = verified(self.audit)
        self.data['entity_graph']['entities'].reverse()
        changed = flow.items(self.data['entity_graph'])
        qualified = check_targets.graph_verdicts(changed, verdicts, 'audit')
        self.assertNotIn('entities:0', qualified)
        self.assertNotIn('entities:1', qualified)
        self.assertEqual(qualified['claims:c1'], 'approved')


class Delivery(unittest.TestCase):
    """Run the actual queue and wire serializer, replacing only the model boundary."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.initialize(tmp.name)

    def initialize(self, directory):
        self.store = Store(directory)
        self.addCleanup(self.store.db.close)
        self.addCleanup(setattr, server, 'store', server.store)
        server.store = self.store
        flow.recover(self.store)
        self.bid = self.store.import_book(source(), 'ja', 'source')
        self.keys = [r['id'] for r in self.store.units(self.bid, 0)['items']]
        self.profiles = {role: dict(backend='chat', model=model, base_url='http://127.0.0.1:1234/v1', local_only=True)
                         for role, model in (('translation','initial'),('understanding','long'),('audit','independent'))}
        self.calls = []
        self.sent = {}
        self.reject = True

    def initial(self, config, snap):
        self.calls.append('translate')
        return dumps({'text': DRAFTS[self.keys.index(snap['unit_id'])]})

    def provider(self, base, route, payload, *args, **kwargs):
        packet = json.loads(self.store.db.execute("SELECT snapshot FROM requests ORDER BY rowid DESC LIMIT 1").fetchone()[0])
        stage = packet.get('check_stage', 'understand')
        self.assertEqual(payload['model'], 'independent' if stage == 'audit' else 'long')
        self.calls.append(stage)
        self.sent.setdefault(stage, []).append(payload)
        if stage == 'understand':
            value = graph_reply(self.keys)
        else:
            self.assertNotIn('提案者', dumps(payload))
            self.assertNotIn('certainty', dumps(payload))
            value = reply(packet, rejected=['unit:'+self.keys[1]] if stage == 'audit' and self.reject else [])
        return {'choices':[{'message':{'content':dumps(value)}}]}

    def execute(self, policy=None, dispatch=server.pipeline_execute):
        self.profiles['workflow'] = policy or {}
        self.calls.clear()
        with patch.object(server, 'translate_api', side_effect=self.initial), \
                patch.object(review_provider, 'api_call', side_effect=self.provider):
            run = flow.create(self.store, self.bid, self.profiles, [0])
            flow.launch(self.store, run, self.profiles, dispatch)
            flow.RUNTIME[run]['thread'].join(15)
            self.assertFalse(flow.RUNTIME[run]['thread'].is_alive())
        return flow.snapshot(self.store, self.bid)[0]

    def selected(self):
        return self.store.db.execute('SELECT text FROM revisions WHERE id=?',
                     (self.store.unit(self.keys[1])['selected'],)).fetchone()[0]

    def test_rendered_pipeline_rejection_is_not_reversed_by_a_positive_recheck(self):
        for role, mode in (('audit', 'markdown'), ('understanding', 'json')):
            self.profiles[role]['input_presentation'] = mode
        result = self.execute()
        self.assertEqual(result['state'], 'completed_with_issues', result.get('error'))
        self.assertIn('「有。」', dumps(self.sent['audit']))
        self.assertNotIn('「有。」', dumps(self.sent['recheck']))
        self.assertIn('原文「いいえ」表示否定。候選把回答改成肯定，顛倒了原意。', dumps(self.sent['recheck']))
        self.assertEqual(self.selected(), DRAFTS[1])
        detail = server.pipeline_detail(self.bid, result['id'], 0)
        key = 'unit:'+self.keys[1]
        a, r = [next(i for i in detail[stage]['decisions'] if i['id']==key) for stage in ('audit','recheck')]
        self.assertEqual((a['verdict'], r['verdict']), ('rejected', 'approved'))
        self.assertNotEqual(a['target_hash'], r['target_hash'])
        self.assertEqual(a['comparison']['after'], '「有。」三原涼回答。')
        self.assertEqual(r['comparison']['target_kind'], 'retained')
        self.assertEqual(r['comparison']['before'], r['comparison']['after'])
        self.assertEqual(r['comparison']['prior_objection']['reason'], a['reason'])
        self.assertEqual(detail['progress']['not_passed'], 1)
        self.assertEqual(detail['result']['pending_units'], [self.keys[1]])
        self.assertNotIn('open', [c['id'] for c in detail['result']['machine_reviewed_graph']['claims']])
        self.assertTrue(detail['result']['pending_relationships'])

    def test_no_prior_audit_means_no_invented_report_and_later_only_add_missing_check(self):
        self.reject = False
        result = self.execute(dict(audit=False, recheck=True))
        self.assertNotIn('audit', self.calls)
        self.assertNotIn('prior_objection', dumps(self.sent['recheck']))
        self.assertIn('「有。」', self.selected())
        self.assertEqual(server.pipeline_detail(self.bid, result['id'], 0)['enabled_checks'], dict(audit=False, recheck=True))
        after = self.execute()
        self.assertEqual(self.calls, ['audit', 'audit'], after.get('error'))
        # The late disclosure needs its own packet. Each obligation is sent once.
        batches = [[i['id'] for i in json.loads(row[0])['check_items']]
                   for row in self.store.db.execute('''SELECT r.snapshot FROM pipeline_checks c JOIN requests r
                       ON c.request=r.id WHERE c.run=? AND c.stage='audit' ORDER BY c.created''', (after['id'],))]
        self.assertEqual(batches[1], ['unit:'+self.keys[-1]])
        self.assertTrue(set(batches[0]).isdisjoint(batches[1]))
        self.assertEqual({i[5:] for batch in batches for i in batch if i.startswith('unit:')}, set(self.keys))
        old = server.pipeline_detail(self.bid, after['id'], 0)['recheck']['decisions']
        self.assertTrue(all(d['comparison']['carried'] for d in old))
        self.assertTrue(any(d['comparison'].get('changed') for d in old))
        self.execute()
        self.assertFalse(self.calls)

    def test_no_checks_never_produce_machine_verified_examples_or_published_facts(self):
        result = self.execute(dict(audit=False, recheck=False, review_mode='machine'))
        self.assertEqual(self.calls, ['translate']*len(LINES)+['understand'])
        self.assertIn('「有。」', self.selected())
        chapter = result['chapters'][0]
        self.assertEqual(chapter['progress']['check_count'], 0)
        self.assertFalse(any(chapter['result']['machine_reviewed_graph'].values()))
        records = [json.loads(row[0]) for row in self.store.db.execute('SELECT data FROM machine_unit_evidence')]
        self.assertEqual(len(records),len(LINES))
        self.assertTrue(all(r['completion_basis']=='unchecked_by_policy' and not r['requirements'] for r in records))
        self.assertFalse(machine_resolution.evidence(self.store, self.bid, 0, dict(audit=True, recheck=False)))
        self.assertEqual(self.store.db.execute('SELECT count(*) FROM pipeline_checks').fetchone()[0], 0)

    def test_withdrawn_candidate_cannot_be_adopted_after_both_votes_or_by_future_reuse(self):
        self.reject = False
        with patch.object(flow, 'apply_result', side_effect=ValueError('stop before adoption')):
            result = self.execute()
        self.assertEqual(result['state'], 'paused')
        key = self.keys[1]
        run = dict(self.store.db.execute('SELECT * FROM book_pipelines WHERE id=?', (result['id'],)).fetchone())
        row = dict(self.store.db.execute('SELECT * FROM pipeline_chapters WHERE run=?', (run['id'],)).fetchone())
        self.assertTrue(row['audit'] and row['recheck'])
        import review_reuse
        other = dict(run, id='new-run')
        prepared = review_reuse.prepare(self.store, other, 0)
        self.assertIn('pending_candidate', prepared[key])
        fid = self.store.db.execute('SELECT id FROM review_findings WHERE unit=? AND candidate IS NOT NULL', (key,)).fetchone()[0]
        chapter_review.revise_finding(self.store, self.bid, fid, {'action':'reject', 'version':0})
        self.assertRaises(Conflict, review_reuse.apply_prepared, self.store, prepared)
        self.assertNotIn(key, review_reuse.prepare(self.store, other, 0))
        checked = flow.check_snapshot(self.store, row['review'], 'recheck', json.loads(row['audit']))
        self.assertEqual(chapter_review.units(checked)[key]['proposed_translation'], DRAFTS[1])
        flow.apply_result(self.store, run, row)
        self.assertEqual(self.selected(), DRAFTS[1])

    def test_new_adverse_vote_beats_historical_machine_approval(self):
        self.reject = False
        result = self.execute()
        key = self.keys[0]  # No proposal for this unit.
        run = dict(self.store.db.execute('SELECT * FROM book_pipelines WHERE id=?', (result['id'],)).fetchone())
        row = dict(self.store.db.execute('SELECT * FROM pipeline_chapters WHERE run=?', (run['id'],)).fetchone())
        snapshot, data = [json.loads(s) for s in self.store.db.execute(
            'SELECT snapshot,data FROM chapter_reviews WHERE id=?',(row['review'],)).fetchone()]
        audit = json.loads(row['audit'])
        next(d for d in audit['decisions'] if d['id']=='unit:'+key)['verdict']='rejected'
        row['audit'] = dumps(audit)
        with self.store.db:
            machine_resolution.record(self.store, run, row, key, {'changed':False})
        prior = machine_resolution.evidence(self.store, self.bid, 0, {})
        self.assertIn(key, prior)
        for carried in ({}, prior):
            snapshot['_machine_evidence'] = carried
            outcome, _ = flow.unit_outcome(self.store, run, row, snapshot, data, key)
            self.assertFalse(outcome['can_apply'])
            self.assertEqual(outcome['reason'], 'unresolved_findings')

    def test_finalized_targets_stay_out_of_both_passes_after_pause(self):
        key = self.keys[1]
        def dispatch(run, row, profiles):
            result = server.pipeline_execute(run, row, profiles)
            if row['stage'] == 'understand':
                flow.action(self.store, run['id'], 'pause')
            return result
        paused = self.execute(dispatch=dispatch)
        self.assertEqual(paused['state'], 'paused', paused.get('error'))
        review_state.verify_unit(self.store, key, {'basis': review_state.projection(self.store, self.bid)['_unit_basis'][key]})
        self.calls.clear()
        with patch.object(review_provider, 'api_call', side_effect=self.provider):
            flow.launch(self.store, paused['id'], self.profiles, server.pipeline_execute)
            flow.RUNTIME[paused['id']]['thread'].join(15)
        after = flow.snapshot(self.store, self.bid)[0]
        self.assertIn(after['state'], ('completed', 'completed_with_issues'), after.get('error'))
        self.assertNotIn('understand', self.calls)
        self.assertIn('audit', self.calls)
        self.assertIn('recheck', self.calls)
        for row in self.store.db.execute('SELECT data FROM pipeline_checks'):
            self.assertNotIn('unit:'+key, [d['id'] for d in json.loads(row[0])['decisions']])
        self.assertEqual(self.selected(), DRAFTS[1])
        self.assertEqual(finalization.status(self.store, self.store.unit(key))['state'], 'finalized')


class Slices(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = s = Store(temp.name)
        self.addCleanup(s.db.close)
        flow.recover(s)
        self.parts = [f'第{n}節。'+('静かな森を歩いた。'*19) for n in range(28)]
        self.parts[19] = '翌朝、真の名は秘密だと知った。' + self.parts[19]
        self.text = ''.join(self.parts)
        self.bid = s.import_book(source([self.text]), 'ja', 'source')
        self.key = key = s.units(self.bid, 0)['items'][0]['id']
        s.edit(key, self.text, 0)
        s.db.execute("UPDATE units SET locked=0 WHERE id=?", (key,))
        self.config = dict(backend='chat',model='offline',max_source_chars=7200)
        snap = analysis_planning.prepare(s, self.bid, [0], self.config)
        offsets = [sum(map(len,self.parts[:n])) for n in range(len(self.parts)+1)]
        self.break_at = offsets[19]
        spans = [{k:[a,b] for k in ('source_cp','draft_cp','editable_cp')} for a,b in zip(offsets,offsets[1:])]
        snap['_sources'][key]['part_alignment'] = {'spans':spans}
        snap.pop('_scene_index')
        self.base = snap

    def prepare(self, old='第11節。', new='第十一節。'):
        self.target = self.text.replace(old,new)
        proposal = dict(unit_id=self.key,text=self.target,finding=dict(patches=[dict(before=old,after=new)]))
        data = dict(candidates=[proposal],entity_graph=dict(entities=[],aliases=[],relations=[]))
        self.review = record(self.store, self.bid, self.base, data)
        return flow.check_snapshot(self.store,self.review,'audit',for_windows=True)

    def test_checked_alignment_fragments_cannot_lend_each_other_versions(self):
        snap = self.prepare()
        full = stage_windows.plan(snap, dict(self.config,max_source_chars=100000))
        self.assertEqual(len(full),2)
        self.assertNotIn('秘密',dumps(chapter_review.public(full[0])))
        for stage in ('audit','recheck'):
            if stage=='recheck':
                snap=flow.check_snapshot(self.store,self.review,'recheck',verified(snap),for_windows=True)
            pid = stage_windows.create(self.store,'run',0,stage,self.review,snap,self.config)
            pieces = [json.loads(r[0]) for r in self.store.db.execute(
                'SELECT snapshot FROM stage_tasks WHERE plan=? ORDER BY ordinal',(pid,))]
            self.assertGreater(len(pieces),2)
            versions=set()
            selected=[]
            changed=[]
            for n,p in enumerate(pieces):
                chapter_review.verify(self.store,p)
                text = chapter_review.public(p)
                body = chapter_review.units(text)[self.key]
                if stage=='audit':
                    expected=chapter_review.units(p)[self.key]['editable_translation']
                    self.assertEqual(check_projection.current(body),expected)
                else:
                    self.assertNotIn('editable_translation',body)
                    self.assertNotIn('same_text',body)
                a,b=p['window_scope']['source_cp']
                self.assertEqual(body['source_text'],self.text[a:b])
                if b<=self.break_at:self.assertNotIn('秘密',dumps(text))
                selected.append(body['proposed_translation'])
                changed.extend(body['changes'])
                key=p['check_items'][0]['id']
                verdict=verified(p,rejected=[key] if n==1 else [])
                versions.add(verdict['decisions'][0]['target_version'])
                stage_windows.complete(self.store,pid,n,verdict)
                if n==0:
                    self.assertRaises(InputBlocked,stage_windows.merged,self.store,pid)
                    self.assertEqual(stage_windows.create(self.store,'run',0,stage,self.review,snap,self.config),pid)
            self.assertEqual(''.join(selected),self.target)
            self.assertEqual(len(versions),len(pieces))
            self.assertEqual(len(changed),1)
            result,=stage_windows.merged(self.store,pid)['decisions']
            self.assertEqual((result['verdict'],result['target_hash']),('rejected',fingerprint(self.target)))
            self.assertEqual(result['target_version'],snap['check_items'][0]['target_version'])
            self.assertNotIn(result['target_version'],versions)

    def test_no_split_inside_a_change_that_spans_a_scene(self):
        before=self.text[self.break_at-8:self.break_at+8]
        snap=self.prepare(before,'無法拆開的修稿。')
        self.assertRaisesRegex(InputBlocked,'場景',stage_windows.plan,snap,self.config)


class RepairVersion(unittest.TestCase):
    def test_same_version_required_after_repair_and_on_adoption(self):
        from test_machine_resolution import MachineResolutionTests
        t = MachineResolutionTests()
        t.setUp()
        self.addCleanup(t.tearDown)
        t.configure()
        result = t.run_one()
        self.assertEqual(result['state'], 'completed', result.get('error'))
        row = dict(t.store.db.execute('SELECT * FROM pipeline_chapters WHERE run=?', (result['id'],)).fetchone())
        run = dict(t.store.db.execute('SELECT * FROM book_pipelines WHERE id=?', (result['id'],)).fetchone())
        outcomes = machine_resolution.results(t.store, run, row)
        self.assertTrue(outcomes)
        for key, entry in outcomes.items():
            self.assertEqual(set(entry['checks']), {'audit','recheck'})
            for decision in entry['checks'].values():
                self.assertEqual(decision['target_hash'], fingerprint(entry['text']))
        seen = set()
        for raw, in t.store.db.execute("""SELECT snapshot FROM requests
                WHERE json_extract(snapshot,'$.resolution_phase')='verify'"""):
            snap = json.loads(raw)
            stage = snap['_verification_stage']
            seen.add(stage)
            ctx = snap['resolution_context']
            self.assertNotIn('current_translation',ctx)
            self.assertTrue(ctx['repair_scope'])
            self.assertTrue(ctx['obligations'])
            self.assertNotIn('prior_checks',ctx)
            self.assertNotIn('decision',ctx)
            self.assertEqual(ctx['proposed_translation'], outcomes[ctx['unit_id']]['text'])
            self.assertNotIn('editable_translation',chapter_review.units(snap)[ctx['unit_id']])
        self.assertEqual(seen, {'audit','recheck'})
        first = next(iter(outcomes))
        for change in ('text', 'missing', 'version'):
            modified = copy.deepcopy(outcomes[first])
            if change == 'text':
                modified['text'] += '另一版'
            elif change == 'missing':
                modified['checks'].pop('audit')
            else:
                modified['checks']['recheck']['target_hash']='previous-check'
            t.store.db.execute("UPDATE machine_resolution_attempts SET result=? WHERE run=? AND unit=?",
                               (dumps(modified), result['id'], first))
            self.assertRaises(Conflict, machine_resolution.results, t.store, run, row)


if __name__ == '__main__':
    unittest.main()
