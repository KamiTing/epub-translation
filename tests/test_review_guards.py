"""Regression probes for interrupted graph review, competing selection and reordered chapters."""
import json
from pathlib import Path
import sqlite3
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'core'))
import test_book_pipeline as pipeline
import test_hierarchy as tree
import test_resolution_windows as windows
import book_pipeline as flow
import context_access
import hierarchy_context
import reference_examples
import review_provider
import review_state
import server
import volume_plan
from store import Conflict, Store, dumps


class Permissions(unittest.TestCase):
    setUp = windows.GraphWorkflow.setUp
    initialize = windows.GraphWorkflow.initialize
    initial = windows.GraphWorkflow.initial
    run_queue = windows.GraphWorkflow.run_queue

    def revoked(self, behavior):
        note = '指引限定用語'
        self.behavior = behavior
        layout = volume_plan.view(self.store, self.bid)
        grant = dict(layout=layout['revision'], volume=layout['volumes'][0]['id'],
                     start=layout['anchors'][0], text=note, revision=0, remote=True)
        hierarchy_context.save(self.store, self.bid, grant)
        for key in ('audit','understanding'):
            self.profiles[key].update(local_only=False, base_url='https://example.invalid/v1')
        self.deliveries = []

        def revoke():
            hierarchy_context.save(self.store, self.bid, dict(grant, revision=1, remote=False))

        def receive(base, route, payload, *args, **kw):
            result = windows.GraphWorkflow.provider(self, base, route, payload, *args, **kw)
            packet = json.loads(self.store.db.execute(
                'SELECT snapshot FROM requests ORDER BY rowid DESC LIMIT 1').fetchone()[0])
            if packet.get('resolution_phase'):
                self.deliveries.append((packet['_verification_stage'],note in dumps(payload)))
                if len(self.deliveries)==1 and behavior!='partial':
                    revoke()
                    if behavior=='remaining':
                        result['choices'][0]['message']['content'] = dumps(windows.decisions(packet,1))
            elif not packet.get('check_stage'):
                self.assertTrue(packet['_volume_grant']['remote'])
                value = json.loads(result['choices'][0]['message']['content'])
                value['entities'][0]['description'] = note
                result['choices'][0]['message']['content'] = dumps(value)
            return result

        self.provider = receive
        run = self.run_queue()
        if behavior=='partial':
            self.assertEqual(run['state'], 'paused', run.get('error'))
            revoke()
            flow.recover(self.store)
            run = self.run_queue(run['id'])
        self.assertEqual(self.deliveries, [('audit',True)], run.get('error'))
        self.assertNotEqual(run['state'], 'completed')
        self.assertFalse(self.store.db.execute('SELECT 1 FROM pipeline_memory').fetchone())

    def test_destination_change_cannot_export_local_guidance(self):
        import resolution_graph
        layout = volume_plan.view(self.store, self.bid)
        hierarchy_context.save(self.store,self.bid,dict(layout=layout['revision'],
            volume=layout['volumes'][0]['id'],start=layout['anchors'][0],
            text='只供本機',revision=0,remote=False))
        self.provider = windows.GraphWorkflow.provider.__get__(self)
        run = self.run_queue()
        self.assertEqual(run['state'],'paused')
        packet = json.loads(self.store.db.execute(
            "SELECT snapshot FROM requests WHERE json_extract(snapshot,'$.resolution_phase')='graph'"
        ).fetchone()[0])
        resolution_graph.verify(self.store,packet,self.profiles['audit'])
        with self.assertRaisesRegex(Conflict,'本機限定'):
            resolution_graph.verify(self.store,packet,dict(backend='codex'))

    def test_revoked_mid_partial(self):
        self.revoked('remaining')

    def test_revoked_before_recheck(self):
        self.revoked('full')

    def test_revoked_before_bisection(self):
        self.revoked('truncate')

    def test_revoked_on_restart(self):
        self.revoked('partial')


