import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core'))
from source_index import build
from person_context import attach
from term_analysis import occurrences

class SourceIndexTests(unittest.TestCase):
    def test_persistent_lexemes_reuse_source_but_not_changed_view_or_book(self):
        import sqlite3
        from types import SimpleNamespace
        from unittest.mock import patch
        import source_index
        store=SimpleNamespace(db=sqlite3.connect(':memory:'))
        unit={'unit_id':'u','chapter':0,'source_sha256':'hash','source_text':'シゲさんとアルヴェリア。'}
        lookup=lambda u:source_index.cached_extract(store,'book',u)
        try:
            first=build([unit],extractor=lookup)
            with patch.object(source_index,'extract',side_effect=AssertionError('不得重新掃描相同原文')):
                self.assertEqual(first,build([dict(unit,translation='另一份譯稿')],extractor=lookup))
            build([dict(unit,source_text='シゲさん。')],extractor=lookup)
            source_index.cached_extract(store,'another',unit)
            self.assertEqual(store.db.execute('SELECT COUNT(*) FROM source_lexemes').fetchone()[0],3)
        finally:store.db.close()
    def test_plain_translation_needs_no_names_signal_to_find_source_clues(self):
        raw='シゲさんは《蒼穹の雫》を持ち、アルヴェリアへ向かった。シゲさんは図書館に寄った。'
        unit={'unit_id':'u','chapter':0,'source_sha256':'h','source_text':raw,'revision':'r'}
        clues,positions=build([unit])
        by_source={r['source']:r for r in clues['items']}
        for surface in ('シゲ','シゲさん','蒼穹の雫','アルヴェリア'):self.assertIn(surface,by_source)
        self.assertNotIn('図書館',by_source)
        self.assertEqual(by_source['シゲ']['frequency'],2)
        for candidate in clues['items']:
            for hit in positions[candidate['id']]:self.assertEqual(raw[hit['start_cp']:hit['end_cp']],candidate['source'])
        snap={'terms':[],'draft_chapters':[{'chapter':0,'units':[unit]}],'_sources':{'u':{'text':raw,'source_sha256':'h'}}}
        attach(None,None,snap,'understand')
        self.assertTrue(snap['person_context']['name_forms'])
        self.assertTrue(all(f['approval']=='candidate' and f['target'] is None and f['entity_ref'] is None for f in snap['person_context']['name_forms']))
        read=occurrences(snap,by_source['シゲ']['id'])
        self.assertEqual(len(read['occurrences']),2)
    def test_common_katakana_is_only_a_clue_and_omission_is_explicit(self):
        unit={'unit_id':'u','chapter':0,'source_text':'テーブルとコップ。アルヴェリア。'}
        clues,positions=build([unit],limit=1)
        self.assertEqual(clues['omitted'],2)
        self.assertEqual(clues['items'][0]['status'],'unverified_surface')
        self.assertEqual(len(positions),1)

if __name__=='__main__':unittest.main()
