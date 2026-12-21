"""R03 存檔測試。只使用自寫字句和獨立暫存目錄。"""
from dataclasses import replace
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'core' if (ROOT / 'core').is_dir() else ROOT / 'demo/core'))

from reader_document import ReaderDocument, Protected, Revision, LINE
from reader_history import HistoryConflict, ReaderHistory


def item(start, end, old, replacement):
    return dict(start=start, end=end, old=old, replacement=replacement)


class JournalTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'drafts.sqlite'
        self.h = ReaderHistory(self.path)
        self.addCleanup(lambda: self.h.close())
        self.doc = replace(ReaderDocument.from_paragraphs(['甲乙', '丙丁', '戊己', '定案']),
                           book='book', chapter=3, protected=(Protected(9, 11, '定案', whole=True),),
                           history=(Revision('v', 'p1', '舊稿', '人工', 2.0, None),))
        self.key = self.doc.book, self.doc.chapter
        self.h.init(self.doc)

    def reopen(self):
        self.h.close()
        self.h = ReaderHistory(self.path)
        return self.h.read(*self.key)

    def test_page_holds_one_snapshot_across_connections(self):
        # 僅在此暫存庫使用 WAL，讓第二條連線在第一條讀取途中確實完成提交。
        self.h._db.execute('PRAGMA journal_mode=WAL')
        other = ReaderHistory(self.path)
        self.addCleanup(other.close)
        self.h.bookmark(*self.key, 0, '續讀', 1)
        self.h.stage(*self.key, 'edit', 0, [item(0, 0, '', '新')])
        pending = self.h.recover(*self.key)
        state = self.h.state(*self.key)
        load = self.h._load

        def interleave(*args):
            doc = load(*args)
            other.commit(**pending[0])
            return doc

        with patch.object(self.h, '_load', interleave):
            self.assertEqual(self.h.page(*self.key), (self.doc, state, {'續讀': 1}, pending))
        doc, state, marks, pending = self.h.page(*self.key)
        self.assertEqual((doc.version, state['version'], marks, pending), (1, 1, {'續讀': 2}, []))
        self.assertEqual(state, other.state(*self.key))

    def test_discard_seen_rejects_changed_and_committed_draft(self):
        other = ReaderHistory(self.path)
        self.addCleanup(other.close)
        edits = [item(0, 0, '', '一')]
        self.h.stage(*self.key, 'draft', 0, edits)
        seen, = self.h.recover(*self.key)
        other.stage(*self.key, 'draft', 0, edits + [item(1, 1, '', '二')])
        with self.assertRaises(HistoryConflict):
            self.h.discard_seen(**seen)
        extended, = self.h.recover(*self.key)
        self.assertEqual(len(extended['edits']), 2)
        receipt = other.commit(**extended)
        with self.assertRaises(HistoryConflict):
            self.h.discard_seen(**extended)
        self.assertEqual(self.h.get_receipt('draft'), receipt)
        self.h.stage(*self.key, 'stale', 0, edits)
        stale, = self.h.recover(*self.key)
        self.h.discard_seen(**stale)
        self.assertFalse(other.recover(*self.key))

    def test_cross_paragraph_and_historical_restore(self):
        h = self.h
        h.bookmark(*self.key, 0, '乙前', 1, 'left')
        h.bookmark(*self.key, 0, '丙前', 3)
        h.bookmark(*self.key, 0, '己後', 8)
        before = dict(anchor=7, active=1, reading=3, relative=0.33)
        after = dict(anchor=6, active=6, reading=2, relative=0.1)
        h.commit(*self.key, 'paste', 0, [item(1, 7, '乙\n丙丁\n戊', '新句\n下句')],
                 before=before, after=after)
        new = self.reopen()
        self.assertEqual(new.paragraphs, ('甲新句', '下句己', '定案'))
        self.assertEqual(new.history, self.doc.history)
        self.assertEqual(new.protected[0].start, 8)
        self.assertEqual(new.alignment(1, 3), new.alignment(4, 6))
        self.assertEqual([s.block for s in new.sources_for(4, 6)], ['p1', 'p2', 'p3'])
        self.assertEqual(self.h.bookmarks(*self.key), {'乙前': 1, '丙前': 6, '己後': 7})
        self.assertEqual(self.h.position(*self.key), after)
        self.h.commit(*self.key, 'undo', 1, kind='undo')
        old = self.reopen()
        self.assertEqual((old.pieces, old.protected), (self.doc.pieces, self.doc.protected))
        self.assertEqual(self.h.position(*self.key), before)
        self.assertEqual(self.h.bookmarks(*self.key)['丙前'], 3)
        self.h.commit(*self.key, 'redo', 2, kind='redo')
        self.assertEqual(self.reopen().pieces, new.pieces)
        self.h.bookmark(*self.key, 3, '乙前', None)
        self.h.bookmark(*self.key, 3, '新的書籤', 6)
        self.h.commit(*self.key, 'restore', 3, kind='restore', target=0)
        self.assertEqual(self.reopen().pieces, old.pieces)
        self.assertEqual(self.h.bookmarks(*self.key), {'丙前': 3, '己後': 8, '新的書籤': 7})
        self.h.commit(*self.key, 'restore.undo', 4, kind='undo')
        self.assertEqual(self.reopen().pieces, new.pieces)
        self.assertEqual(self.h.position(*self.key), after)
        self.assertTrue(self.h.state(*self.key)['canRedo'])
        self.assertEqual([r['version'] for r in self.h.history(*self.key)], [5, 4, 3, 2, 1, 0])

    def test_continuous_input_redo_and_branch(self):
        edits = [item(1, 1, '', '𠀀'), item(3, 3, '', 'A'), item(4, 4, '', '\u0301')]
        self.h.commit(*self.key, '1', 0, edits)
        self.assertEqual(self.reopen().text, '甲𠀀Á乙\n丙丁\n戊己\n定案')
        self.h.commit(*self.key, '2', 1, [item(5, 5, '', LINE)])
        self.assertEqual((self.reopen().text_version, self.h.read(*self.key).layout_version), (1, 1))
        for v, kind, prefix in [(2, 'undo', '甲𠀀Á乙'), (3, 'undo', '甲乙'),
                                (4, 'redo', '甲𠀀Á乙'), (5, 'redo', '甲𠀀Á' + LINE + '乙'),
                                (6, 'undo', '甲𠀀Á乙')]:
            self.h.commit(*self.key, str(v+1), v, kind=kind)
            self.assertEqual(self.reopen().paragraphs[0], prefix)
        self.h.commit(*self.key, 'branch', 7, [item(1, 3, '𠀀', '換')])
        with self.assertRaises(ValueError):
            self.h.commit(*self.key, 'again', 8, kind='redo')
        self.assertFalse(self.h.state(*self.key)['canRedo'])
        self.assertEqual(self.h.read(*self.key, 2).paragraphs[0], '甲𠀀Á' + LINE + '乙')

    def test_recover_and_check_lost_reply(self):
        cmd = dict(book='book', chapter=3, command='write', expected=0,
                   edits=[item(0, 0, '', '一')])
        self.h.stage(**cmd)
        cmd['edits'].append(item(1, 1, '', '二'))
        self.h.stage(**cmd)
        with self.assertRaises(HistoryConflict):
            self.h.stage(**dict(cmd, edits=cmd['edits'][:1]))
        self.assertEqual(self.reopen(), self.doc)
        self.assertIsNone(self.h.get_receipt('write'))
        pending, = self.h.recover(*self.key)
        self.assertEqual(pending['edits'], cmd['edits'])
        self.h.commit(**pending)  # 模擬使用者確認後提交，刻意丟棄回覆
        self.assertEqual(self.reopen().version, 1)
        self.assertFalse(self.h.recover(*self.key))
        receipt = self.h.get_receipt('write')
        self.assertEqual(receipt['version'], 1)
        self.h.commit(*self.key, 'later', 1, [item(0, 1, '一', '三')])
        self.assertEqual(self.h.commit(**cmd), receipt)  # 晚到的同一命令不再寫入
        self.assertEqual(self.reopen().version, 2)
        with self.assertRaises(HistoryConflict):
            self.h.commit(**dict(cmd, expected=2))
        self.assertEqual(len(self.h.history(*self.key)), 3)

    def test_abort_after_insert_rolls_back_receipt_and_text(self):
        cmd = dict(book='book', chapter=3, command='fail', expected=0, edits=[item(0, 0, '', '甲')])
        self.h.stage(**cmd)
        self.h.bookmark(*self.key, 0, '續讀', 4)
        self.h._db.execute("""CREATE TEMP TRIGGER stop_write AFTER UPDATE ON live
                             BEGIN SELECT RAISE(ABORT, 'interrupted'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.h.commit(**cmd)
        self.assertEqual(self.reopen(), self.doc)
        self.assertIsNone(self.h.get_receipt('fail'))
        self.assertEqual(self.h.bookmarks(*self.key)['續讀'], 4)
        self.assertEqual(self.h.recover(*self.key)[0]['command'], 'fail')
        self.h.discard('fail')
        self.assertFalse(self.h.recover(*self.key))

    def test_other_writer_and_wrong_text(self):
        second = ReaderHistory(self.path)
        self.addCleanup(second.close)
        self.assertEqual(second.read(*self.key), self.doc)
        second.stage(*self.key, 'late', 0, [item(0, 1, '甲', '乙')])
        self.h.commit(*self.key, 'first', 0, [item(0, 1, '甲', '辛')])
        with self.assertRaises(HistoryConflict):
            second.commit(**second.recover(*self.key)[0])
        self.assertEqual(second.read(*self.key).text[0], '辛')
        with self.assertRaises(HistoryConflict):
            second.save_position(*self.key, 0, dict(anchor=1, active=1, reading=0))
        with self.assertRaises(HistoryConflict):
            second.commit(*self.key, 'wrong', 1, [item(0, 1, '甲', '乙')])
        with self.assertRaises(HistoryConflict):
            second.init(replace(self.doc, protected=()))
        self.assertEqual(second.init(self.doc).version, 1)
        self.assertEqual(len(second.recover(*self.key)), 1)

    def test_protection_and_invalid_offsets_rollback_whole_group(self):
        for last in [item(1, 1, '', '切開代理對'), item(11, 13, '定案', ''),
                     item(3, 3, '', '\ufffc'), item(2, 3, '錯', '正')]:
            with self.assertRaises(ValueError):
                self.h.commit(*self.key, 'fail', 0, [item(0, 0, '', '😀'), last])
        self.assertEqual(self.reopen(), self.doc)

    def test_chapter_isolation_and_old_join(self):
        key = 'book', 4
        joined = self.doc.replace(2, 3, '').after
        self.h.init(replace(joined, chapter=4, version=0, layout_version=0))
        self.h.commit(*key, 'enter', 0, [item(2, 2, '', '\n')])
        self.assertEqual(self.reopen(), self.doc)
        new = self.h.read(*key)
        self.assertEqual(new.paragraphs, self.doc.paragraphs)
        self.assertEqual((new.text_version, new.layout_version), (0, 1))
        self.assertEqual([s.block for s in new.sources_for(3, 5)], ['p2'])
        self.h.save_position(*key, 1, dict(anchor=-1, active=-1, reading=5))
        self.reopen()
        self.assertEqual(self.h.position(*key), dict(anchor=-1, active=-1, reading=5))
        with self.assertRaises(HistoryConflict):
            self.h.commit(*self.key, 'enter', 0, [item(2, 2, '', '\n')])

    def test_periodic_snapshot_and_tail(self):
        for i in range(35):
            self.h.commit(*self.key, str(i), i, [item(i, i, '', '字')])
        self.assertEqual(self.reopen().text, '字'*35 + self.doc.text)
        versions = self.h._db.execute('SELECT version FROM events WHERE snapshot IS NOT NULL')
        self.assertEqual([r[0] for r in versions], [0, 32])
        self.assertEqual(self.h.read(*self.key, 31).text, '字'*31 + self.doc.text)
        self.h.commit(*self.key, 'jump', 35, kind='restore', target=7)
        self.h.commit(*self.key, 'type', 36, [item(0, 0, '', '新')])
        self.assertEqual(self.reopen().text, '新' + '字'*7 + self.doc.text)

    def test_redo_mark_inside_one_fragment(self):
        key = 'book', 4
        self.h.init(replace(ReaderDocument.from_paragraphs(['甲乙丙丁戊']), book='book', chapter=4))
        self.h.bookmark(*key, 0, '左', 2, 'left')
        self.h.bookmark(*key, 0, '右', 2, 'right')
        self.h.commit(*key, 'rewrite', 0, [item(1, 4, '乙丙丁', '換')])
        self.assertEqual(self.h.bookmarks(*key), {'左': 1, '右': 2})
        self.h.commit(*key, 'undo', 1, kind='undo')
        self.assertEqual(self.h.bookmarks(*key), {'左': 2, '右': 2})
        self.h.commit(*key, 'redo', 2, kind='redo')
        self.assertEqual(self.h.bookmarks(*key), {'左': 1, '右': 2})

    def test_incremental_boundaries_equal_fresh_index(self):
        key = 'book', 4
        original = replace(ReaderDocument.from_paragraphs(['前', 'a', '👩💻', '🇹', '🇼', '後']),
                           book='book', chapter=4)
        doc = self.h.init(original)
        edits = []
        for old, new in [('a', 'a\u0301'), ('👩', '👩\u200d'), ('🇹\n🇼', '🇹🇼'),
                         ('前\n', ''), ('後', '\t' + LINE + '𠀀\n'), ('\n', '\n\n')]:
            a = doc.text.index(old)
            start, end = doc.to_utf16(a), doc.to_utf16(a + len(old))
            edits.append(item(start, end, old, new))
            change = doc.replace(start, end, new)
            doc = change.after
            fresh = replace(doc)  # 以同一份片段從頭重算所有字素和代理對
            self.assertEqual((doc._edges, doc._utf16), (fresh._edges, fresh._utf16))
            self.assertEqual(change.inverse_range(), replace(change, after=fresh).inverse_range())
        self.h.commit(*key, 'unicode', 0, edits)
        committed = self.h.read(*key)
        self.assertEqual(committed.text, doc.text)
        self.reopen()
        self.h.commit(*key, 'back', 1, kind='undo')
        self.assertEqual(self.h.read(*key).pieces, original.pieces)
        self.h.commit(*key, 'forward', 2, kind='redo')
        self.reopen()
        replay = self.h.read(*key)
        self.assertEqual(replay.pieces, committed.pieces)
        self.assertEqual((replay._edges, replay._utf16), (fresh._edges, fresh._utf16))

    def test_refuse_unrelated_database(self):
        other = self.path.with_name('other.sqlite')
        db = sqlite3.connect(other)
        db.execute('CREATE TABLE sentinel (x)')
        db.close()
        raw = other.read_bytes()
        with self.assertRaises(ValueError):
            ReaderHistory(other)
        self.assertEqual(other.read_bytes(), raw)
        with self.assertRaises(ValueError):
            ReaderHistory(self.path.with_name('library.sqlite'))


if __name__ == '__main__':
    unittest.main()
