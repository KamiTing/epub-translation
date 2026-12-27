from pathlib import Path
import json
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'core'))
import check_targets
import local_repair
import repair_merge
import repair_scope
import understanding
from reuse_evidence import fingerprint


class RepairMerge(unittest.TestCase):
    def setUp(self):
        token = '[[01234567:0]]'
        self.unit = dict(id='u', source_sha256='sha', mapping={token: '<br/>'},
                         boundaries=[token], source_text='春天。\n'+token+'\n秋天。')
        self.base = '🌸甲乙丙。\n'+token+'\n丁戊己庚辛壬癸。'
        self.context = dict(unit_id='u', current_translation=self.base)

    def archive(self, pairs, *, approved=True):
        target = self.base
        patches = []
        for before, after in pairs:
            patches.append(dict(unit_id='u', before=before, after=after, reason='補回限定',
                                evidence='春天' if before in self.base.splitlines()[0] else '秋天'))
            target = target.replace(before, after, 1)
        self.candidate = dict(unit_id='u', text=target, finding=dict(patches=patches),
                              patch_positions=[self.base.index(p['before']) for p in patches])
        vote = dict(id='unit:u', verdict='approved' if approved else 'rejected',
                    target_hash=fingerprint(target),
                    target_version=check_targets.version('audit', 'unit:u', target, 'sha'))
        self.context.update(candidate=target, prior_checks={'audit': [vote]})
        self.freeze()

    def freeze(self):
        saved = repair_merge.plan(self.unit, self.base, self.candidate, self.context['prior_checks'])
        self.context['merge_plan'] = json.loads(json.dumps(saved))

    def merge(self, pairs):
        judge = dict(spans=[dict(before=a, instruction='修正') for a, b in pairs])
        replacements = [dict(before=a, after=b) for a, b in pairs]
        return repair_merge.combine(self.unit, self.context, judge, replacements)

    def scope(self, pairs):
        spans, updates, conflicts = self.merge(pairs)
        self.assertEqual(conflicts, [])
        text, changes = local_repair.apply(self.base, spans, updates)
        ctx = dict(self.context, proposed_translation=text, verified_edits=changes,
                   authorized_spans=spans)
        return repair_scope.project(ctx, understanding.plain(self.unit))

    def test_distinct_and_shared_edits_are_checked_together(self):
        self.archive([('甲', '甲一'), ('戊', '五'), ('壬', '九')])
        scope = self.scope([('丁', '四'), ('戊', '五'), ('壬', '九')])
        self.assertEqual([(s['part'], s['after']) for s in scope],
                         [(1, '甲一'), (2, '四'), (2, '五'), (2, '九')])
        self.assertEqual(scope[0]['evidence']['quote'], '春天')
        self.assertEqual(scope[1]['target_cp'][0], self.base.index('丁')+1)
        self.assertEqual(len(repair_merge.keep_conflicts(self.context)), 3)

    def test_overlapping_equivalent_edits_need_no_old_approval(self):
        self.archive([('甲', '一'), ('丙', '三')], approved=False)
        self.assertEqual(len(self.scope([('甲乙丙', '一乙三')])), 1)
        self.archive([('甲乙丙', '一乙三')], approved=False)
        self.assertEqual(len(self.scope([('甲', '一'), ('丙', '三')])), 2)

    def test_conflict_never_returns_a_partial_candidate(self):
        self.archive([('甲乙', '一二'), ('庚', '七')])
        for old in ('甲乙', '乙丙', '甲'):
            spans, updates, conflicts = self.merge([(old, '其他')])
            self.assertEqual((spans, updates), ([], []))
            self.assertEqual(conflicts[0]['part'], 1)

    def test_version_and_provenance(self):
        for fault in (dict(target_hash='other'), dict(target_version=None),
                      dict(target_version=check_targets.version('audit', 'unit:u',
                                                               self.base, 'other')),
                      dict(verdict='rejected'), dict(id='unit:v')):
            self.archive([('甲', '一')])
            self.context['prior_checks']['audit'][0].update(fault)
            self.freeze()
            self.assertTrue(self.merge([('乙', '二')])[2])
        self.archive([('甲', '一')])
        self.context['current_translation'] += '。'
        self.assertTrue(self.merge([('乙', '二')])[2])

    def test_replay_binds_patch_and_receipt(self):
        self.archive([('甲', '一')])
        self.context['merge_plan']['edits'][0]['after'] = '替換'
        self.assertTrue(self.merge([('乙', '二')])[2])
        self.freeze()
        self.context['prior_checks']['audit'][0]['target_version'] = 'other'
        self.assertTrue(self.merge([('乙', '二')])[2])

    def test_repeated_phrase_is_bound_to_its_saved_position(self):
        self.base = self.context['current_translation'] = self.base.replace('丁', '甲')
        self.archive([('甲', '一')])
        scope = self.scope([('甲戊', '四五')])
        self.assertEqual([s['part'] for s in scope], [1, 2])
        self.candidate.pop('patch_positions')
        self.freeze()
        self.assertTrue(self.merge([('甲戊', '四五')])[2])

    def test_unprovable_or_unsafe_archive(self):
        for fault in (dict(evidence='秋天'), dict(unit_id='v'), dict(start_cp=0, end_cp=1),
                      dict(after='[[01234567:0]]'), dict(after='換\n行'), dict(after='')):
            self.archive([('甲', '一')])
            self.candidate['finding']['patches'][0].update(fault)
            self.freeze()
            self.assertTrue(self.merge([('乙', '二')])[2])
        self.archive([('甲', '一')])
        self.candidate.pop('finding')
        self.freeze()
        self.assertTrue(repair_merge.keep_conflicts(self.context))

    def test_retry_can_only_change_the_unprotected_position(self):
        self.archive([('甲','一')])
        spans, updates, conflicts = self.merge([('丁','四')])
        self.assertFalse(conflicts)
        self.assertEqual(['甲','丁'],[x['before'] for x in spans])
        updates[1]['after']='肆'
        self.assertFalse(repair_merge.lost_on_retry(self.context,spans,updates))
        updates[0]['after']='甲'
        self.assertTrue(repair_merge.lost_on_retry(self.context,spans,updates))

    def test_combined_limit_and_legacy_path(self):
        self.assertIsNone(repair_merge.plan(self.unit, self.base, None, {}))
        self.assertEqual(len(self.scope([('甲', '一')])), 1)
        self.archive([('甲', '一')])
        self.assertTrue(self.merge([(a, '六') for a in '丁戊己庚辛壬'])[2])


if __name__ == '__main__':
    unittest.main()
