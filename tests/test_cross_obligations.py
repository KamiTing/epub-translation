"""跨段原證與單段疑點。所有引句、稿件均為合成資料。"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'core'))
import repair_obligations as issues
import check_targets
import segmentation
import understanding
from reuse_evidence import fingerprint


class CrossObligations(unittest.TestCase):
    def setUp(self):
        self.unit = dict(id='u', mapping={}, boundaries=[f'[[1234abcd:{i}]]' for i in range(3)])
        self.unit['source_text'] = segmentation.join_parts(
            self.unit, ['星図を閉じる。', '灯りを消す。', '船で星図を見る。', '灯りを消す。'])
        self.source = understanding.plain(self.unit)
        self.base = segmentation.join_parts(self.unit, ['收起星圖。', '熄燈。', '在船上看。', '熄燈。'])
        self.quote = '消す。\n\n\n\n船で星図を見'
        self.vote = dict(id='unit:u', target_hash=fingerprint(self.base),
                         target_version=check_targets.version('audit', 'unit:u', self.base),
                         verdict='rejected', reason='漏譯原文「星図」。',
                         evidence=dict(unit_id='u', quote=self.quote))
        self.context = dict(current_translation=self.base, prior_checks={'audit': [self.vote]})

    def build(self):
        items = issues.build(self.unit, self.context)
        self.context['obligations'] = items
        return items

    def test_only_the_occurrence_inside_evidence_can_be_repaired(self):
        item, = self.build()
        start = self.source.index(self.quote)
        focus = self.source.rindex('星図')
        self.assertEqual((item['part'], item['quote'], item['source_cp'], item['kind']),
                         (3, '星図', [focus, focus+2], 'omission'))
        self.assertEqual((item['evidence_quote'], item['evidence_cp']),
                         (self.quote, [start, start+len(self.quote)]))

        wrong = self.base.replace('收起', '小心收起')
        unchanged = issues.project(self.unit, self.context, wrong)
        self.assertIs(unchanged[0]['changed'], False)
        row = dict(issue_id=item['issue_id'], verdict='approved', reason='對應已補全',
                   source_quote='星図', translation_quote='在船上')
        vote = dict(verdict='approved', issue_verdicts=[row])
        with self.assertRaises(ValueError):
            issues.validate(unchanged, vote)

        projected = issues.project(self.unit, self.context, wrong.replace('在船上看', '在船上看星圖'))
        check, = projected
        for key in ('issue_id', 'part', 'source_cp', 'quote', 'evidence_quote', 'evidence_cp'):
            self.assertEqual(check[key], item[key])
        self.assertEqual((check['source'], check['translation'], check['changed']),
                         ('船で星図を見る。', '在船上看星圖。', True))
        self.assertNotIn('reason', check)
        row.update(translation_quote='看星圖')
        issues.validate(projected, vote)
        for invalid in (dict(source_quote='星図を閉じる。'), dict(translation_quote='收起星圖')):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                issues.validate(projected, dict(vote, issue_verdicts=[dict(row, **invalid)]))

    def test_focus_can_be_on_the_left(self):
        self.vote.update(reason='原文「星図」誤譯為「海圖」。',
                         evidence=dict(unit_id='u', quote='星図を閉じる。\n\n\n\n灯り'))
        item, = self.build()
        self.assertEqual((item['part'], item['quote'], item['kind']), (1, '星図', 'translation'))

    def test_duplicate_cross_quote_requires_an_offset_or_a_fragment(self):
        quote = 'る。\n\n\n\n灯り'
        self.vote.update(reason='原文「灯り」的意思有誤。', evidence=dict(unit_id='u', quote=quote))
        unresolved, = self.build()
        self.assertIsNone(unresolved['part'])
        start = self.source.rindex(quote)
        end = start + len(quote)
        self.vote['evidence'].update(start_cp=start, end_cp=end)
        item, = self.build()
        self.assertEqual((item['part'], item['evidence_cp'], item['source_cp']),
                         (4, [start, end], [end-2, end]))
        left, draft_left = self.source.index('船で'), self.base.index('在船上')
        self.vote['evidence'].update(start_cp=start-left, end_cp=end-left)
        child = dict(self.vote, id=f'part:u:{left}-{len(self.source)}:{draft_left}-{len(self.base)}')
        self.vote['fragment_decisions'] = [child]
        item, = self.build()
        self.assertEqual((item['part'], item['evidence_cp'], item['source_cp']),
                         (4, [start, end], [end-2, end]))
        child['id'] = f'part:u:{left}-{len(self.source)}:0-{draft_left}'
        blocked, = self.build()
        self.assertTrue(blocked['blocked_cross'])
        self.assertIsNone(blocked['part'])
        child['id'] = f'part:u:{left}-{end-1}:{draft_left}-{len(self.base)}'
        self.assertIsNone(self.build()[0]['part'])

    def test_ambiguous_or_unbound_evidence_stays_open(self):
        hint = self.vote['evidence']
        for changes in (dict(reason='漏譯原文星図。'), dict(target_version='stale'),
                        dict(evidence=dict(hint, unit_id='other')),
                        dict(evidence=dict(hint, quote=self.source)),
                        dict(evidence=dict(hint, quote=self.quote + 'た')),
                        dict(evidence=dict(hint, start_cp=1)),
                        dict(evidence=dict(hint, end_cp=len(self.source)))):
            with self.subTest(changes=changes):
                self.context['prior_checks']['audit'] = [dict(self.vote, **changes)]
                item, = self.build()
                self.assertIsNone(item['part'])
                self.assertIsNone(item['source_cp'])

    def test_projection_rejects_moved_evidence_or_focus(self):
        item, = self.build()
        for change in (dict(evidence_quote=self.quote+'る'), dict(evidence_cp=[0, len(self.quote)]),
                       dict(part=1, source_cp=[0, 2])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                issues.project(self.unit, dict(self.context, obligations=[dict(item, **change)]), self.base)
