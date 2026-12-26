"""只用另寫的合成書與舊核心的人工逐處確認動作，不修改試讀本內容。"""
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / 'demo' if (ROOT / 'demo/core').is_dir() else ROOT
sys.path[:0] = [str(RUNTIME / 'core'), str(RUNTIME / 'tests')]

from reader_document import ReaderDocument
from reader_history import ReaderHistory
from reader_session import Session, prepare
from reader_term_identity import import_identities
from reader_tools import TrialTools
import person_search
from review_context import digest
from store import Store, dumps
from test_source_coverage import book


class TermIdentityTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)

    def test_absent_source_choices_and_older_reader_without_index(self):
        source = self.path / 'library.sqlite'
        with closing(sqlite3.connect(source)) as db:
            db.execute('CREATE TABLE old_book(title TEXT)')
        original = source.read_bytes()
        doc = ReaderDocument.from_paragraphs(['澪。'])
        path = self.path / 'reader.sqlite'
        with closing(ReaderHistory(path)) as h:
            h.init(doc)
            self.assertEqual(import_identities(h, source, doc), 0)
        with closing(ReaderHistory(path)) as h:
            self.assertIsNone(TrialTools(h, doc.book, 0).term_preview(0, 0, 1, 'here')['person'])
            self.assertFalse(h._db.execute("SELECT 1 FROM sqlite_master WHERE name='term_identities'").fetchone())
        self.assertEqual(source.read_bytes(), original)

    def test_sample_has_no_identity_decisions(self):
        with closing(Session(self.path / 'sample')) as session:
            start = session.request('start')['page']['text'].index('老人')
            view = session.request('termPreview', chapter=0, expected=0,
                                   start=start, end=start+2, scope='chapter')
            self.assertIsNone(view['person'])
            self.assertEqual([r['selected'] for r in view['rows']], [True, False, False])

    def test_confirmed_distinct_people_repeated_form_stale_view_and_relocation(self):
        source = self.path / 'source'
        store = Store(source)
        rows = [('秋山澪が来た。', '𠮷、澪來了。'), ('水野澪が笑った。', '澪笑了。'),
                ('秋山澪は座った。', '澪坐下。'), ('秋山澪が手を振った。', '澪揮手，澪笑了。'),
                ('秋山澪と秋山澪。', '澪。'), ('秋山澪が帰った。', '澪回去了。'),
                ('ミオが走った。', '澪跑了。')]
        with closing(store.db):
            bid = store.import_book(book(''.join(f'<p>{ja}</p>' for ja, _ in rows)), 'ja', 'source')
            units = store.units(bid, 0)['items']
            people = [dict(id=f'e{i+1}', kind='person', canonical_source=ja[:3], target='未核准候選')
                      for i, (ja, _) in enumerate(rows[:2])]
            aliases = [dict(entity_id='e1', source='ミオ', target='另一候選')]
            with store.db:
                store.db.execute('INSERT INTO chapter_reviews(id,book,snapshot,data) VALUES(?,?,?,?)',
                                 ('review', bid, '{}', dumps(dict(entity_graph=dict(entities=people, aliases=aliases)))))
                for i, (unit, (ja, zh)) in enumerate(zip(units, rows, strict=True)):
                    store.revision(unit, zh, '測試', select=True)
                    if i != 2:
                        person_search.decide(store, bid, 'review', 'e2' if i == 1 else 'e1',
                            dict(unit_id=unit['id'], view_hash=digest(ja), start_cp=0, end_cp=2 if i == 6 else 3,
                                 revision=0, action='confirm', target='澪'))
                store.db.execute("UPDATE person_occurrence_choices SET view_hash='old' WHERE unit=?",
                                 (units[5]['id'],))
        file = source / 'library.sqlite'
        original = file.read_bytes()
        path = self.path / 'trial'
        prepare(path, source, bid)
        self.assertEqual(file.read_bytes(), original)
        with closing(Session(path)) as session:
            h = session.h
            self.assertEqual(h._db.execute('SELECT count(*) FROM term_identities').fetchone()[0], 3)
            w = TrialTools(h, bid, 0)
            view = session.request('termPreview', chapter=0, expected=0, start=4, end=3, scope='chapter')
            self.assertEqual(view['person'], '秋山澪')
            first, other, unknown, *ambiguous, alias = view['rows']
            self.assertEqual(other['reason'], '對應其他人物')
            self.assertIn('水野澪', other['context'])
            self.assertEqual(w.term_preview(0, alias['start'], alias['end'], 'here')['person'], '秋山澪')
            for row in [unknown, *ambiguous]:
                self.assertIsNone(w.term_preview(0, row['start'], row['end'], 'here')['person'])
                self.assertFalse(row['selected'] or row['reason'])
            with self.assertRaises(ValueError):
                w.term_offer(0, 3, 4, 'chapter', '小澪', [first['start'], other['start']], 'wrong')
            token = w.term_offer(0, 3, 4, 'chapter', '小澪', [first['start'], unknown['start']], 'ok')
            self.assertEqual(w.inspect(token)['exceptions'][0]['reason'], '對應其他人物')
            h.commit(bid, 0, 'manual', 0, [dict(start=0, end=0, old='', replacement='前')])
            self.assertIsNone(w.term_preview(1, 4, 5, 'here')['person'])
            self.assertEqual(w.term_preview(1, other['start']+1, other['end']+1, 'here')['person'], '水野澪')
            h.commit(bid, 0, 'undo', 1, kind='undo')
            self.assertEqual(w.term_preview(2, 3, 4, 'here')['person'], '秋山澪')


if __name__ == '__main__':
    unittest.main()