class CompetingSelection(unittest.TestCase):
    setUp = pipeline.PipelineTests.setUp
    tearDown = pipeline.PipelineTests.tearDown
    model = pipeline.PipelineTests.model
    initial = pipeline.PipelineTests.initial
    wait = pipeline.PipelineTests.wait
    launch = pipeline.PipelineTests.launch

    def pending(self):
        with patch.object(server,'translate_api',side_effect=self.initial), \
                patch.object(review_provider,'api_call',side_effect=self.model), \
                patch.object(flow,'apply_result',side_effect=ValueError('暫停在採用前')):
            rid = self.launch([self.chapters[0]])
            self.assertEqual(self.wait(rid)['state'],'paused')
        run = dict(self.store.db.execute('SELECT * FROM book_pipelines WHERE id=?',(rid,)).fetchone())
        row = dict(self.store.db.execute('SELECT * FROM pipeline_chapters WHERE run=?',(rid,)).fetchone())
        key = self.store.db.execute('SELECT unit FROM review_findings WHERE candidate IS NOT NULL').fetchone()[0]
        self.other = Store(self.tmp.name)
        self.other.db.execute('PRAGMA busy_timeout=15')
        return run, row, self.store.unit(key)

    def test_human_commit_before_apply(self):
        run,row,u = self.pending()
        try:
            manual = self.other.edit(u['id'],'人工選稿',u['version'])
            with self.assertRaises(Conflict):
                flow.apply_result(self.store,run,row)
            self.assertEqual(self.store.unit(u['id'])['selected'],manual)
        finally:
            self.other.db.close()

    def race(self, historical):
        import review_reuse
        run,row,u = self.pending()
        try:
            if historical:
                flow.action(self.store,run['id'],'cancel')
                prepared = review_reuse.prepare(self.store,dict(run,id='next'),row['chapter'])
                self.assertIn('pending_candidate',prepared[u['id']])
            checked = []
            original = flow.epub.validate_text
            def interleave(unit, text):
                original(unit,text)
                if unit['id']!=u['id'] or checked:
                    return
                checked.append(self.store.db.in_transaction)
                try:
                    self.other.edit(u['id'],'人工選稿',u['version'])
                except sqlite3.OperationalError as exc:
                    self.assertIn('locked',str(exc))
                    return
                self.fail('另一連線在驗證後、採用前成功切換選稿')
            with patch.object(flow.epub,'validate_text',side_effect=interleave):
                if historical:
                    review_reuse.apply_prepared(self.store,prepared)
                else:
                    flow.apply_result(self.store,run,row)
            self.assertEqual(checked,[True])
            with self.assertRaises(Conflict):
                self.other.edit(u['id'],'舊版人工稿',u['version'])
            saved = self.other.edit(u['id'],'重新確認人工稿',self.other.unit(u['id'])['version'])
            self.assertEqual(self.store.unit(u['id'])['selected'],saved)
        finally:
            self.other.db.close()

    def test_changed_selection_aborts_entire_write(self):
        run,row,u = self.pending()
        try:
            old = self.store.select_machine_revision
            def changed(unit, candidate):
                self.store.db.execute('UPDATE units SET version=version+1 WHERE id=?',(unit['id'],))
                old(unit,candidate)
            with patch.object(self.store,'select_machine_revision',side_effect=changed):
                with self.assertRaises(Conflict):
                    flow.apply_result(self.store,run,row)
            self.assertEqual(self.other.unit(u['id'])['version'],u['version'])
            self.assertEqual(self.other.unit(u['id'])['selected'],u['selected'])
            self.assertFalse(self.other.db.execute('SELECT 1 FROM pipeline_memory').fetchone())
        finally:
            self.other.db.close()

    def test_writer_before_verification(self):
        self.race(False)

    def test_writer_before_pending_candidate(self):
        self.race(True)


class VisibleHistory(tree.fixtures.SourceFixture):
    request = tree.ScopedPipeline.request
    execute = tree.ScopedPipeline.execute
    wait = tree.ScopedPipeline.wait

    def setUp(self):
        super().setUp()
        self.addCleanup(setattr,server,'store',server.store)
        server.store = self.s
        self.profiles = dict(translation=dict(backend='chat',model='test'),
                             understanding=dict(backend='chat',model='long',max_source_chars=80000))
        self.fake = pipeline.PipelineTests()
        self.fake.calls = []
        self.fake.reject_units = self.fake.uncertain_entities = self.fake.fail_once = False

    def test_only_revisit_when_previous_context_becomes_invisible(self):
        b = self.body(tree.fixtures.book('<h1>第一章</h1><p>春人は出発した。</p>'
            '<h1>第二章</h1><p>春人は歩いた。</p><h1>第三章</h1><p>港に着いた。</p>'))['book']
        def request(chapters):
            return dict(self.request(b,chapters=chapters), language_overrides={str(i):'ja' for i in chapters})
        def execute(chapters):
            self.fake.calls.clear()
            with patch.object(server,'translate_api',side_effect=self.fake.initial), \
                    patch.object(review_provider,'api_call',side_effect=self.fake.model):
                return self.execute(b,request(chapters))
        first = execute([0,1])
        rid = first['chapters'][1]['review']
        snap = json.loads(self.s.db.execute('SELECT snapshot FROM chapter_reviews WHERE id=?',(rid,)).fetchone()[0])
        self.assertEqual([m['chapter'] for m in snap['machine_reviewed_context']],[0])
        self.assertTrue(reference_examples.current_review(self.s,b,rid))
        groups = tree.rows(volume_plan.view(self.s,b))
        groups[0].update(title='改卷名',chapters=[0,1])
        groups.append(dict(title='後卷',chapters=[2]))
        _,layout = tree.apply_volumes(self.s,b,volumes=groups)
        self.assertTrue(reference_examples.current_review(self.s,b,rid))
        self.assertEqual(server.pipeline_preview(b,request([1]))['counts']['processing'],0)
        groups = tree.rows(layout)
        groups[0]['chapters'] = [1]
        groups[1]['chapters'] = [0,2]
        tree.apply_volumes(self.s,b,volumes=groups)
        with self.assertRaises(Conflict):
            context_access.check_snapshot(self.s,b,snap)
        self.assertFalse(reference_examples.current_review(self.s,b,rid))
        # The human and catalog checks must each stand on their own, even
        # when no machine facts are included in the first model packet.
        catalog_only = dict(snap,machine_reviewed_context=[])
        self.assertFalse(reference_examples.current_review(self.s,b,rid,snapshot=catalog_only))
        human_only = dict(catalog_only,human_checked_context={'items':[{'chapter':0}]})
        human_only.pop('_memory_catalog')
        self.assertFalse(reference_examples.current_review(self.s,b,rid,snapshot=human_only))
        with self.assertRaises(Conflict):
            pipeline.review.verify(self.s,snap)
        self.assertFalse(review_state.overview(self.s,b)['chapters'][1]['workflow_complete'])
        plan = server.pipeline_preview(b,request([1]))
        self.assertGreater(plan['counts']['processing'],0)
        self.assertEqual(plan['draft_counts']['translate'],0)
        execute([1])
        self.assertEqual([s for s,_ in self.fake.calls],['understand','audit','recheck'])
        execute([1])
        self.assertEqual(self.fake.calls,[])
