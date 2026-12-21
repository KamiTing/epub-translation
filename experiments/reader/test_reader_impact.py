"""R04 沿用與缺口。只用自寫例句、暫存書庫及固定回執。"""
from dataclasses import replace
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / 'demo' if (ROOT / 'demo/core').is_dir() else ROOT
sys.path[:0] = [str(RUNTIME / 'core'), str(RUNTIME / 'tests')]

from reader_document import Protected, ReaderDocument, load_chapter
from reader_impact import advance, changed_units, plan, protected_ranges, read_evidence, resolve_gap, seed


def check(key, stage, start=0, end=2, **kwargs):
    return dict(id=key, stage=stage, start=start, end=end, **kwargs)


def pending(state):
    return {row['id'] for row in state['checks'] if row['status'] == 'pending'}


class ImpactTests(unittest.TestCase):
    def setUp(self):
        self.doc = ReaderDocument.from_paragraphs(['風。雨。', '晴。', '雪。'], ['雲', '光', '山'])
        self.base = seed(self.doc, [
            check('summary', 'understanding', sourceOnly=True),
            check('advice', 'understanding', 5, 7, dependencies=[[0, 2]]),
            check('first', 'audit'), check('second', 'recheck', 2, 4),
            check('old', 'machine', 0, 4, precision='block', receipt='run1'),
            check('other', 'human', 5, 7), check('layout', 'audit', 8, 10, boundaries=[4]),
        ])

    def test_exact_and_block_evidence_and_resume(self):
        change = self.doc.replace(1, 0, '𠀀海')
        state = advance(self.base, change)
        self.assertEqual(pending(state), {'advice', 'first', 'old'})
        self.assertEqual(state['checks'][3]['start'], 4)
        self.assertEqual(protected_ranges(change.after, state), [(0, 3)])
        self.assertFalse(pending(self.base))
        saved = json.loads(json.dumps(state))
        self.assertEqual(plan(change.after, saved), plan(change.after, state))
        next_edit = change.after.replace(10, 11, '霧')
        self.assertEqual(pending(advance(saved, next_edit)), pending(state) | {'layout'})
        self.assertEqual(plan(change.after, saved)['dispatches'], 0)
        with self.assertRaises(ValueError):
            advance(saved, change)

    def test_layout_changes_only_the_dependent_boundary(self):
        change = self.doc.replace(0, 10, '風。\n雨。晴。\n雪。')
        state = advance(self.base, change)
        self.assertEqual(pending(state), {'layout'})
        self.assertTrue(state['layout'])
        self.assertEqual(state['protected'], [])
        self.assertEqual(state['gaps'], [])
        self.assertEqual(state['checks'][3]['start'], 3)
        split = self.doc.replace(1, 1, '\n')
        self.assertFalse(pending(advance(self.base, split)))
        merged = self.doc.replace(4, 5, '')
        self.assertEqual(pending(advance(self.base, merged)), {'layout'})

    def test_protection_and_grapheme_joins(self):
        doc = ReaderDocument.from_paragraphs(['A後'])
        change = doc.replace(1, 1, '\u030a')
        for actor in ('manual', 'workspace', 'terms', 'revision', 'model'):
            state = advance(seed(doc, [check('a', 'audit', 0, 1)]), change, actor=actor)
            self.assertEqual(pending(state), {'a'})
            self.assertEqual(protected_ranges(change.after, state), [] if actor == 'model' else [(0, 2)])
        self.assertEqual(seed(doc)['checks'], [])
        with self.assertRaises(ValueError):
            seed(doc, [check('bad', 'machine', sourceOnly=True)])
        with self.assertRaises(ValueError):
            seed(doc, [check('a', 'human'), check('a', 'audit')])

    def test_revision_keeps_the_entire_original_manual_range(self):
        from reader_revisions import edit_document
        doc = replace(self.doc, protected=(Protected(0, 4, '定案稿', whole=True),
                                           Protected(5, 7, '定案稿', whole=True)))
        state = seed(doc, [check('a', 'human', 0, 4), check('b', 'human', 5, 7)])
        change = edit_document(doc, dict(start=2, end=3, old='雨', replacement='大雨'),
                               1, revision=True)
        out = advance(state, change, actor='revision')
        self.assertEqual(pending(out), {'a'})
        self.assertEqual(protected_ranges(change.after, out), [(0, 5)])
        self.assertEqual(change.after.protected, (Protected(6, 8, '定案稿', whole=True),))
        self.assertEqual(out['checks'][1]['start'], 6)

    def test_group_rewrite_not_sentence_approval(self):
        change = self.doc.replace(10, 0, '陰。\n雪落。')
        state = advance(self.base, change)
        self.assertEqual(pending(state), {'first', 'second', 'old', 'other', 'layout', 'advice'})
        group, = state['groups']
        self.assertEqual([s['block'] for s in group['sources']], ['p1', 'p2', 'p3'])
        self.assertEqual(group['precision'], 'group')
        self.assertEqual({x['status'] for x in plan(change.after, state)['initial']}, {'pending'})
        self.assertFalse(state['gaps'])

    def test_external_units_are_translation_dependencies(self):
        for bad in ('other', [''], ['p1'], ['other', 'other'], [None]):
            with self.assertRaises(ValueError):
                seed(self.doc, [check('a', 'machine', externalUnits=bad)])
        with self.assertRaises(ValueError):
            seed(self.doc, [check('a', 'understanding', sourceOnly=True, externalUnits=['other'])])
        entry = check('a', 'audit', externalUnits=['other'])
        state = seed(self.doc, [entry])
        entry['externalUnits'].clear()
        result = advance(state, self.doc.replace(5, 6, '霧'))
        self.assertEqual(result['checks'][0]['externalUnits'], ['other'])

    def test_changed_units_ignore_layout_and_fragment_identity(self):
        base = self.doc
        split = base.replace(0, 10, '風。\n雨。晴。\u2028雪。').after
        self.assertEqual(changed_units(base, split), set())
        edit = split.replace(5, 6, '霧').after
        self.assertEqual(changed_units(base, edit), {'p2'})
        self.assertEqual(changed_units(base, edit.replace(5, 6, '晴').after), set())
        self.assertEqual(changed_units(base, base.replace(5, 7, '').after), {'p2'})
        # 跨原段整組改寫再打回相同字面，不再有逐段對照。
        rewrite = base.replace(0, 7, '風雪').after.replace(0, 2, '風。雨。\n晴。').after
        self.assertEqual(base.text, rewrite.text)
        self.assertEqual(changed_units(base, rewrite), {'p1', 'p2'})
        with self.assertRaises(ValueError):
            changed_units(base, replace(base, chapter=1))

    def test_deleted_sentence_and_explicit_disposition(self):
        change = self.doc.replace(2, 4, '')
        state = advance(self.base, change)
        doc = change.after
        gap, = state['gaps']
        self.assertEqual((gap['deleted'], gap['status']), ('雨。', 'missing'))
        self.assertEqual(gap['sources'][0]['block'], 'p1')
        self.assertEqual(protected_ranges(doc, state), [(2, 2)])
        self.assertEqual(plan(doc, state)['initial'][0]['status'], 'missing')
        self.assertEqual(pending(state), {'second', 'old'})
        with self.assertRaises(ValueError):
            resolve_gap(doc, state, gap['id'], 'omitted', reason=' ')
        with self.assertRaises(ValueError):
            resolve_gap(doc, state, gap['id'], 'merged', reason='同句', start=2, end=3)
        omitted = resolve_gap(doc, state, gap['id'], 'omitted', reason='編者指定')
        self.assertEqual(plan(doc, omitted)['initial'][0]['status'], 'omitted')
        merged = resolve_gap(doc, state, gap['id'], 'merged', reason='兩句合譯', start=0, end=2)
        self.assertEqual(plan(doc, merged)['initial'][0]['status'], 'merged')
        self.assertEqual(pending(merged), pending(state))
        moved = advance(merged, doc.replace(0, 0, '𠀀'))
        self.assertEqual(moved['gaps'][0]['coverage'], [2, 4])
        self.assertEqual(moved['gaps'][0]['start'], 4)
        self.assertEqual(advance(merged, doc.replace(0, 1, '浪'))['gaps'][0]['status'], 'missing')
        self.assertEqual(advance(state, doc.replace(2, 2, '雨。'))['gaps'][0]['status'], 'missing')

    def test_delete_typo_or_punctuation(self):
        doc = ReaderDocument.from_paragraphs(['老人舉起起提燈。'])
        for at in (4, 7):
            state = advance(seed(doc, [check('a', 'audit', 0, 8)]), doc.replace(at, at+1, ''))
            self.assertEqual(pending(state), {'a'})
            self.assertEqual(state['gaps'], [])
            self.assertEqual(protected_ranges(doc.replace(at, at+1, '').after, state), [(at, at)])

    def test_delete_inside_larger_selection(self):
        before = ReaderDocument.from_paragraphs(['春日', '冬雪', '清風'])
        state = seed(before, [check('left', 'audit'), check('middle', 'audit', 3, 5),
                              check('right', 'audit', 6, 8)])
        change = before.replace(0, 8, '春日\n清風')
        out = advance(state, change)
        gap, = out['gaps']
        self.assertEqual(gap['start'], 3)
        self.assertEqual(gap['deleted'], '冬雪\n')
        self.assertEqual([r['block'] for r in gap['sources']], ['p2'])
        self.assertEqual(pending(out), {'middle'})
        self.assertEqual(out['checks'][-1]['start'], 3)
        self.assertFalse(out['groups'])
        doc = ReaderDocument.from_paragraphs(['天黑。下雨。人未歸。'])
        self.assertEqual(advance(seed(doc), doc.replace(1, 7, ''))['gaps'][0]['deleted'], '黑。下雨。人')


