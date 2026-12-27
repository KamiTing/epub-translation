"""Synthetic EPUB ranges only. Exercise authorization, merge and replay offline."""
import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'core'))
import check_targets
import local_repair
import repair_integrity
import repair_merge
import repair_scope
import segmentation
import understanding
from reuse_evidence import fingerprint
from store import Conflict


class CrossScope(unittest.TestCase):
    def setUp(self):
        self.unit = dict(id='u', source_sha256='sha', mapping={},
                         boundaries=[f'[[1234abcd:{i}]]' for i in range(3)])
        self.unit['source_text'] = segmentation.join_parts(self.unit, [
            'だから門を閉めた。', '橋が凍った。', 'だから門を閉めた。', '風が止んだ。'])
        self.source = understanding.plain(self.unit)
        self.base = segmentation.join_parts(self.unit, [
            '🌲所以關門。', '橋結冰。', '關門。', '起風了。'])
        self.quote = '橋が凍った。\n\n\n\nだから門を閉めた。'
        self.vote = dict(id='unit:u', verdict='rejected', reason='漏譯原文「だから」的因果。',
                         target_hash=fingerprint(self.base),
                         target_version=check_targets.version('recheck', 'unit:u', self.base, 'sha'),
                         evidence=dict(unit_id='u', quote=self.quote))
        self.context = dict(unit_id='u', current_translation=self.base, candidate=None,
                            prior_checks={'recheck':[self.vote]})
        self.span = dict(before='關門', occurrence=2, instruction='補回因果')
        self.judge = dict(decision='repair', evidence=dict(self.vote['evidence']), spans=[self.span])
        self.prepare()

    def prepare(self, candidate=None):
        repair_integrity.prepare(self.unit, self.context, candidate)
        self.assertNotIn('integrity_error', self.context)

    def authorize(self):
        spans = local_repair.bind(self.base, self.judge['spans'])
        return repair_scope.authorize(self.unit, self.context, self.judge, spans)

    def project(self, spans, replacements):
        proposed, changes = local_repair.apply(self.base, spans, replacements)
        self.context.update(authorized_spans=spans, verified_edits=changes, proposed_translation=proposed)
        return repair_scope.project(self.context, self.source)

    def test_scope_preserves_both_ranges_and_only_the_selected_occurrence(self):
        issue, = self.context['obligations']
        self.assertEqual(issue['part'], 3)
        for quote in (None, self.quote, 'だから', 'だから門を閉めた。'):
            if quote:
                self.span['evidence'] = dict(unit_id='u', quote=quote)
            with self.subTest(quote=quote):
                spans = self.authorize()
                self.assertEqual(spans, self.authorize())
                row, = self.project(spans, [dict(before='關門', after='因此關門', span_id=spans[0]['span_id'])])
                for entry in (spans[0], row):
                    for key in ('issue_id', 'part', 'evidence_quote', 'evidence_cp'):
                        self.assertEqual(entry[key], issue[key])
                    self.assertEqual(entry['evidence'], dict(unit_id='u', quote='だから',
                        start_cp=self.source.rindex('だから'), end_cp=self.source.rindex('だから')+3))
                    self.assertEqual(self.source[slice(*entry['source_cp'])], 'だから門を閉めた。')
                self.assertEqual(row['current_cp'][0], self.base.rindex('關門'))
                self.assertEqual(row['target_cp'][0], self.base.rindex('關門'))
                self.assertNotIn('reason', row)

    def test_background_repeated_word_and_unrelated_part_are_not_authorized(self):
        for before, occurrence, quote in (
                ('關門', 1, self.quote), ('關門', 1, 'だから'), ('關門', 1, 'だから門を閉めた。'),
                ('橋結冰', 1, self.quote), ('橋結冰', 1, '橋が凍った。'),
                ('起風了', 1, '風が止んだ。'), ('關門', 2, '門を閉めた。')):
            with self.subTest(before=before, quote=quote):
                self.judge['spans'] = [dict(before=before, occurrence=occurrence, instruction='修正',
                                            evidence=dict(unit_id='u', quote=quote))]
                with self.assertRaises(repair_scope.CrossEvidenceConflict):
                    self.authorize()
        self.judge['spans'] = [self.span, dict(before='橋結冰', instruction='改寫背景')]
        with self.assertRaises(repair_scope.CrossEvidenceConflict):
            self.authorize()

    def test_group_quote_cannot_authorize_unlocated_issue_or_stale_coordinates(self):
        for changes in (dict(unit_id='other'), dict(start_cp=0), dict(end_cp=len(self.source))):
            self.judge['evidence'] = dict(self.vote['evidence'], **changes)
            with self.subTest(changes=changes), self.assertRaises(repair_scope.CrossEvidenceConflict):
                self.authorize()
        self.judge['evidence'] = self.vote['evidence']
        self.vote['reason'] = '語意未明。'
        self.prepare()
        self.assertIsNone(self.context['obligations'][0]['part'])
        for spans in ([self.span], [self.span, dict(before='橋結冰', instruction='改寫')]):
            self.judge['spans'] = spans
            with self.assertRaises(repair_scope.CrossEvidenceConflict):
                self.authorize()

    def test_identical_full_quotes_need_a_distinct_location(self):
        self.unit['source_text'] = self.unit['source_text'].replace('風が止んだ。', '橋が凍った。')
        self.source = understanding.plain(self.unit)
        quote = 'だから門を閉めた。\n\n\n\n橋が凍った。'
        self.context['prior_checks']['recheck'] = [
            dict(self.vote, evidence=dict(unit_id='u', quote=quote, start_cp=a))
            for a in (self.source.index(quote), self.source.rindex(quote))]
        self.prepare()
        self.judge['evidence'] = dict(unit_id='u', quote=quote)
        with self.assertRaises(repair_scope.CrossEvidenceConflict):
            self.authorize()
        self.judge['evidence']['start_cp'] = self.source.index(quote)
        with self.assertRaises(repair_scope.CrossEvidenceConflict):
            self.authorize()
        self.judge['evidence']['start_cp'] = self.source.rindex(quote)
        self.assertEqual(self.authorize()[0]['part'], 3)

    def test_same_paragraph_does_not_justify_another_occurrence(self):
        self.unit['source_text'] = self.unit['source_text'].replace(
            'だから門を閉めた。\n'+self.unit['boundaries'][2], 'だから門を閉めた。だから帰る。\n'+self.unit['boundaries'][2])
        self.source = understanding.plain(self.unit)
        self.prepare()
        self.assertLess(self.authorize()[0]['evidence']['start_cp'], self.source.rindex('だから'))
        self.span['evidence'] = dict(unit_id='u', quote='だから', start_cp=self.source.rindex('だから'))
        with self.assertRaises(repair_scope.CrossEvidenceConflict):
            self.authorize()
        del self.span['evidence']
        self.base = self.base.replace('\n關門。', '\n關門。關門。')
        self.context['current_translation'] = self.base
        self.vote.update(target_hash=fingerprint(self.base),
                         target_version=check_targets.version('recheck', 'unit:u', self.base, 'sha'))
        self.prepare()
        with self.assertRaises(repair_scope.CrossEvidenceConflict):
            self.authorize()

    def test_replay_rechecks_the_full_quote_and_part(self):
        spans = self.authorize()
        self.project(spans, [dict(before='關門', after='因此關門', span_id=spans[0]['span_id'])])
        for change in (dict(part=1), dict(evidence_cp=[0, len(self.quote)]),
                       dict(evidence_quote='だから'), dict(issue_id='another')):
            ctx = copy.deepcopy(self.context)
            ctx['authorized_spans'][0].update(change)
            with self.subTest(change=change), self.assertRaises(repair_scope.CrossEvidenceConflict):
                repair_scope.project(ctx, self.source)
        with self.assertRaises(repair_scope.CrossEvidenceConflict):
            repair_scope.project(self.context, self.source.replace('橋', '川'))
        for field in ('issue_id', 'evidence_quote', 'evidence_cp'):
            del spans[0][field]
        with self.assertRaises(repair_scope.CrossEvidenceConflict):
            repair_scope.project(self.context, self.source)

    def test_independent_issue_and_approved_candidate_survive_merge(self):
        target = self.base.replace('橋結冰', '橋面結冰')
        patch = dict(unit_id='u', before='橋結冰', after='橋面結冰', reason='精確措辭', evidence='橋が凍った。')
        candidate = dict(unit_id='u', text=target, finding=dict(patches=[patch]))
        self.context['candidate'] = target
        self.context['prior_checks']['audit'] = [dict(id='unit:u', verdict='approved',
            target_hash=fingerprint(target), target_version=check_targets.version('audit', 'unit:u', target, 'sha'))]
        self.context['prior_checks']['recheck'].append(dict(self.vote, reason='風向誤譯。',
                                                            evidence=dict(unit_id='u', quote='風が止んだ。')))
        self.prepare(candidate)
        self.judge['spans'].append(dict(before='起風了', instruction='修正', evidence=dict(unit_id='u', quote='風が止んだ。')))
        updates = [dict(before=s['before'], span_id=s['span_id'], after=t)
                   for s, t in zip(self.authorize(), ('因此關門', '風停了'), strict=True)]
        spans, changes, conflicts = repair_merge.combine(self.unit, self.context, self.judge, updates)
        self.assertEqual(conflicts, [])
        self.assertEqual((spans, changes), repair_integrity.merged(self.unit, self.context, self.judge, updates))
        scope = self.project(spans, changes)
        self.assertEqual([(s['part'], s['after']) for s in scope], [(2,'橋面結冰'), (3,'因此關門'), (4,'風停了')])
        self.assertEqual([s.get('evidence_quote') for s in scope], [None, self.quote, None])

    def test_editable_parts_exclude_boundaries_and_line_breaks(self):
        base = self.base.replace('\n', '\r\n')
        parts = repair_scope._parts(self.unit, base, self.source)
        ranges = [repair_scope.editable_part(self.unit, base, parts, n) for n in range(1, 5)]
        self.assertEqual([base[a:b] for a, b in ranges], ['🌲所以關門。', '橋結冰。', '關門。', '起風了。'])
        with self.assertRaises(Conflict):
            repair_scope.editable_part(self.unit, base, parts, 0)
        for before in ('關門。\n', self.unit['boundaries'][0], self.unit['boundaries'][1][:4]):
            with self.subTest(before=before), self.assertRaises(Conflict):
                local_repair.bind(self.base, [dict(before=before, instruction='不得跨段')])
