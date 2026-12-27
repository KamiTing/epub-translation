"""Local coverage only. Synthetic paragraphs, no server, model, or library."""
import unittest

import segmentation
import translation_coverage as tc


def item(source,key='abcd0000'):
    return dict(source_text=source,id=key,version=1,selected='saved',mapping={},
                resource='r',tag='p',chapter=0)


class LocalExplanations(unittest.TestCase):
    def test_only_aligned_paragraphs_can_explain_review_cues(self):
        for kind, source, text in (
                ('dialogue', '町で『フィオ』の評判は良い。', '鎮上「菲歐」的評價很好。'),
                ('dialogue', '皆が『得意』の表情をした。', '大家露出「得意」表情。'),
                ('dialogue', 'ここは『絶景』と呼ばれてもいい。', '這裡被稱為「絕景」也恰當。'),
                ('dialogue', '窓から町の『夜景』を眺めていた。', '從窗口望著鎮上的「夜景」。'),
                ('condition', '少しだけ驚く。', '有點驚訝。'),
                ('condition', 'ちょっとだけ怖い。', '有些害怕。')):
            with self.subTest(source=source):
                self.assertEqual(tc.cues(source, text), [kind])
                row = tc.inspect(item(source), text)
                self.assertFalse(row['advisory'])
                self.assertIsNone(row['semantic_verified'])
                explanation, = row['explained']
                self.assertEqual(explanation['kind'], kind)
                self.assertTrue(explanation['reason'])
                self.assertNotIn('action', explanation)

    def test_explanations_do_not_override_a_different_language_route(self):
        for language in ('mixed', 'zh-Hans'):
            row = tc.inspect(item('少しだけ驚く。'), '有點驚訝。', language=language)
            self.assertFalse(row['explained'])
            self.assertIn('condition', {f['kind'] for f in row['findings']})

    def test_utterances_nested_marks_and_incomplete_quotes_stay_visible(self):
        for source, text in (
                ('『行くよ』', '「出發了」'),
                ('彼は『出発』と言った。', '他說「出發」。'),
                ('彼は『出発』と思った。', '他心想「出發」。'),
                ('彼の『出発』の声が響く。', '他「出發」的聲音迴盪。'),
                ('（今だ）', '「就是現在」'),
                ('「彼の『夜景』を見た」', '『看見他的「夜景」』'),
                ('町の『夜景』を見た。', '看著鎮上的「夜景。'),
                ('町の『夜景』を見た。', '看著鎮上的『夜景」。'),
                ('町の『夜景』を見た。', '看著鎮上的「夜」。'),
                ('町の『夜景』を見た。', '看著鎮上的「」。'),
                ('町で『フィオ』の評判は良い。', '鎮上「菲歐」的朋友很多。'),
                ('町の『夜景』を見た。雨が降った。', '看著鎮上的「夜景」。'),
                ('町の『夜景』と『夕景』を見た。', '看著鎮上的「夜景」。')):
            with self.subTest(source=source, text=text):
                row = tc.inspect(item(source), text)
                self.assertIn('dialogue', [f['kind'] for f in row['findings']])
                self.assertFalse(row['explained'])

    def test_mild_word_alone_cannot_cover_a_missing_restriction(self):
        for source, text in (
                ('少しだけ驚く。', '很驚訝。'),
                ('少しだけ驚く。', '有點害怕。'),
                ('少しだけ飲む。', '有些飲料。'),
                ('一人だけ怖い。', '有點害怕。'),
                ('少しだけ怖いリオ。', '有點害怕。'),
                ('少しだけ怖いリオ。', '里有點害怕。'),
                ('少しだけ怖いリオ。', '里歐有點害怕。'),
                ('少しだけ怖い。まだ行けない。', '有點害怕。'),
                ('少しだけ怖いけど君だけ行く。', '有點害怕，你去吧。')):
            with self.subTest(source=source, text=text):
                row = tc.inspect(item(source), text)
                self.assertIn('condition', [f['kind'] for f in row['findings']])
                self.assertFalse(row['explained'])

    def test_subject_needs_independent_occurrences_in_this_draft(self):
        u = segmentation.group_units([item('リオが来た。'), item('今日はリオの番だ。', 'abcd0001'),
                                     item('ちょっとだけ怖いリオ。', 'abcd0002')])[0]
        for prefix in ('里歐', '他並非', '大家都', '也許', '三人'):
            with self.subTest(prefix=prefix):
                text = segmentation.join_parts(u, [prefix+'來了。', '今天輪到'+prefix+'。', prefix+'有點害怕。'])
                row = tc.inspect(u, text)
                self.assertEqual(row['advisory'], prefix != '里歐')
                self.assertIsNone(row['semantic_verified'])
        for prefix in ('里歐', '歐娜'):
            text = segmentation.join_parts(u, ['里歐娜來了。', '今天輪到里歐娜。', prefix+'有點害怕。'])
            self.assertTrue(tc.inspect(u, text)['advisory'])

    def test_group_boundaries_other_cues_and_same_version_proofs(self):
        u = segmentation.group_units([item('皆が『得意』の表情をした。'),
                                     item('少しだけ驚く。', 'abcd0001')])[0]
        text = segmentation.join_parts(u, ['大家露出「得意」表情。', '有點驚訝。'])
        row = dict(tc.inspect(u, text), protected=False)
        self.assertEqual([e['target_cp'] for e in row['explained']],
                         [block['target_cp'] for block in row['blocks']])
        for proofs, blocked in (({}, 0), ({u['id']: dict(passed=False)}, 1)):
            summary, _ = tc.rollup({u['id']: row}, proofs)
            self.assertEqual(summary['blocked'], blocked)
            self.assertEqual(summary['verified'], 0)
        altered = tc.inspect(u, segmentation.join_parts(u, ['大家露出「得意」表情。', '驚訝。']))
        self.assertNotEqual(row['basis'], altered['basis'])
        self.assertEqual([(f['kind'], f['block']) for f in altered['findings']],
                         [('condition', 'abcd0001')])
        residue = tc.inspect(item('3人が『得意』の表情をした。'), '三人露出「得意」表情だ。')
        self.assertEqual({f['kind'] for f in residue['findings']}, {'kana', 'number'})
        self.assertEqual(residue['missing'], 1)

    def test_existing_spot_dispositions_keep_their_original_keys(self):
        u, text = item('少しだけ驚く。'), '有點驚訝。'
        original = tc.inspect(u, text)
        spot = original['explained'][0]['key']
        for action in ('clear', 'revoke'):
            decisions = {(u['id'], original['basis']): {spot: dict(action=action)}}
            row = tc.inspect(u, text, decisions=decisions)
            self.assertEqual(row['findings'][0]['key'], spot)
            self.assertEqual(row['advisory'], action == 'revoke')
            self.assertFalse(row['explained'])