class LegacyTests(unittest.TestCase):
    def setUp(self):
        from store import Store
        from test_source_coverage import book
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.store = Store(self.path)
        self.addCleanup(self.store.db.close)
        self.bid = self.store.import_book(book('<p>風吹。</p><p>雪落。</p>'), 'ja', 'source')
        for unit in self.store.units(self.bid)['items']:
            self.store.revision(unit, unit['source_text'], '自寫測試', select=True)
        self.a, self.b = self.store.units(self.bid)['items']

    def read(self):
        self.store.db.commit()
        self.store.db.close()

        def files():
            return {f.name: (f.stat().st_mtime_ns, f.read_bytes()) for f in self.path.iterdir()
                    if f.is_file()}
        before = files()
        doc = load_chapter(self.path, self.bid, 0)
        state = seed(doc, read_evidence(self.path, doc))
        self.assertEqual(files(), before)
        return doc, state

    def test_no_evidence_or_wrong_snapshot(self):
        doc, state = self.read()
        self.assertEqual(state['checks'], [])
        with self.assertRaises(ValueError):
            read_evidence(self.path, replace(doc, version=1))

    def test_only_confirmed_human_decision(self):
        import review_state
        key = self.a['id']
        review_state.verify_unit(self.store, key, dict(
            basis=review_state.projection(self.store, self.bid)['_unit_basis'][key]))
        doc, state = self.read()
        item, = state['checks']
        self.assertEqual((item['stage'], item['precision'], item['end']), ('human', 'block', 3))
        self.assertFalse(pending(advance(state, doc.replace(4, 5, '霧'))))

    def receipts(self, *, rejected=False, dependency=False, other=()):
        import chapter_review
        import check_targets
        import receipt_scope
        from reuse_evidence import fingerprint
        from store import dumps
        snap = chapter_review.prepare(self.store, self.bid, [0], 100000, [], 'combined')
        if other:
            snap['readonly_context'] = [dict(chapter=1, units=[
                dict(unit_id=u['id'], revision=u['selected']) for u in other])]
        db = self.store.db
        db.execute('INSERT INTO book_pipelines VALUES(?,?,?,?,?,?)',
                   ('run', self.bid, '{}', 'completed', 1, None))
        db.execute('INSERT INTO chapter_reviews VALUES(?,?,?,?,?,?,?)',
                   ('review', self.bid, None, dumps(snap), dumps(dict(candidates=[])), None, 1))
        key, text = 'unit:' + self.a['id'], self.a['source_text']
        votes = []
        for stage in ('audit', 'recheck'):
            vote = dict(id=key, target_hash=fingerprint(text),
                        verdict='rejected' if rejected and stage == 'recheck' else 'approved',
                        target_version=check_targets.version(stage, key, text, self.a['source_sha256']))
            votes.append(dumps(dict(decisions=[vote])))
        deps = dict(version=receipt_scope.VERSION, groups=[dict(
            stage='understand', targets=[self.a['id']],
            reads=[self.a['id'], self.b['id']] + [u['id'] for u in other],
            draft_context=([self.b['id']] if dependency else []) + [u['id'] for u in other[:1]])])
        result = dumps(dict(obligations=dict(dependencies=deps)))
        db.execute('INSERT INTO pipeline_chapters VALUES(?,?,?,?,?,?,?,?,?,?)',
                   ('run', 0, 'done', 'completed', None, 'review', *votes, result, None))

    def test_checks_match_only_the_actual_unit(self):
        self.receipts()
        doc, state = self.read()
        self.assertEqual([i['stage'] for i in state['checks']], ['audit', 'recheck'])
        self.assertFalse(pending(advance(state, doc.replace(4, 5, '霧'))))
        self.assertEqual(len(pending(advance(state, doc.replace(0, 1, '霧')))), 2)

    def test_rejection_is_not_approval(self):
        self.receipts(rejected=True)
        _, state = self.read()
        self.assertFalse(state['checks'])

    def test_receipt_actually_read_the_neighboring_draft(self):
        self.receipts(dependency=True)
        doc, state = self.read()
        self.assertEqual(len(pending(advance(state, doc.replace(4, 5, '霧')))), 2)

    def test_two_chapters_only_record_delivered_translation(self):
        from understanding_fixture import fixture
        self.bid = self.store.import_book(fixture(long=False), 'ja', 'source')
        for unit in self.store.units(self.bid)['items']:
            self.store.revision(unit, unit['source_text'], '自寫測試', select=True)
        self.a, self.b = self.store.units(self.bid, 0)['items'][1:3]
        other = self.store.units(self.bid, 1)['items'][1:3]
        self.receipts(other=other, dependency=True)
        doc, state = self.read()
        self.assertEqual(len(state['checks']), 2)
        for item in state['checks']:
            self.assertEqual(item['externalUnits'], [other[0]['id']])
            self.assertEqual(item['dependencies'], [list(doc.targets_for(doc.originals[2].source.block)[0])])

    def test_selection_changed_after_checks(self):
        self.receipts()
        self.store.revision(self.a, '新選稿。', '自寫測試', select=True)
        _, state = self.read()
        self.assertFalse(state['checks'])

    def test_machine_decision_is_not_human(self):
        import machine_resolution
        self.receipts()
        machine_resolution.record(self.store, dict(id='run', book=self.bid, config='{}'),
                                  dict(chapter=0, review='review'), self.a['id'], dict(changed=False))
        _, state = self.read()
        self.assertEqual([i['stage'] for i in state['checks']], ['machine', 'audit', 'recheck'])


if __name__ == '__main__':
    unittest.main()
