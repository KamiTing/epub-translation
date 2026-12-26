"""R05 只用自寫文字、隔離試讀本和本機固定回覆。"""
from contextlib import closing
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from reader_session import Session
from reader_document import Protected, ReaderDocument
from reader_history import HistoryConflict, ReaderHistory
from reader_tools import TrialTools


class TrialChecks(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'trial'

    def seed(self, rows, sources=None, protected=()):
        self.key = 'sample', 0
        self.h = ReaderHistory(self.path / 'reader.sqlite')
        self.addCleanup(self.h.close)
        self.w = TrialTools(self.h, *self.key)
        doc = ReaderDocument.from_paragraphs(rows, sources)
        return self.h.init(replace(doc, book=self.key[0], protected=protected))

    def test_sample_batch_at_selected_occurrences_and_one_undo_after_reopen(self):
        with closing(Session(self.path)) as s:
            text = s.request('start')['page']['text']
            first, final, last = (text.index(x) for x in ('老人舉', '老人一看', '老人沒有'))
            selection = dict(chapter=0, expected=0, start=last+2, end=last)
            here = s.request('termPreview', **selection)
            self.assertEqual((here['scope'], here['person']), ('here', None))
            self.assertEqual([r['start'] for r in here['rows']], [last])
            chapter = s.request('termPreview', **selection, scope='chapter')
            self.assertEqual([(r['start'], r['selected'], r['reason']) for r in chapter['rows']],
                             [(first, False, ''), (final, False, '定案稿'), (last, True, '')])
            self.assertTrue(all('【老人】' in r['context'] for r in chapter['rows']))
            for scope, chosen in [('here', [first]), ('chapter', [first, final]),
                                  ('chapter', [last, last]), ('chapter', []), ('book', [first])]:
                with self.assertRaises(ValueError):
                    s.request('termOffer', **selection, scope=scope, selected=chosen,
                              replacement='老船長', id='bad')
            self.assertFalse(s.request('offers', chapter=0, expected=0))
            token = s.request('termOffer', **selection, scope='chapter', selected=[last, first],
                              replacement='老船長', id='two')
            args = dict(chapter=0, expected=0, id=token)
            offer = s.request('inspect', **args)
            self.assertEqual((offer['status'], offer['edits']), ('confirm', []))
            self.assertEqual([r['start'] for r in offer['current']], [first, last])
            self.assertEqual([(r['start'], r['reason']) for r in offer['exceptions']], [(final, '定案稿')])
            for confirmed in (False, 1, 'true'):
                with self.assertRaises(HistoryConflict):
                    s.request('adopt', **args, command='accept', confirmed=confirmed)
            self.assertEqual(s.request('page', chapter=0)['text'], text)
            position = dict(anchor=last+2, active=last, reading=last, relative=0.4)
            s.request('position', chapter=0, expected=0, position=position, vertical=True, size=22)
            receipt = s.request('adopt', **args, command='accept', confirmed=True)
            self.assertEqual(s.request('adopt', **args, command='accept', confirmed=True), receipt)
            self.assertEqual(receipt['position'], dict(anchor=last+4, active=last+1, reading=last+1,
                                                       relative=0.4))
            self.assertEqual((receipt['actor'], receipt['version']), ('terms', 1))
        with closing(Session(self.path)) as s:
            page = s.request('start')['page']
            self.assertEqual(page['text'], text[:first]+'老船長'+text[first+2:last]+'老船長'+text[last+2:])
            s.request('commit', chapter=0, change=dict(command='back', expected=1, kind='undo'))
            page = s.request('page', chapter=0)
            self.assertEqual((page['version'], page['position'], page['text']), (2, position, text))
            self.assertFalse(s.request('offers', chapter=0, expected=2))
            self.assertFalse(s.request('resume', chapter=0, expected=2)['protected'])

    def test_session_fixed_reply_wait_cancel_and_recover(self):
        with closing(Session(self.path)) as s:
            page = s.request('start')['page']
            phrase = '「等雨停了，\n就把藍色的門打開吧。」'
            i = page['text'].index(phrase)
            span = dict(chapter=0, expected=0, start=i+len(phrase), end=i)
            view = s.request('modelPreview', **span)
            self.assertEqual((view['available'], view['old'], view['context']), (True, phrase, ''))
            self.assertEqual(view['source'], '「雨がやんだら、\n青い扉を開けてね」')
            self.assertIn('不外送', view['service'])
            self.assertFalse(s.request('offers', chapter=0, expected=0))
            s.request('modelRequest', **span, id='no')
            s.request('dismiss', chapter=0, expected=0, id='no')
            s.request('modelRequest', **span, id='yes')
        with closing(Session(self.path)) as s:
            self.assertEqual(s.request('start')['page'], page)
            waiting, = s.request('offers', chapter=0, expected=0)
            self.assertEqual((waiting['id'], waiting['status'], waiting['reply']), ('yes', 'waiting', None))
            with self.assertRaises(HistoryConflict):
                s.request('modelReply', chapter=1, expected=0, id='yes')
            late = s.request('modelReply', chapter=0, expected=0, id='no')
            self.assertEqual((late['status'], late['reply']), ('dismissed', None))
            with self.assertRaises(HistoryConflict):
                s.request('adopt', chapter=0, expected=0, command='bad', id='no', confirmed=True)
            reply = s.request('modelReply', chapter=0, expected=0, id='yes')
            self.assertEqual(reply['reply'], ['「雨一停，\n就打開那扇藍門吧。」'])
            self.assertEqual(reply['edits'][0]['start'], i)
            self.assertEqual(s.request('page', chapter=0), page)

    def test_late_reply_follows_second_occurrence_across_unrelated_utf16_edit(self):
        doc = self.seed(['風停了。', '風停了。'], ['風がやんだ。'] * 2)
        token = self.w.model_request(0, 9, 5, 'second')
        with self.assertRaises(HistoryConflict):
            self.w.model_request(0, 0, 4, token)
        with self.assertRaises(HistoryConflict):
            self.w.receive_model(token, ['不同回覆'])
        change = [dict(start=0, end=0, old='', replacement='𠮷')]
        self.h.stage(*self.key, 'draft', 0, change)
        self.assertEqual(self.w.receive_model(token)['status'], 'candidate')
        with self.assertRaises(HistoryConflict):
            self.w.adopt(token, 0, 'blocked', confirmed=True)
        self.h.commit(*self.key, 'draft', 0, change)
        view = self.w.receive_model(token)
        self.assertEqual((view['targets'][0]['start'], view['edits'][0]['start']), (5, 7))
        self.assertEqual(self.h.read(*self.key).text, '𠮷' + doc.text)
        with self.assertRaises(HistoryConflict):
            self.w.adopt(token, 0, 'old', confirmed=True)
        self.w.adopt(token, 1, 'take', confirmed=True)
        self.assertEqual(self.h.read(*self.key).text, '𠮷風停了。\n風歇了。')
        self.assertEqual(self.w.receive_model(token)['status'], 'applied')

    def test_short_reply_discloses_and_rechecks_the_exact_context(self):
        self.seed(['老人舉起提燈。'], ['老人はランタンを掲げた。'])
        view = self.w.model_preview(0, 6, 4)
        self.assertEqual((view['old'], view['context']), ('提燈', '老人舉起提燈。'))
        token = self.w.model_request(0, 4, 6, 'lamp')
        self.h.commit(*self.key, 'prefix', 0, [dict(start=4, end=4, old='', replacement='手')])
        reply = self.w.receive_model(token)
        self.assertEqual((reply['status'], reply['reply'], reply['edits']), ('candidate', ['手提燈'], []))
        self.assertFalse(self.w.model_preview(1, 5, 7)['available'])
        with self.assertRaises(HistoryConflict):
            self.w.adopt(token, 1, 'stale', confirmed=True)
        self.assertEqual(self.h.read(*self.key).text, '老人舉起手提燈。')

    def test_wrong_source_or_protected_text_cannot_start_fixed_request(self):
        self.seed(['風停了。', '風停了。'], ['別の文章。', '風がやんだ。'],
                  (Protected(5, 9, '鎖定稿', whole=True),))
        for start in (0, 5):
            self.assertFalse(self.w.model_preview(0, start, start+4)['available'])
            with self.assertRaises(ValueError):
                self.w.model_request(0, start, start+4, 'forbidden')
        with self.assertRaises(ValueError):
            self.w.model_preview(0, 1, 1)
        self.assertFalse(self.w.candidates(0))

    def test_exceptions_and_conflicting_edit_block_entire_batch(self):
        doc = self.seed(['𠮷、澪、阿澪、澪小姐、澪、澪、雪。'])
        joins = [doc.to_utf16(i) for i, c in enumerate(doc.text) if c == '澪']
        start, *_, end = joins
        i = doc.to_utf16(doc.text.index('雪'))
        self.h.commit(*self.key, 'manual', 0, [dict(start=i, end=i+1, old='雪', replacement='澪')])
        rows = self.w.term_preview(1, start, start+1, 'chapter')['rows']
        self.assertEqual([r['reason'] for r in rows], ['', '其他稱謂', '其他稱謂', '', '', '人工稿'])
        for bad in ([True], [start, i], [start, joins[1]], [start+1]):
            with self.assertRaises(ValueError):
                self.w.term_offer(1, start, start+1, 'chapter', '小澪', bad, 'invalid')
        token = self.w.term_offer(1, start, start+1, 'chapter', '小澪', [start, end], 'batch')
        self.assertEqual([r['reason'] for r in self.w.inspect(token)['exceptions']],
                         ['其他稱謂', '其他稱謂', '人工例外', '人工稿'])
        self.h.commit(*self.key, 'change', 1, [dict(start=end, end=end+1, old='澪', replacement='凜')])
        self.assertEqual(self.w.inspect(token)['status'], 'candidate')
        with self.assertRaises(HistoryConflict):
            self.w.adopt(token, 2, 'invalid', confirmed=True)
        self.assertEqual(self.h.read(*self.key).text, '𠮷、澪、阿澪、澪小姐、澪、凜、澪。')

    def test_term_authority_is_bound_to_one_offer_and_revocation_is_durable(self):
        self.seed(['澪、澪。'])
        token = self.w.term_offer(0, 0, 1, 'here', '小澪', [0], 'one')
        key, = self.h._db.execute('SELECT scope FROM authorities').fetchone()
        with self.assertRaises(HistoryConflict):
            self.w.terms(0, key, [(2, 3)])
        with self.assertRaises(HistoryConflict):
            self.w.request_model(0, [(0, 1)], scope=key)
        self.w.set_authority(key, None)
        with self.assertRaises(HistoryConflict):
            self.w.term_offer(0, 0, 1, 'here', '小澪', [0], token)
        self.assertEqual(self.w.inspect(token)['status'], 'candidate')
        self.w.dismiss(token, 0)
        self.assertFalse(self.w.candidates(0))
        with self.assertRaises(HistoryConflict):
            self.w.adopt(token, 0, 'forbidden', confirmed=True)

    def test_overlaps_and_partial_graphemes_are_not_batched(self):
        self.seed(['哈哈哈、e、e\u0301。'])
        overlaps = self.w.term_preview(0, 1, 3, 'chapter')['rows']
        self.assertEqual(len(overlaps), 2)
        self.assertTrue(all('重疊' in r['reason'] and not r['selected'] for r in overlaps))
        here, = self.w.term_preview(0, 1, 3, 'here')['rows']
        self.assertTrue(here['selected'])
        rows = self.w.term_preview(0, 4, 5, 'chapter')['rows']
        self.assertEqual([r['reason'] for r in rows], ['', '不完整字素'])

    def test_confirm_relocates_only_the_original_hits_and_rechecks_new_overlap(self):
        self.seed(['澪、哈哈。澪。'])
        names = self.w.term_offer(0, 0, 1, 'chapter', '凜', [0, 5], 'names')
        laugh = self.w.term_offer(0, 2, 4, 'chapter', '呵呵', [2], 'laugh')
        self.h.commit(*self.key, 'extend', 0, [
            dict(start=2, end=2, old='', replacement='哈'),
            dict(start=0, end=0, old='', replacement='𠮷澪。')])
        self.assertEqual(self.w.inspect(laugh)['status'], 'candidate')
        view = self.w.inspect(names)
        self.assertEqual([r['start'] for r in view['current']], [4, 10])
        self.w.adopt(names, 1, 'checked', confirmed=True)
        self.assertEqual(self.h.read(*self.key).text, '𠮷澪。凜、哈哈哈。凜。')
        self.h.commit(*self.key, 'undo', 2, kind='undo')
        self.assertEqual(self.h.read(*self.key).text, '𠮷澪。澪、哈哈哈。澪。')

    def test_insertion_on_final_boundary_fails_at_comparison(self):
        self.seed(['甲澪。'], protected=(Protected(0, 1, '定案稿', whole=True),))
        token = self.w.term_offer(0, 1, 2, 'here', '小澪', [1], 'prefix')
        view = self.w.inspect(token)
        self.assertEqual(view['status'], 'candidate')
        self.assertIn('定案稿', view['blocked'][0])
        self.assertEqual(self.h.read(*self.key).text, '甲澪。')

    def test_adjacent_selection_and_reading_do_not_expand_into_a_change(self):
        self.seed(['甲澪乙。'])
        for n, (a, b, after_a, after_b) in enumerate([(0, 1, 0, 1), (3, 2, 4, 3), (2, 1, 3, 1)]):
            v = 2*n
            self.h.save_position(*self.key, v, dict(anchor=a, active=b, reading=2))
            token = self.w.term_offer(v, 1, 2, 'here', '小凜', [1], f'one-{n}')
            receipt = self.w.adopt(token, v, f'take-{n}', confirmed=True)
            self.assertEqual(receipt['position'], dict(anchor=after_a, active=after_b, reading=3))
            self.h.commit(*self.key, f'undo-{n}', v+1, kind='undo')


if __name__ == '__main__':
    unittest.main()
