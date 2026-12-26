"""R06。只在臨時目錄操作自寫的舊工作稿、成品、試讀本和備份。"""
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from reader_backup import backup, prepare_copy, restore
from reader_history import ReaderHistory
from reader_sample import make_source
from reader_session import CORE, Session
import editions
import native_reader
from store import Store


def contents(folder):
    return {p.relative_to(folder): sha256(p.read_bytes()).hexdigest()
            for p in folder.rglob('*') if p.is_file()}


class BackupChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.sample = Path(temp.name) / 'sample'
        cls.book = make_source(cls.sample)
        store = Store(cls.sample)
        try:
            toc = native_reader.handle(store, 'books', cls.book, dict(action='toc'))
            rows = native_reader.handle(store, 'books', cls.book, dict(action='page', chapter=0))['items']
            # 舊 WPF 的 ReadingMark 欄位，以真實的章段及選稿識別建立。
            def mark(row, start):
                return dict(chapter=0, chapter_id=toc['chapters'][0]['chapter_id'], id=row['id'],
                            order=row['order'], source=False, start=start, length=2,
                            selected=row['selected'], version=row['version'], draft_version=row['draft_version'])

            first, again = mark(rows[3], 1), mark(rows[38], 0)
            cls.state = dict(position=first, marks=[first, again], vertical=True, size=23)
            cls.old_preview = editions.preview(store, cls.book)['revision']
            editions.create(store, cls.book, dict(request_key='old-frozen', draft=True,
                            preview_revision=cls.old_preview, acknowledge_saved=True))
        finally:
            store.db.close()
        (cls.sample / 'desktop-reading').mkdir()
        cls.markfile = Path('desktop-reading') / f'work-{cls.book}.json'
        (cls.sample / cls.markfile).write_text(json.dumps(cls.state), encoding='utf-8')

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.old, self.trial, self.snapshot, self.new = [base / s for s in ('舊庫', '工作稿', '備份', '還原')]
        shutil.copytree(self.sample, self.old)
        self.key = self.book, 0

    def test_once_only_join_marks_history_and_restore(self):
        before = contents(self.old)
        self.assertTrue(any(p.parent.name == 'editions' for p in before))
        prepare_copy(self.old, self.trial, self.book)
        self.assertFalse((self.trial / 'library.sqlite').exists())
        with closing(Session(self.trial)) as session:
            page = session.request('start')
            self.assertTrue(page['vertical'])
            self.assertEqual(page['size'], 23)
            h = session.h
            original = h.read(*self.key)
            self.assertEqual((len(original.originals), len(original.paragraphs)), (45, 44))
            self.assertIn('老人舉起提燈。霧的另一頭', original.text)
            seam = original.text.index('霧的另一頭')
            self.assertEqual(h.bookmarks(*self.key), {'舊書籤 1': seam + 1,
                             '舊書籤 2': original.text.rindex('鐘響了一聲。')})
            self.assertEqual(h.position(*self.key), dict(anchor=seam + 1, active=seam + 3, reading=seam + 1))
            self.assertEqual(len([r for r in original.history if r.unit == original.originals[10].unit]), 2)
            self.assertEqual(original.originals[9].protection, '定案稿')
            h.commit(*self.key, 'split', 0, [dict(start=seam, end=seam, old='', replacement='\n')])
            h.commit(*self.key, 'edit', 1, [dict(start=0, end=0, old='', replacement='𠮷。')])
            edited = h.read(*self.key)
            self.assertEqual(h.bookmarks(*self.key)['舊書籤 1'], seam + 5)
            self.assertEqual(len(edited.paragraphs), 45)
            h.bookmark(*self.key, 2, '新書籤', 3)
            history, marks = h.history(*self.key), h.bookmarks(*self.key)
            session.request('preview', chapter=0, expected=2)
        files = contents(self.trial)
        backup(self.trial, self.snapshot)
        self.assertEqual(files, contents(self.trial))
        with self.assertRaises(FileNotFoundError):
            Session(self.snapshot)
        restore(self.snapshot, self.new)
        self.assertEqual(files, contents(self.new))
        with closing(ReaderHistory(self.new / 'reader.sqlite')) as h:
            self.assertEqual(h.read(*self.key), edited)
            self.assertEqual(h.history(*self.key), history)
            self.assertEqual(h.bookmarks(*self.key), marks)
            self.assertEqual(h.read(self.book, 1).version, 0)
            h.commit(*self.key, 'restore', 2, kind='restore', target=0)
            self.assertEqual(h.read(*self.key).text, original.text)
            self.assertEqual(h.read(*self.key, 2), edited)
        with closing(Session(self.new)) as session:
            session.h.commit(*self.key, 'undo-restore', 3, kind='undo')
            self.assertEqual(session.h.read(*self.key).text, edited.text)
            self.assertEqual(session.h.bookmarks(*self.key), marks)
        self.assertEqual(before, contents(self.old))
        self.assertEqual(files, contents(self.trial))

    def test_old_core_has_no_book_to_edit_or_export_in_the_new_copy(self):
        prepare_copy(self.old, self.trial, self.book)
        with closing(Session(self.trial)) as session:
            doc = session.h.read(*self.key)
            origin = doc.originals[0]
            session.h.commit(*self.key, 'new', 0, [dict(start=0, end=0, old='', replacement='新版。')])
        backup(self.trial, self.snapshot)
        restore(self.snapshot, self.new)
        before = contents(self.new)
        # 只在這份拋棄式還原目錄誤開舊核心。Store 會另建空庫，無法看到試讀本。
        legacy = Store(self.new)
        try:
            with self.assertRaisesRegex(ValueError, '段落不存在'):
                legacy.edit(origin.unit, '舊入口另改。', origin.version)
            with self.assertRaisesRegex(ValueError, '工作專案不存在'):
                editions.create(legacy, self.book, dict(request_key='stale-preview', draft=True,
                                preview_revision=self.old_preview, acknowledge_saved=True))
        finally:
            legacy.db.close()
        self.assertEqual(set(contents(self.new)) - set(before), {Path('library.sqlite')})
        for name, digest in before.items():
            self.assertEqual(sha256((self.new / name).read_bytes()).hexdigest(), digest)
        with self.assertRaises(ValueError):
            backup(self.new, self.new.with_name('混合備份'))
        with self.assertRaisesRegex(ValueError, '過期'):
            prepare_copy(self.new, self.new.with_name('混合匯入'), self.book)

    def test_mismatched_or_unmappable_marks_do_not_publish_a_partial_trial(self):
        for change in (dict(version=9), dict(draft_version=1), dict(chapter_id='other'),
                       dict(selected='stale'), dict(source=True), dict(start=999)):
            with self.subTest(change=change):
                marks = [self.state['marks'][0], dict(self.state['marks'][1], **change)]
                (self.old / self.markfile).write_text(json.dumps(dict(self.state, marks=marks)), encoding='utf-8')
                with self.assertRaises(ValueError):
                    prepare_copy(self.old, self.trial, self.book)
                self.assertFalse(self.trial.exists())

    def test_refuse_existing_paths_and_nested_copies(self):
        prepare_copy(self.old, self.trial, self.book)
        backup(self.trial, self.snapshot)
        self.new.mkdir()
        before = contents(self.old.parent)
        for operation, args in ((prepare_copy, (self.old, self.trial, self.book)),
                                (prepare_copy, (self.old, self.old / 'nested', self.book)),
                                (backup, (self.trial, self.snapshot)), (backup, (self.trial, self.old)),
                                (restore, (self.snapshot, self.new)), (restore, (self.snapshot, self.trial)),
                                (restore, (self.snapshot, self.old / 'nested'))):
            with self.subTest(operation=operation, args=args), self.assertRaises(ValueError):
                operation(*args)
        self.assertEqual(before, contents(self.old.parent))

    def test_closed_only_and_pending_input_round_trip(self):
        if os.name == 'nt':
            legacy = Store(self.old)
            try:
                with self.assertRaisesRegex(ValueError, '關閉'):
                    prepare_copy(self.old, self.trial, self.book)
                self.assertFalse(self.trial.exists())
            finally:
                legacy.db.close()
        prepare_copy(self.old, self.trial, self.book)
        with closing(Session(self.trial)) as session:
            session.h.stage(*self.key, 'pending', 0, [dict(start=0, end=0, old='', replacement='稍後確認')])
            if os.name == 'nt':
                with self.assertRaisesRegex(ValueError, '關閉'):
                    backup(self.trial, self.snapshot)
                self.assertFalse(self.snapshot.exists())
        backup(self.trial, self.snapshot)
        restore(self.snapshot, self.new)
        with closing(Session(self.new)) as session:
            page = session.request('start')['page']
            self.assertEqual(page['version'], 0)
            self.assertEqual(page['pending'][0]['command'], 'pending')
            self.assertIsNone(session.h.get_receipt('pending'))
        (self.new / 'reader.sqlite-wal').write_bytes(b'pending')
        with self.assertRaisesRegex(ValueError, '交易日誌'):
            backup(self.new, self.new.with_name('未完成'))

    def test_failed_write_or_mismatched_book_cannot_create_a_snapshot(self):
        prepare_copy(self.old, self.trial, self.book)
        before = contents(self.trial)
        with patch('reader_backup.os.fsync', side_effect=OSError('測試寫入失敗')):
            with self.assertRaisesRegex(OSError, '測試寫入失敗'):
                backup(self.trial, self.snapshot)
        self.assertFalse(self.snapshot.exists())
        self.assertEqual(before, contents(self.trial))
        file = self.trial / 'book.json'
        file.write_text(json.dumps(dict(json.loads(file.read_bytes()), book='other')), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '試讀書目'):
            backup(self.trial, self.snapshot)
        self.assertFalse(self.snapshot.exists())

    def test_corrupt_or_incomplete_backup_is_never_published(self):
        prepare_copy(self.old, self.trial, self.book)
        backup(self.trial, self.snapshot)
        for name in ('last.json', 'reader.sqlite', 'book.json.bak'):
            with self.subTest(name=name):
                path = self.snapshot / name
                data = path.read_bytes()
                path.write_bytes(data[:-1])
                with self.assertRaisesRegex(ValueError, '備份'):
                    restore(self.snapshot, self.new)
                self.assertFalse(self.new.exists())
                path.write_bytes(data)
        (self.snapshot / 'last.json').unlink()
        with self.assertRaisesRegex(ValueError, '備份'):
            restore(self.snapshot, self.new)
        self.assertFalse(self.new.exists())

    def test_publication_resources_and_frozen_epub_are_self_contained(self):
        self.addCleanup(setattr, sys, 'path', sys.path.copy())
        sys.path.insert(0, str(CORE.parent / 'tests'))
        from test_source_coverage import book
        source = book('<p>沿著河岸。<a href="#note">注</a></p><p id="note">來信。</p>')
        store = Store(self.old)
        try:
            key = store.import_book(source, 'ja', 'source')
            for unit in store.units(key)['items']:
                store.revision(unit, unit['source_text'], '自寫試讀', select=True)
        finally:
            store.db.close()
        prepare_copy(self.old, self.trial, key)
        self.assertEqual((self.trial / 'publication.epub').read_bytes(), source)
        options = dict(chapter=0, expected=0, bilingual=True)
        with closing(Session(self.trial)) as session:
            preview = session.request('publicationPreview', **options)
            session.request('publicationExport', token=preview['token'], **options)
        backup(self.trial, self.snapshot)
        restore(self.snapshot, self.new)
        self.assertEqual(contents(self.trial), contents(self.new))
        with closing(Session(self.new)) as session:
            self.assertEqual(preview, session.request('publicationPreview', **options))
        (self.new / 'publication.epub').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, '原書資源'):
            backup(self.new, self.new.with_name('損毀'))


if __name__ == '__main__':
    unittest.main()
