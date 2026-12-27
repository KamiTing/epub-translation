"""Repeated phrases in a disposable grouped EPUB. No model or external library."""
import copy
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'core'))
from test_independent_checks import source
import chapter_review
import combined_review
import segmentation
from store import Store, Conflict


class ParagraphPosition(unittest.TestCase):
    def prepare(self, lines):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name)
        self.addCleanup(self.store.db.close)
        book = self.store.import_book(source(['因果。', '甲の声。', '乙の声。']), 'ja')
        self.key, = [r['id'] for r in self.store.units(book,0)['items']]
        self.unit = self.store.unit(self.key)
        self.original = segmentation.join_parts(self.unit,lines)
        self.store.edit(self.key,self.original,0)
        self.snap = chapter_review.prepare(self.store,book,[0],10000,[],mode='combined',for_windows=True)
        self.src = self.snap['_sources'][self.key]
        self.patch = dict(unit_id=self.key,before='重重',after='新',reason='比對',evidence='甲の声')

    def parse(self, **fields):
        value = dict(contract_version='entity-relations-v2', outline='摘要',
                     chapters=[dict(chapter=0,summary='摘要')],entities=[],aliases=[],relations=[],
                     uncertainties=[],patches=[dict(self.patch,**fields)])
        return combined_review.parse(self.store,self.snap,value)

    def held(self, **fields):
        result = self.parse(**fields)
        self.assertFalse(result['candidates'])
        self.assertTrue(result['issues'][0]['needs_position'])

    def test_unique_local_hit_and_explicit_conflict(self):
        self.prepare(['因此','𠮷重重','重重'])
        candidate, = self.parse()['candidates']
        self.assertEqual(segmentation.split_parts(self.unit,candidate['text']),['因此','𠮷新','重重'])
        a = self.original.index('重重')
        self.assertEqual(candidate['patch_positions'],[a])
        p, = candidate['finding']['patches']
        self.assertEqual((p['start_cp'],p['end_cp']),(a,a+2))
        self.assertEqual(self.parse(occurrence=1)['candidates'][0]['text'],candidate['text'])
        self.held(occurrence=2)
        b = self.original.rindex('重重')
        self.held(start_cp=b,end_cp=b+2)
        with self.assertRaises(Conflict):
            self.parse(occurrence=1,start_cp=b,end_cp=b+2)
        self.held(evidence='の声')
        self.held(evidence='因果')
        self.held(evidence=chapter_review.units(self.snap)[self.key]['source_text'])
        self.src.pop('patch_scope')
        self.held()

    def test_ambiguous_even_with_overlapping_matches(self):
        self.prepare(['因此','重重重','重重'])
        self.held()

    def test_alignment_and_selected_version_are_required(self):
        self.prepare(['因此','重重','重重'])
        saved = self.src.pop('part_alignment')
        self.held()
        self.src['part_alignment'] = copy.deepcopy(saved)
        self.src['part_alignment']['spans'][1]['editable_cp'][1] += 1
        self.held()
        self.src['part_alignment'] = saved
        draft = chapter_review.units(self.snap)[self.key]
        for key,value in [('revision','old'),('version',0),('editable_translation','改'+self.original)]:
            old,draft[key] = draft[key],value
            self.held()
            draft[key] = old
        self.store.edit(self.key,'改'+self.original,draft['version'])
        self.held()
