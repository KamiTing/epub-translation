"""只用合成單章和固定回覆驗證 R04 的範圍與晚到判定。"""
from dataclasses import replace
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'core' if (ROOT / 'core').is_dir() else ROOT / 'demo/core'))

from reader_document import Protected, ReaderDocument, Revision
from reader_proposals import make, resolve, terms, workspace


class Proposals(unittest.TestCase):
    def setUp(self):
        self.doc = replace(ReaderDocument.from_paragraphs(['雨停。', '𠮷說。', '雨停。']),
                           book='trial', chapter=1,
                           history=(Revision('r1', 'p3', '雨歇了。', '初稿', 1.0, None),))
        self.auth = dict(id='rule', version=3, scope=['p3'])
        self.request = make(self.doc, 'model', [dict(start=12, end=9, old='雨停。')],
                            context=[(4, 8)], authority=self.auth)

    def late(self, doc, **kwargs):
        return resolve(json.loads(json.dumps(self.request)), doc, replacements=['雨歇。'],
                       authority=self.auth, **kwargs)

    def blocked(self, answer):
        self.assertEqual((answer['status'], answer['edits']), ('candidate', []))
        self.assertTrue(answer['blocked'])

    def test_relocate_only_original_occurrence(self):
        current = self.doc.replace(0, 0, '𠮷').after
        answer = self.late(current, manual=[(0, 2)])
        self.assertEqual(answer['version'], 1)
        self.assertEqual(answer['edits'], [dict(start=11, end=14, old='雨停。', replacement='雨歇。')])
        self.blocked(self.late(current.replace(11, 14, '').after))

    def test_dependencies_and_retyped_middle(self):
        for index in (6, 10):
            changed = self.doc.replace(index, index + 1, '字').after
            self.blocked(self.late(changed))
            restored = changed.replace(index, index + 1, self.doc.text[self.doc.to_codepoint(index)]).after
            self.assertEqual(restored.text, self.doc.text)
            self.blocked(self.late(restored))

    def test_insert_between_context_and_target(self):
        proposal = make(self.doc, 'model', [dict(start=10, end=11, replacement='落')],
                        context=[(9, 10)])
        changed = self.doc.replace(10, 10, '未').after
        self.blocked(resolve(proposal, changed, manual=[(10, 11)]))
        self.assertEqual(resolve(proposal, self.doc.replace(0, 0, '早').after)['status'], 'ready')

    def test_scope_and_source_are_checked_independently_of_text(self):
        for current in (replace(self.doc, book='elsewhere'), replace(self.doc, chapter=2),
                        replace(self.doc, originals=self.doc.originals[:2] +
                                (replace(self.doc.originals[2], raw_source='異本'),))):
            self.blocked(self.late(current))
        self.auth['scope'].append('p4')
        self.blocked(self.late(self.doc))
        self.assertEqual(self.request['authority']['scope'], ['p3'])

    def test_pending_protection_and_manual_only_in_range(self):
        self.blocked(self.late(self.doc, pending=True))
        for manual in ([(10, 10)], [(10, 11)], [(6, 7)]):
            self.blocked(self.late(self.doc, manual=manual))
        for kind in ('定案稿', '工作區草稿'):
            protected = replace(self.doc, protected=(Protected(8, 11, kind, whole=True),))
            self.blocked(self.late(protected))
            request = make(protected, 'model', [dict(start=9, end=12, replacement='新稿')])
            self.blocked(resolve(request, protected))
        self.assertEqual(self.late(self.doc, manual=[(0, 3)])['status'], 'ready')

    def test_reply_cannot_choose_scope_or_cross_grapheme_boundary(self):
        for bad in ([], ['甲', '乙'], ['[[abcd1234:21]]'], ['']):
            self.blocked(resolve(self.request, self.doc, replacements=bad, authority=self.auth))
        middle = make(self.doc, 'model', [dict(start=10, end=11)])
        self.blocked(resolve(middle, self.doc, replacements=['\u0301'], manual=[(9, 10)]))
        self.request['targets'][0]['start'] = 0
        self.blocked(self.late(self.doc))
        with self.assertRaises(ValueError):
            make(self.doc, 'model', [dict(start=5, end=6)])
        with self.assertRaises(ValueError):
            make(self.doc, 'model', [dict(start=0, end=3), dict(start=2, end=3)])

    def test_workspace_only_existing_unambiguous_revision(self):
        proposal = workspace(self.doc, 'r1')
        answer = resolve(proposal, self.doc.replace(0, 1, '大雨').after)
        self.assertEqual(answer['edits'],
                         [dict(start=10, end=13, old='雨停。', replacement='雨歇了。')])
        self.blocked(resolve(proposal, replace(self.doc, history=())))
        self.blocked(resolve(proposal, self.doc.replace(12, 12, '補').after))
        with self.assertRaises(ValueError):
            workspace(self.doc, 'no-such-id')
        for complex_doc in (self.doc.replace(6, 10, '合寫').after,
                            self.doc.replace(10, 10, '\n').after,
                            replace(self.doc, originals=(replace(self.doc.originals[0], unit='p3'),
                                                        *self.doc.originals[1:])),
                            replace(self.doc, history=(replace(self.doc.history[0], text='[[dcba1234:0]]'),))):
            with self.assertRaises(ValueError):
                workspace(complex_doc, 'r1')

    def test_deleted_sentence_edges_protect_adjacent_targets(self):
        doc = ReaderDocument.from_paragraphs(['𠮷。雨。風。'])
        current = doc.replace(3, 5, '').after
        for start, end in ((0, 3), (3, 5)):
            request = make(current, 'model', [dict(start=start, end=end, replacement='雨。')])
            self.blocked(resolve(request, current, manual=[(3, 3)]))
        distant = make(current, 'model', [dict(start=0, end=2, replacement='晴')])
        self.assertEqual(resolve(distant, current, manual=[(3, 3)])['status'], 'ready')
        prop = terms(current, '風', '暴風', [(3, 4)], authority=self.auth, manual=[(3, 3)])
        self.assertEqual(prop['targets'], [])
        self.assertEqual(prop['exceptions'][0]['reason'], '人工稿')

    def test_workspace_does_not_treat_a_remaining_slice_as_the_whole_unit(self):
        doc = replace(ReaderDocument.from_paragraphs(['甲。乙。']),
                      history=(Revision('prev', 'p1', '甲。舊稿。', '初稿', 1.0, None),))
        for a, b in ((0, 2), (2, 4), (1, 3)):
            partial = doc.replace(a, b, '').after
            self.assertEqual(partial.sources_for(0, 2), (doc.originals[0].source,))
            with self.assertRaisesRegex(ValueError, '完整選稿'):
                workspace(partial, 'prev')
        txt = replace(doc, originals=(replace(doc.originals[0], text='原文\n', raw_target='甲。乙。\r\n'),))
        self.assertEqual(resolve(workspace(txt, 'prev'), txt)['status'], 'ready')

    def test_terms_preview_exceptions_confirmation_and_atomicity(self):
        doc = ReaderDocument.from_paragraphs(['𠮷，澪、澪小姐、澪、澪、澪、澪、澪。'])
        positions = [(doc.to_utf16(i), doc.to_utf16(i + 1))
                     for i, char in enumerate(doc.text) if char == '澪']
        a, b = map(doc.to_codepoint, positions[4])
        doc = replace(doc, protected=(Protected(a, b, '定案稿'),))
        proposal = terms(doc, '澪', '小澪', positions[:-1], authority=self.auth,
                         manual=[positions[2]], exceptions=[positions[3]])
        self.assertEqual([e['reason'] for e in proposal['exceptions']],
                         ['其他稱謂', '人工稿', '人工例外', '定案稿', '未授權'])
        plan = resolve(proposal, doc, authority=self.auth)
        self.assertEqual((plan['status'], plan['edits']), ('confirm', []))
        self.blocked(resolve(proposal, doc, authority=self.auth, confirmed=True, manual=[positions[0]]))
        self.blocked(resolve(proposal, doc, authority=None, confirmed=True))
        plan = resolve(proposal, doc, authority=self.auth, confirmed=True)
        self.assertEqual([e['start'] for e in plan['edits']], [positions[5][0], positions[0][0]])
        result = doc
        for edit in plan['edits']:
            result = result.replace(edit['start'], edit['end'], edit['replacement']).after
        self.assertEqual(result.text, '𠮷，小澪、澪小姐、澪、澪、澪、小澪、澪。')

    def test_terms_recheck_honorific_and_do_not_expand_scope(self):
        doc = ReaderDocument.from_paragraphs(['澪，澪。'])
        proposal = terms(doc, '澪', '小澪', [(0, 1)], authority=self.auth)
        for pos, addition in ((1, '同學'), (0, '小')):
            changed = doc.replace(pos, pos, addition).after
            self.blocked(resolve(proposal, changed, authority=self.auth, confirmed=True))
        empty = terms(doc, '澪', '小澪', [(0, 4)], authority=self.auth)
        self.assertEqual(len(empty['exceptions']), 2)
        self.blocked(resolve(empty, doc, authority=self.auth, confirmed=True))

    def test_incomplete_request_and_empty_authority(self):
        del self.request['context']
        self.blocked(self.late(self.doc))
        with self.assertRaises(ValueError):
            terms(self.doc, '雨', '霧', [(0, 1)], authority={})
        with self.assertRaises(ValueError):
            terms(self.doc, '雨', '霧', [(0, True)], authority=self.auth)


if __name__ == '__main__':
    unittest.main()
