"""Exercise local repair packets without a provider, database or book."""
import copy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'core'))
import check_projection
import check_windows
import local_repair
import repair_scope
import review_context
import segmentation
import understanding
from store import Conflict


class RepairScope(unittest.TestCase):
    def setUp(self):
        token = '[[01234567:0]]'
        self.unit = dict(id='u', mapping={token:'<br/>'}, boundaries=[token],
                         source_text='朝だ。\n'+token+'\nたぶん来る。')
        self.source = understanding.plain(self.unit)
        base = '🌄一定是。\n'+token+'\n一定來。尾'
        self.judge = dict(evidence=dict(unit_id='u', quote='朝だ。'), decision='repair')
        self.context = dict(unit_id='u', current_translation=base, candidate='舊候選不可見',
                            previous_failure=dict(reason='首查結論不可見'),
                            prior_checks={'audit':[dict(verdict='rejected', reason='舊意見不可見',
                                                        evidence=self.judge['evidence'])]})
        self.spans = local_repair.bind(base, [dict(before='一定', occurrence=2, instruction='保留推測'),
                                              dict(before='一定', occurrence=1, instruction='清晨')])
        self.authorized = repair_scope.authorize(self.unit, self.context, self.judge, self.spans)
        replacements = [dict(span_id=s['span_id'], before=s['before'], after=t)
                        for s, t in zip(self.authorized, ('或許會', '早'))]
        proposed, edits = local_repair.apply(base, self.authorized, replacements)
        self.context.update(proposed_translation=proposed, verified_edits=edits,
                            authorized_spans=self.authorized)

    def packet(self, stage):
        snap = dict(_sources={'u':dict(text=self.source, source_sha256='hash')},
                    draft_chapters=[dict(units=[dict(unit_id='u', source_text=self.source)])],
                    output_contract='', resolution_phase='verify', _text_projection=check_projection.VERSION)
        check_windows.repair_view(snap, self.context, stage)
        return snap

    def test_both_rendered_checks_keep_the_actual_assignment(self):
        scopes = []
        for stage in ('audit', 'recheck'):
            snap = self.packet(stage)
            blocks = review_context.build_context(snap)['blocks']
            view, = [r['payload'] for r in blocks if r['path'] == ['resolution_context']]
            self.assertEqual(view['prior_objections'], [self.judge['evidence']])
            self.assertNotIn('不可見', json.dumps(blocks, ensure_ascii=False))
            self.assertNotIn('current_translation', view)
            self.assertNotIn('issues', view)
            self.assertIn('repair_scope', snap['output_contract'])
            scopes.append(view['repair_scope'])
        self.assertEqual(*scopes)
        self.assertEqual([r['part'] for r in scopes[0]], [2, 1])
        for assigned, item, quote in zip(self.authorized, scopes[0], ('たぶん来る。', '朝だ。'), strict=True):
            for field in ('instruction', 'span_id', 'kind', 'evidence', 'alignment', 'source_cp', 'before'):
                self.assertEqual(assigned[field], item[field])
            self.assertEqual(item['evidence']['quote'], quote)
            self.assertEqual(item['alignment'], 'epub_part')
            self.assertEqual(self.source[slice(*item['source_cp'])], quote)
            self.assertEqual(self.context['current_translation'][slice(*item['current_cp'])], item['before'])
            self.assertEqual(self.context['proposed_translation'][slice(*item['target_cp'])], item['after'])

    def test_reject_missing_extra_stale_overlapping_or_out_of_scope_edits(self):
        for case in ('missing', 'extra', 'version', 'overlap', 'wrong_unit', 'source', 'before', 'gap', 'suffix'):
            ctx = copy.deepcopy(self.context)
            spans = ctx['authorized_spans']
            if case == 'missing':
                ctx['verified_edits'].pop()
            elif case == 'extra':
                ctx['verified_edits'].append((0, 1, '多'))
            elif case == 'version':
                ctx['current_translation'] += '另版'
            elif case == 'overlap':
                spans[0] = spans[1]
            elif case == 'wrong_unit':
                spans[0]['evidence']['unit_id'] = 'v'
            elif case == 'source':
                spans[0]['evidence']['quote'] = '朝だ。'
            elif case == 'before':
                spans[0]['before'] = '別字'
            elif case == 'gap':
                ctx['proposed_translation'] = ctx['proposed_translation'].replace('是', '改')
            else:
                ctx['proposed_translation'] += '越界'
            with self.subTest(case=case), self.assertRaises(Conflict):
                repair_scope.project(ctx, self.source)

    def test_specific_evidence_cannot_point_to_another_paragraph(self):
        self.spans[0]['evidence'] = self.judge['evidence']
        with self.assertRaises(Conflict):
            repair_scope.authorize(self.unit, self.context, self.judge, self.spans)

    def test_multiple_assignments_survive_a_single_objection(self):
        for count in (3, 2, 5):
            with self.subTest(count=count):
                boundaries = [f'[[01234567:{n}]]' for n in range(count-1)]
                unit = dict(id='u', mapping={}, boundaries=boundaries)
                unit['source_text'] = segmentation.join_parts(unit, [f'証拠{n}。' for n in range(count)])
                base = segmentation.join_parts(unit, [f'舊{n}。' for n in range(count)])
                ctx = dict(self.context, current_translation=base)
                judge = dict(decision='repair', evidence=dict(unit_id='u', quote='証拠0。'))
                spans = local_repair.bind(base, [
                    dict(before=f'舊{n}', instruction=f'修正{n}', kind='wording',
                         evidence=dict(unit_id='u', quote=f'証拠{n}')) for n in range(count)])
                authorized = repair_scope.authorize(unit, ctx, judge, spans)
                replacements = [dict(before=s['before'], span_id=s['span_id'], after='新文')
                                for s in reversed(authorized)]
                proposed, edits = local_repair.apply(base, authorized, replacements)
                ctx.update(authorized_spans=authorized, verified_edits=edits, proposed_translation=proposed)
                scope = repair_scope.project(ctx, understanding.plain(unit))
                self.assertEqual([r['span_id'] for r in scope], [s['span_id'] for s in spans])
                self.assertEqual([r['part'] for r in scope], list(range(1, count+1)))
                self.assertTrue(all(r['alignment'] == 'epub_part_quote' for r in scope))
                self.assertTrue(all(r['kind'] == 'wording' for r in scope))

    def test_omission_does_not_copy_anchor_context(self):
        unit = dict(id='u', source_text='空。晴れ。', mapping={})
        ctx = dict(unit_id='u', current_translation='天空。')
        spans = local_repair.bind('天空。', [dict(before='', instruction='補譯',
            insertion=dict(at=3, left='天空。', right='', quote='晴れ。'))])
        ctx.update(authorized_spans=repair_scope.authorize(unit, ctx, self.judge, spans),
                   verified_edits=[[3, 3, '晴朗。']], proposed_translation='天空。晴朗。')
        item, = repair_scope.project(ctx, unit['source_text'])
        self.assertEqual(item['current_cp'], [3, 3])
        self.assertEqual(item['target_cp'], [3, 6])
        self.assertEqual(item['kind'], 'omission')
        self.assertEqual(item['evidence']['quote'], '晴れ。')
        self.assertNotIn('insertion', item)

    def test_legacy_projection(self):
        del self.context['authorized_spans']
        old = self.packet('recheck')['resolution_context']
        self.assertEqual(set(old), {'issues', 'proposed_translation', 'target_version', 'unit_id', 'changes'})
        self.assertEqual(old['issues'][0]['reason'], '舊意見不可見')
        audit = self.packet('audit')
        view = check_projection.repair_context(audit, audit['resolution_context'])
        self.assertEqual(check_projection.current(view, 'current_translation'), self.context['current_translation'])
