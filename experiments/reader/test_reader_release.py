"""只檢查 R06 新增的出版關卡，以自寫雙章試讀本操作。"""
from contextlib import closing
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from prepare_reader_trial import create, sample_source
from reader_history import HistoryConflict
from reader_session import Session, prepare


def opts(chapter=0, version=0, *, formal=True, bilingual=False):
    return dict(chapter=chapter, expected=version, formal=formal, bilingual=bilingual)


def edit(session, chapter, version, old, replacement):
    doc = session.h.read(session.book, chapter, version)
    start = doc.text.index(old)
    change = dict(start=doc.to_utf16(start), end=doc.to_utf16(start+len(old)), old=old,
                  replacement=replacement)
    session.request('commit', chapter=chapter, change=dict(
        command=f'edit-{chapter}-{version}', expected=version, edits=[change]))


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_partial_contents_cannot_be_exported_as_the_whole_book(self):
        seed = self.root / 'source'
        book = sample_source(seed)
        prepare(self.root / 'sample', seed, book, [0])
        with closing(Session(self.root / 'sample')) as s:
            with self.assertRaisesRegex(ValueError, '整書範圍'):
                s.request('bookPreview', **opts(formal=False))

    def test_trial_is_distinct_and_cannot_be_promoted(self):
        with closing(Session(self.root / 'trial')) as s:
            trial = opts(formal=False)
            plan = s.request('bookPreview', **trial)
            edition = s.request('bookExport', token=plan['token'], **trial)
            with ZipFile(edition['path']) as z:
                meta, = [p for p in z.namelist() if p.endswith('.opf')]
                self.assertIn('試閱', z.read(meta).decode('utf8'))
            with self.assertRaises(HistoryConflict):
                s.request('bookExport', token=plan['token'], **opts())
            self.assertFalse(s.request('bookPreview', **opts())['canExport'])
            self.assertEqual(s.h._db.execute('SELECT COUNT(*) FROM reader_editions').fetchone()[0], 0)

    @unittest.skipUnless(os.name == 'nt', '交接限 Windows')
    def test_unresolved_source_can_only_produce_a_marked_trial(self):
        with closing(Session(create(self.root / 'blocked', unresolved=True))) as s:
            p = s.request('bookPreview', **opts())
            self.assertFalse(p['canExport'])
            self.assertFalse(p['chapters'][0]['canFinalize'])
            self.assertIn('否定或限制', ' '.join(p['blockers']))
            with self.assertRaises(HistoryConflict):
                s.request('chapterFinalize', confirmed=True, token=p['token'], **opts())
            self.assertTrue(s.request('bookPreview', **opts(formal=False))['canExport'])

    @unittest.skipUnless(os.name == 'nt', '交接限 Windows')
    def test_scope_approval_reuse_and_changes_across_chapters(self):
        with closing(Session(create(self.root / 'gate'))) as s:
            p = s.request('bookPreview', **opts())
            with self.assertRaises(ValueError):
                s.request('chapterFinalize', token=p['token'], **opts())
            with self.assertRaises(HistoryConflict):
                s.request('chapterFinalize', confirmed=True, token=p['token'], **opts(1))
            for i in (0, 1):
                p = s.request('bookPreview', **opts(i))
                s.request('chapterFinalize', confirmed=True, token=p['token'], **opts(i))
            p = s.request('bookPreview', **opts())
            self.assertTrue(p['canExport'])
            original = s.request('bookExport', token=p['token'], **opts())
            self.assertEqual(original, s.request('bookExport', token=p['token'], **opts(1)))
            data = Path(original['path']).read_bytes()
            with self.assertRaises(HistoryConflict):
                s.request('bookExport', token=p['token'], **opts(bilingual=True))
            edit(s, 1, 0, '\n', '')
            with self.assertRaises(HistoryConflict):
                s.request('bookExport', token=p['token'], **opts())
            self.assertEqual(s.request('bookPreview', **opts())['finalized'], 2)
            edit(s, 1, 1, '書房', '書齋')
            pending = s.request('bookPreview', **opts())
            self.assertEqual([r['finalized'] for r in pending['chapters']], [True, False])
            self.assertFalse(pending['canExport'])
            edit(s, 1, 2, '書齋', '書斎です')
            self.assertIn('日文', ' '.join(s.request('bookPreview', **opts())['blockers']))
            edit(s, 1, 3, '門後是那間令人懷念的書斎です。', '……')
            self.assertIn('標點', ' '.join(s.request('bookPreview', **opts())['blockers']))
            self.assertEqual(Path(original['path']).read_bytes(), data)
            self.assertEqual(s.h._db.execute('SELECT COUNT(*) FROM reader_editions').fetchone()[0], 1)
