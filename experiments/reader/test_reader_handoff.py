"""只複驗 R06 交接、交接後的完整備份及回退。每例使用全新臨時目錄。"""
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from prepare_reader_trial import sample_source
import reader_handoff as handoff
from reader_backup import backup, restore
from reader_session import Session
import editions
import library_lock
import migrations
from store import Store


def contents(folder):
    return {p.relative_to(folder): sha256(p.read_bytes()).hexdigest()
            for p in folder.rglob('*') if p.is_file()}


@unittest.skipUnless(os.name == 'nt', '交接限 Windows')
class HandoffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.seed = Path(temp.name) / '原始隔離樣本'
        cls.book = sample_source(cls.seed)
        store = Store(cls.seed)
        with closing(store.db):
            preview = editions.preview(store, cls.book)
            editions.create(store, cls.book, dict(request_key='saved-frozen', draft=True,
                            preview_revision=preview['revision'], acknowledge_saved=True))
        cls.prior, = (cls.seed / 'editions').glob('*.epub')
        cls.original = contents(cls.seed)

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root, self.before, self.saved, self.old, self.new = [
            self.base / name for name in ('交接庫', '接手前', '回退前', '回退稿', '另存新版')]
        self.assertEqual(handoff.stage(self.seed, self.root), self.book)
        self.key = self.book, 0

    def tearDown(self):
        self.assertEqual(contents(self.seed), self.original)

    def upgrade(self):
        handoff.upgrade(self.root, self.book, self.before)

    def test_source_untouched_no_overwrite_busy_or_ambiguous_library(self):
        with self.assertRaisesRegex(ValueError, 'stage'):
            handoff.upgrade(self.seed, self.book, self.before)
        with self.assertRaises(ValueError):
            handoff.stage(self.seed, self.root)
        with self.assertRaises(ValueError):
            handoff.upgrade(self.root, self.book, self.root / '備份')
        with self.assertRaisesRegex(ValueError, '識別'):
            handoff.upgrade(self.root, 'other', self.before)
        # 繞過桌面啟動鎖的閒置連線也必須先關閉。
        with closing(sqlite3.connect(self.root / 'library.sqlite')):
            with self.assertRaisesRegex(ValueError, '關閉'):
                self.upgrade()
        store = Store(self.root)
        with closing(store.db):
            with self.assertRaises(ValueError):
                self.upgrade()
        (self.root / 'untracked').write_bytes(b'?')
        with self.assertRaisesRegex(ValueError, '混有'):
            self.upgrade()
        self.assertFalse(self.before.exists())
        self.assertFalse((self.root / 'book.json').exists())

    def test_no_reopening_in_last_swap_window_or_after_restart(self):
        install = handoff.install_guard

        def contend(guard, target):
            with self.assertRaises(library_lock.LibraryBusy):
                library_lock.acquire(self.root)
            with self.assertRaisesRegex(ValueError, '使用中'):
                Session(self.root)
            with self.assertRaises(sqlite3.OperationalError):
                Store(self.root)
            self.assertFalse(list(self.root.glob('library.sqlite-*')))
            install(guard, target)

        with patch.object(handoff, 'install_guard', side_effect=contend) as swap:
            self.upgrade()
            swap.assert_called_once()
        with closing(Session(self.root)) as session:
            with self.assertRaisesRegex(ValueError, '使用中'):
                Session(self.root)
            with self.assertRaisesRegex(ValueError, '使用中'):
                backup(self.root, self.saved)
            with self.assertRaisesRegex(ValueError, '使用中'):
                handoff.rollback(self.root, self.saved, self.old)
            for path in (session.owner.database, self.root / 'library.sqlite', self.root / 'book.json',
                         self.root / self.prior.relative_to(self.seed)):
                with self.subTest(name=path.name), self.assertRaises(OSError):
                    path.open('ab').close()
            session.request('start')
        # 直接呼叫舊 Store 時，失敗的建構函式不會替呼叫端釋放已取得的 SQLite 連線。
        rejected = Store.__new__(Store)
        try:
            with self.assertRaises(migrations.UnsupportedSchema):
                rejected.__init__(self.root)
        finally:
            rejected.db.close()
        with closing(Session(self.root)) as reopened:
            self.assertEqual(reopened.request('start')['book'], self.book)
        self.assertFalse(self.saved.exists())
        self.assertFalse(self.old.exists())

    def test_failure_to_swap_keeps_previous_owner_and_validated_backup(self):
        before = contents(self.root)
        with patch.object(handoff, 'install_guard', side_effect=OSError('交換失敗')):
            with self.assertRaisesRegex(OSError, '交換失敗'):
                self.upgrade()
        self.assertEqual(contents(self.root), before)
        store = Store(self.root)
        with closing(store.db):
            self.assertEqual(store.books()[0]['id'], self.book)
        restore(self.before, self.new)
        with closing(Session(self.new)) as session:
            self.assertEqual(session.h.read(*self.key).version, 0)
            self.assertEqual(len(session.h.read(*self.key).paragraphs), 44)

    def test_swapped_or_corrupt_files_cannot_restart_publish_or_restore(self):
        self.upgrade()
        another = self.base / '另一份'
        handoff.stage(self.seed, another)
        handoff.upgrade(another, self.book, self.base / '另一備份')
        shutil.copyfile(another / 'reader.sqlite', self.root / 'reader.sqlite')
        with self.assertRaisesRegex(ValueError, '紀錄與工作稿'):
            Session(self.root)
        (another / 'library.sqlite.bak').write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError, '舊庫'):
            handoff.rollback(another, self.saved, self.old)
        self.assertFalse(self.old.exists())
        (self.before / 'library.sqlite.bak').write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError, '備份'):
            restore(self.before, self.new)
        self.assertFalse(self.new.exists())

    def test_pending_then_three_to_two_keeps_every_revision_without_old_writer(self):
        self.upgrade()
        with closing(Session(self.root)) as session:
            h = session.h
            first = h.read(*self.key)
            old = '\n'.join(first.paragraphs[:3])
            h.commit(*self.key, 'group', 0, [dict(start=0, end=first.to_utf16(len(old)),
                     old=old, replacement='港口天已黑，老鐘響了。\n老人提起燈照向霧裡。')])
            changed = h.read(*self.key)
            history = h.history(*self.key)
            h.bookmark(*self.key, 1, '新書籤', 2)
            draft = [dict(start=0, end=0, old='', replacement='待決')]
            h.stage(*self.key, 'pending', 1, draft)
        for pending, reason in ((True, '暫存'), (False, '原譯對應')):
            saved = self.base / f'封存-{pending}'
            out = self.base / f'重開-{pending}'
            with self.assertRaisesRegex(ValueError, reason):
                handoff.rollback(self.root, saved, self.old)
            self.assertFalse(self.old.exists())
            restore(saved, out)
            for folder in (out, self.root):
                with closing(Session(folder)) as recovered:
                    h = recovered.h
                    self.assertEqual(h.read(*self.key), changed)
                    self.assertEqual(h.read(*self.key, 0), first)
                    self.assertEqual(h.history(*self.key), history)
                    self.assertEqual(h.bookmarks(*self.key), {'新書籤': 2})
                    self.assertEqual(bool(h.recover(*self.key)), pending)
                    if pending:
                        self.assertEqual(h.recover(*self.key)[0]['edits'], draft)
                        h.discard_seen(*self.key, 'pending', 1, draft)

    def test_plain_rollback_preserves_original_editions_and_new_history(self):
        self.upgrade()
        with closing(Session(self.root)) as session:
            h = session.h
            h.commit(*self.key, 'a', 0, [dict(start=0, end=0, old='', replacement='𠮷。')])
            h.commit(*self.key, 'b', 1, kind='undo')
            h.commit(*self.key, 'c', 2, kind='redo')
            h.bookmark(*self.key, 3, '新稿', 3)
            changed = h.read(*self.key)
            events = h.history(*self.key)
        self.assertEqual(handoff.rollback(self.root, self.saved, self.old), 1)
        with self.assertRaisesRegex(ValueError, '停用'):
            Session(self.root)
        with self.assertRaises(ValueError):
            restore(self.saved, self.old)
        with self.assertRaises(ValueError):
            restore(self.before, self.root)
        restore(self.saved, self.new)
        with closing(Session(self.new)) as session:
            self.assertEqual(session.h.read(*self.key), changed)
            self.assertEqual(session.h.history(*self.key), events)
            self.assertEqual(session.h.bookmarks(*self.key), {'新稿': 3})
        for folder in (self.root, self.saved, self.old, self.new):
            prior = self.prior.relative_to(self.seed)
            self.assertEqual(contents(folder)[prior], self.original[prior])

    def test_formal_edition_and_approval_restore_without_downgrading(self):
        self.upgrade()
        with closing(Session(self.root)) as session:
            options = dict(expected=0, formal=True, bilingual=True)
            for index in session.toc:
                plan = session.request('bookPreview', chapter=index, **options)
                session.request('chapterFinalize', chapter=index, token=plan['token'], confirmed=True, **options)
            plan = session.request('bookPreview', chapter=0, **options)
            result = session.request('bookExport', chapter=0, token=plan['token'], **options)
            published = Path(result['path'])
            data = published.read_bytes()
        with self.assertRaisesRegex(ValueError, '定案|正式成品'):
            handoff.rollback(self.root, self.saved, self.old)
        self.assertFalse(self.old.exists())
        restore(self.saved, self.new)
        for folder in (self.new, self.root):
            with closing(Session(folder)) as session:
                db = session.h._db
                self.assertEqual(db.execute('SELECT count(*) FROM reader_approvals').fetchone()[0], 2)
                row = db.execute('SELECT payload,manifest FROM reader_editions').fetchone()
                self.assertEqual(row['payload'], data)
                self.assertEqual(json.loads(row['manifest'])['approval']['token'], plan['token'])
                self.assertEqual((folder / 'editions' / published.name).read_bytes(), data)
        # 登錄後檔案未落盤可從保存的位元組補回。已有不同內容時不得覆蓋。
        published.unlink()
        backup(self.root, self.base / '補出')
        self.assertFalse(published.exists())
        self.assertEqual((self.base / '補出' / 'editions' / published.name).read_bytes(), data)
        published.write_bytes(b'different')
        with self.assertRaisesRegex(ValueError, '正式成品'):
            backup(self.root, self.base / '異常')
        self.assertEqual(published.read_bytes(), b'different')
        self.assertFalse((self.base / '異常').exists())


if __name__ == '__main__':
    unittest.main()
