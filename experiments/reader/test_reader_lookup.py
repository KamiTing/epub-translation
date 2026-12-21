"""僅用合成的不可變文件，無書庫、剪貼簿或模型。"""
from dataclasses import replace
from pathlib import Path
import json
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
CORE = ROOT / 'demo/core' if (ROOT / 'demo/core').is_dir() else ROOT / 'core'
sys.path[:0] = [str(Path(__file__).resolve().parent), str(CORE)]

from reader_document import OBJECT, ReaderDocument
from reader_lookup import lookup


class LookupTests(unittest.TestCase):
    def test_reverse_utf16_and_context(self):
        doc = ReaderDocument.from_paragraphs(['船', '𠀀海', '港'], ['前。', '海。', '後。'])
        compact = lookup(doc, 4, 2)
        self.assertEqual(compact, dict(chapter=0, version=0, start=2, end=4, before='',
                         text='海。', after='', more=True, grouped=False, missing=False))
        wide = lookup(doc, 2, 4, 1)
        self.assertEqual(json.loads(json.dumps(wide)), dict(compact, before='前。', after='後。'))
        self.assertEqual(lookup(doc, 4, 2), compact)
        self.assertEqual((lookup(doc, 0, 1, 1)['before'], lookup(doc, 6, 7, 1)['after']), ('', ''))
        self.assertEqual((doc.text, doc.version), ('船\n𠀀海\n港', 0))

    def test_validated_sentence_uses_codepoints(self):
        doc = ReaderDocument.from_paragraphs(['風'], ['𠀀雨。風。晴。'])
        p, = doc.pieces
        ref = replace(p.sources[0], start=3, end=5)
        doc = replace(doc, pieces=(replace(p, sources=(ref,)),))
        hit = lookup(doc, 0, 1, 1)
        self.assertEqual([hit[k] for k in ('before', 'text', 'after')], ['𠀀雨。', '風。', '晴。'])

    def test_join_and_rewrite_group(self):
        doc = ReaderDocument.from_paragraphs(['甲乙', '丙丁'], ['山', '海'])
        joined = doc.replace(2, 3, '').after
        self.assertEqual(lookup(joined, 1, 2)['text'], '山')
        self.assertEqual(lookup(joined, 2, 3)['text'], '海')
        rewritten = joined.replace(3, 1, '新\n句').after
        for start, end in [(1, 2), (5, 0), (3, 4)]:
            result = lookup(rewritten, start, end)
            self.assertEqual(result['text'], '山\n海')
            self.assertTrue(result['grouped'])
            self.assertEqual(result['version'], 2)
            self.assertFalse(result['more'])

    def test_duplicate_text_distinct_sources(self):
        doc = ReaderDocument.from_paragraphs(['甲', '甲'], ['同', '同'])
        self.assertEqual(lookup(doc, 0, 3)['text'], '同\n同')

    def test_no_guess_for_break_or_image(self):
        doc = ReaderDocument.from_paragraphs(['甲\n乙', '丙'])
        for start in (1, 3):
            hit = lookup(doc, start, start + 1, 1)
            self.assertEqual((hit['text'], hit['more']), ('', False))
        obj = replace(doc.pieces[0], kind='object', text=OBJECT)
        doc = replace(doc, pieces=(obj,), originals=(replace(doc.originals[0], status='missing'),))
        self.assertTrue(lookup(doc, 0, 1)['missing'])
        standalone = replace(doc, pieces=(replace(obj, sources=()),))
        self.assertEqual(lookup(standalone, 0, 1)['text'], '')

    def test_bounds_and_stale_source(self):
        doc = ReaderDocument.from_paragraphs(['𠀀e\u0301'])
        for args in ((0, 0), (1, 2), (2, 3), (-1, 4), (0, 5), (0, 2, 99), (True, 2)):
            with self.assertRaises(ValueError):
                lookup(doc, *args)
        p, = doc.pieces
        ref = p.sources[0]
        for invalid in (replace(ref, version='old'), replace(ref, end=99), replace(ref, block='?')):
            with self.assertRaises(ValueError):
                lookup(replace(doc, pieces=(replace(p, sources=(invalid,)),)), 0, 2)


if __name__ == '__main__':
    unittest.main()
