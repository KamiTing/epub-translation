"""R02 聚焦驗收。所有 SQLite 寫入僅為測試準備，限於新建的暫存書庫。"""
from pathlib import Path
import json
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / 'demo' if (ROOT / 'demo/core').is_dir() else ROOT
sys.path[:0] = [str(RUNTIME / 'core'), str(RUNTIME / 'tests')]

from reader_document import ReaderDocument, load_chapter, LINE, OBJECT
import native_reader
import paragraph_drafts
import paragraph_joins
import provider_projection
import review_alignment
from store import Store, dumps, uid
from test_reader_images import image_book
from test_source_coverage import book


def blocks(doc, a, b):
    return [ref.block for ref in doc.sources_for(a, b)]


class DocumentTests(unittest.TestCase):
    def setUp(self):
        self.doc = ReaderDocument.from_paragraphs(['甲乙', '丙丁', '戊己'], ['風', '海', '雲'])

    def test_rewrite_undo_and_rebuild(self):
        original = self.doc
        a, b = original.anchor(1, 'left'), original.anchor(7)
        change = original.replace(7, 1, '新句\r\n下句')
        new = change.after
        self.assertEqual(new.paragraphs, ('甲新句', '下句己'))
        self.assertEqual((change.start, change.end, change.caret), (7, 1, 6))
        self.assertEqual((new.locate(a), new.locate(b)), (1, 6))
        self.assertEqual((change.map_offset(8), change.map_offset(3, 'left')), (7, 1))
        self.assertEqual((blocks(new, 0, 1), blocks(new, 6, 7)), (['p1'], ['p3']))
        for x, y in ((1, 3), (4, 6)):
            self.assertEqual(blocks(new, x, y), ['p1', 'p2', 'p3'])
            self.assertEqual(new.alignment(x, y).precision, 'group')
        self.assertEqual(new.targets_for('p2'), ((1, 3), (4, 6)))
        self.assertEqual(blocks(new.replace(1, 2, '小').after, 1, 2), ['p1', 'p2', 'p3'])
        self.assertIs(change.before, original)
        self.assertEqual(change.before.text, '甲乙\n丙丁\n戊己')
        self.assertEqual(new, original.replace(1, 7, '新句\n下句').after)

    def test_join_split_and_reflow(self):
        joined = self.doc.replace(2, 3, '')
        self.assertEqual(joined.kind, 'layout')
        d = joined.after
        self.assertEqual(d.text, '甲乙丙丁\n戊己')
        self.assertEqual((d.text_version, d.layout_version), (0, 1))
        self.assertEqual(blocks(d, 0, 2), ['p1'])
        self.assertEqual(blocks(d, 2, 4), ['p2'])
        self.assertEqual(d.replace(2, 2, '\r').after.text, self.doc.text)
        layout = self.doc.replace(0, 8, '甲\r\n乙丙\u2028丁戊己\n\n')
        d = layout.after
        self.assertEqual(d.paragraphs, ('甲', '乙丙\u2028丁戊己', '', ''))
        self.assertEqual(blocks(d, 2, 3), ['p1'])
        self.assertEqual(blocks(d, 3, 4), ['p2'])
        self.assertEqual(blocks(d, 6, 8), ['p3'])
        self.assertEqual(layout.map_offset(4), 5)
        self.assertEqual(layout.map_offset(4, 'left'), 4)
        self.assertEqual(d.text_version, 0)
        self.assertIs(d.replace(0, 0, '').after, d)

    def test_extended_characters_and_input(self):
        doc = ReaderDocument.from_paragraphs(['𠀀e\u0301👍🏽👩‍💻🇹🇼森\U000e0101'])
        edges = (0, 2, 4, 8, 13, 17, 20)
        for offset in range(21):
            if offset in edges:
                self.assertEqual(doc.to_utf16(doc.to_codepoint(offset)), offset)
            else:
                with self.assertRaises(ValueError):
                    doc.replace(offset, offset, '字')
        for bad in (-1, 21, 0.0, True):
            with self.assertRaises(ValueError):
                doc.replace(bad, 0, '')
        for value in ('\udc00', OBJECT, '\0'):
            with self.assertRaises(ValueError):
                doc.replace(0, 0, value)
        change = doc.replace(4, 2, '字𠀀')
        self.assertEqual(change.caret, 5)
        self.assertEqual(change.map_offset(20), 21)

    def test_full_group_delete_and_empty_paragraph(self):
        d = self.doc.replace(0, 8, '甲\n乙').after
        for pos in [0, 2]:
            self.assertEqual(blocks(d, pos, pos+1), ['p1', 'p2', 'p3'])
        change = self.doc.replace(3, 5, '')
        self.assertEqual([s.block for s in change.sources], ['p2'])
        self.assertEqual(change.after.targets_for('p2'), ())
        self.assertEqual(change.after.paragraphs, ('甲乙', '', '戊己'))
        self.assertEqual(change.before.text, self.doc.text)
        empty = self.doc.replace(0, 8, '').after
        self.assertEqual(empty.replace(0, 0, '再寫').after.text, '再寫')

    def test_no_repeated_text_search(self):
        d = ReaderDocument.from_paragraphs(['雨\r\n雪'] * 43)
        self.assertEqual(d.paragraphs[0], '雨' + LINE + '雪')
        n = d.replace(157, 161, '風').after
        self.assertEqual(blocks(n, 157, 158), ['p40', 'p41'])
        self.assertEqual(n.text, d.text[:157]+'風'+d.text[161:])

    def test_empty_seams_and_affinity(self):
        d = ReaderDocument.from_paragraphs(['甲', '', '乙'])
        self.assertEqual(blocks(d.replace(2, 2, '字').after, 2, 3), ['p2'])
        change = d.replace(0, 4, '甲\u2028乙')
        self.assertEqual([change.map_offset(2, side) for side in ('left', 'right')], [1, 2])
        joined = self.doc.replace(2, 3, '').after
        added = joined.replace(2, 2, '𠀀')
        self.assertEqual([added.map_offset(2, side) for side in ('left', 'right')], [2, 4])
        self.assertEqual(blocks(added.after, 2, 4), ['p1', 'p2'])
        edit = self.doc.replace(1, 7, '𠀀')
        for i in range(1, 8):
            self.assertEqual([edit.map_offset(i, side) for side in ('left', 'right')], [1, 3])
        for separator in (LINE, '\n'):
            d = self.doc.replace(1, 1, separator*2).after
            self.assertEqual(blocks(d.replace(2, 2, '字').after, 2, 3), ['p1'])
            d = self.doc.replace(1, 7, '新'+separator*2+'句').after
            self.assertEqual(blocks(d.replace(3, 3, '字').after, 3, 4), ['p1', 'p2', 'p3'])

    def test_empty_leading_and_trailing_origins(self):
        d = ReaderDocument.from_paragraphs(['', '雨', ''])
        self.assertEqual(blocks(d.replace(0, 0, '字').after, 0, 1), ['p1'])
        self.assertEqual(blocks(d.replace(3, 3, '字').after, 3, 4), ['p3'])
        single = ReaderDocument.from_paragraphs([''], ['雲'])
        self.assertEqual(blocks(single.replace(0, 0, '字').after, 0, 1), ['p1'])

    def test_combining_across_edit_seams(self):
        for original, at, insertion, caret, inverse in (
                ('A後', 1, '\u030a', 2, (0, 2, 'A')),
                ('👩🔧後', 2, '\u200d', 5, (0, 5, '👩🔧'))):
            d = ReaderDocument.from_paragraphs([original])
            c = d.replace(at, at, insertion)
            self.assertEqual((c.caret, c.inverse_range()), (caret, inverse))
            self.assertEqual(c.after.replace(*inverse).after.text, d.text)
            self.assertEqual((c.map_offset(at, 'left'), c.map_offset(at)), (0, caret))
            self.assertEqual(c.map_offset(d.to_utf16(len(original))), caret+1)
            self.assertEqual(c.after.locate(d.anchor(at)), caret)
            self.assertEqual(c.after.targets_for('p1'), ((0, caret+1),))
            with self.assertRaises(ValueError):
                c.after.replace(at, at, '字')

    def test_composed_join_preserves_both_origins(self):
        d = ReaderDocument.from_paragraphs(['甲👩', '🔧乙']).replace(3, 4, '').after
        c = d.replace(3, 3, '\u200d')
        self.assertEqual(c.after.text, '甲👩‍🔧乙')
        self.assertEqual(c.inverse_range(), (1, 6, '👩🔧'))
        self.assertEqual(c.after.targets_for('p1'), ((0, 6),))
        self.assertEqual(c.after.targets_for('p2'), ((1, 7),))
        self.assertEqual(blocks(c.after, 1, 6), ['p1', 'p2'])
        self.assertEqual(blocks(c.after, 6, 7), ['p2'])
        self.assertEqual([c.map_offset(i) for i in (0, 1, 3, 5, 6)], [0, 1, 6, 6, 7])
        d = ReaderDocument.from_paragraphs(['A', '\u030a後'])
        change = d.replace(1, 2, '')
        self.assertEqual((change.caret, change.inverse_range()), (2, (0, 2, 'A\n\u030a')))
        self.assertEqual(blocks(change.after, 0, 2), ['p1', 'p2'])


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.store = Store(self.path)
        self.addCleanup(self.store.db.close)

    def select(self, data, grouping='source'):
        bid = self.store.import_book(data, 'ja', grouping)
        for unit in self.store.units(bid)['items']:
            self.store.revision(unit, unit['source_text'], '隔離測試', select=True)
        return bid

    def load(self, bid):
        self.store.db.close()
        return load_chapter(self.path / 'library.sqlite', bid, 0)

    def test_history_old_join_read_only_and_rebuild(self):
        bid = self.select(book('<p>甲乙</p><p>丙丁</p><p>戊己</p>'), 'context')
        unit, = self.store.units(bid)['items']
        self.store.revision(unit, unit['source_text'].replace('甲', '前'), '未選候選')
        page = native_reader.handle(self.store, 'books', bid, dict(action='page', chapter=0))
        rows = [{k: p[k] for k in ('id', 'version', 'selected')} for p in page['items'][:2]]
        paragraph_joins.change(self.store, bid, dict(action='join', chapter=0,
            joins_revision=page['joins_revision'], paragraphs=rows, command_id=uid()))
        self.store.db.close()

        def contents():
            return {f.name: (f.stat().st_mtime_ns, f.read_bytes()) for f in self.path.iterdir()
                    if f.is_file()}

        before = contents()
        d = load_chapter(self.path, bid, 0)
        self.assertEqual(d.text, '甲乙丙丁\n戊己')
        self.assertEqual(len(d.history), 2)
        self.assertEqual([o.paragraph_id for o in d.originals], [i['id'] for i in page['items']])
        self.assertNotEqual(blocks(d, 1, 2), blocks(d, 2, 3))
        split = d.replace(2, 2, '\n').after
        self.assertEqual(split.text, '甲乙\n丙丁\n戊己')
        self.assertEqual(split.replace(1, 7, '新句\n下句').after.paragraphs, ('甲新句', '下句己'))
        self.assertEqual(load_chapter(self.path, bid, 0), d)
        self.assertEqual(before, contents())

    def test_protected_and_inline_structure(self):
        bid = self.select(book('<p>前<ruby>霧<rt>きり</rt></ruby>後<br/>'
                               '<a href="#n">連結</a><a epub:type="noteref" href="#n">一</a>'
                               '<b>粗體</b>尾</p><p id="n">附註</p>'))
        d = self.load(bid)
        self.assertEqual(d.text, '前霧後\u2028連結一粗體尾\n附註')
        self.assertIn('きり', d.originals[0].mapping)
        self.assertIn('#n', d.originals[0].mapping)
        self.assertTrue({'注音','連結','註腳','行內格式'} <= {m.kind for m in d.protected})
        for start, end in ((1, 2), (5, 5), (6, 7), (0, 9), (8, 9)):
            with self.assertRaises(ValueError):
                d.replace(start, end, '替')
        n = d.replace(0, 1, '海港').after
        self.assertEqual(n.text[2:], d.text[1:])
        with self.assertRaises(ValueError):
            n.replace(2, 3, '')
        self.assertEqual(n.replace(4, 5, '\n').kind, 'layout')

    def test_images(self):
        d = self.load(self.select(image_book()))
        self.assertGreaterEqual(d.text.count(OBJECT), 3)
        for i, char in enumerate(d.text):
            if char == OBJECT:
                with self.assertRaises(ValueError):
                    d.replace(i, i+1, '')

    def test_insert_at_object(self):
        d = self.load(self.select(image_book()))
        at = d.text.index(OBJECT)
        for cp in (at, at+1):
            with self.assertRaisesRegex(ValueError, '佔位物件'):
                d.replace(d.to_utf16(cp), d.to_utf16(cp), '字')

    def test_combining_into_protected_content(self):
        d = self.load(self.select(book('<p>前<ruby>霧<rt>きり</rt></ruby>尾</p>')))
        for start, end, value in [(2, 2, '\u030a'), (2, 3, '\u030a'), (1, 1, '\u200d')]:
            with self.assertRaisesRegex(ValueError, '受保護的注音'):
                d.replace(start, end, value)
        self.assertEqual(d.replace(1, 1, '\u030a').after.text, '前\u030a霧尾')

    def test_crlf_txt_join_and_original_positions(self):
        from series_workshop import Workshop
        from test_series_sources import wait
        path = self.path / '隔離稿.txt'
        raw = '第一章\r\n　霧起，\r\n　燈亮。\r\n　歸航。\r\n'.encode()
        path.write_bytes(raw)
        workshop = Workshop(self.store)
        batch, entry = wait(workshop, path)
        project = workshop.publish(batch, dict(title='隔離稿', request_key=uid(),
                                              entries=[dict(id=entry, order=1)]))
        bid = project['entries'][0]['book']
        for u in self.store.units(bid, 0)['items']:
            self.store.revision(u, u['source_text'], '隔離測試', select=True)
        page = native_reader.handle(self.store, 'books', bid, dict(action='page', chapter=0))
        rows = [{k: p[k] for k in ('id', 'version', 'selected')} for p in page['items'][-3:-1]]
        paragraph_joins.change(self.store, bid, dict(action='join', chapter=0,
            joins_revision=page['joins_revision'], paragraphs=rows, command_id=uid()))
        d = self.load(bid)
        self.assertEqual(d.text, '第一章\n　霧起，　燈亮。\n　歸航。')
        self.assertEqual(d.replace(8, 8, '\n').after.paragraphs, ('第一章', '　霧起，', '　燈亮。', '　歸航。'))
        for i, pos in enumerate((4, 8), 1):
            original = d.originals[i]
            self.assertEqual(d.sources_for(pos, pos+4), (original.source,))
            begin, end = json.loads(original.origin)['bytes']
            self.assertEqual(raw[begin:end].decode(), original.text[:-1]+'\r\n')
            self.assertEqual(original.raw_target, original.text)
        self.assertEqual((self.path / (bid+'.txt')).read_bytes(), raw)

    def test_verified_sentence_anchors(self):
        bid = self.store.import_book(book('<p>雨。天晴。</p>'), 'ja', 'source')
        u, = self.store.units(bid)['items']
        request = uid()
        artifact = review_alignment.adapter_manifest(u['id'], ['雨。', '天晴。'], ['雨落了。', '晴。'], {})
        with self.store.db:
            provider_projection.save(self.store, request, 'aligned_output', artifact)
        self.store.revision(u, '雨落了。晴。', '隔離測試', request=request, select=True)
        d = self.load(bid)
        self.assertEqual([(s.start, s.end) for s in d.sources_for(4, 6)], [(2, 5)])
        n = d.replace(1, 5, '變').after
        self.assertEqual([(s.start, s.end) for s in n.sources_for(1, 2)], [(0, 2), (2, 5)])
        self.assertEqual(n.alignment(1, 2).precision, 'group')

    def test_partial_and_missing(self):
        bid = self.store.import_book(book('<p>甲</p><p>乙</p><p>丙</p>'), 'ja')
        u, = self.store.units(bid)['items']
        key = paragraph_drafts.block_id(u['parts'][1])
        snap = paragraph_drafts.snapshot(self.store, u, [key], dict(language='ja', backend='convert'), [])
        req = uid()
        with self.store.db:
            self.store.db.execute('INSERT INTO requests VALUES(?,?,?,?,?,?)',
                                  (req, uid(), 0, u['id'], dumps(snap), '{}'))
            paragraph_drafts.assemble(self.store, u, snap, '局部', req)
        d = self.load(bid)
        self.assertEqual(d.paragraphs, (OBJECT, '局部', OBJECT))
        self.assertEqual([o.status for o in d.originals], ['missing', 'partial', 'missing'])
        self.assertEqual(d.originals[1].revision, req)
        for i in range(len(d.text)+1):
            with self.assertRaises(ValueError):
                d.replace(i, i, '字')

    def test_across_window_and_unit(self):
        bid = self.select(book('<p>重複</p>'*43))
        d = self.load(bid)
        self.assertNotEqual(d.originals[39].unit, d.originals[40].unit)
        n = d.replace(118, 121, '新\n文').after
        self.assertEqual(blocks(n, 118, 119), [p.source.block for p in d.originals[39:41]])
        self.assertEqual(n.paragraphs[39:41], ('重新', '文複'))

    def test_existing_manual_lock_survives_edit_to_neighbor(self):
        bid = self.select(book('<p>海邊</p><p>燈火</p>'))
        _, second = self.store.units(bid)['items']
        self.store.edit(second['id'], '提燈', second['version'])
        draft = self.load(bid)
        self.assertEqual(draft.text, '海邊\n提燈')
        moved = draft.replace(0, 2, '海岸邊').after
        self.assertEqual(moved.text, '海岸邊\n提燈')
        for a, b in ((2, 5), (4, 5), (6, 6)):
            with self.assertRaises(ValueError):
                moved.replace(a, b, '船')
        self.assertEqual(moved.originals[1].revision, draft.originals[1].revision)
        self.assertEqual(load_chapter(self.path, bid, 0), draft)

    def test_unlocked_human_hold_is_preserved(self):
        import manual_review, review_state
        bid = self.select(book('<p>海邊</p><p>燈火</p>'))
        unit = self.store.units(bid)['items'][0]
        basis = review_state.projection(self.store, bid)['_unit_basis'][unit['id']]
        manual_review.save(self.store, unit['id'], dict(action='hold', basis=basis))
        doc = self.load(bid)
        self.assertEqual(doc.originals[0].protection, '人工保留稿')
        with self.assertRaises(ValueError):
            doc.replace(0, 1, '山')
        self.assertEqual(doc.replace(3, 4, '漁').after.text, '海邊\n漁火')

    def test_reject_open_wal_and_missing_path(self):
        bid = self.select(book('<p>雨</p>'))
        with self.assertRaisesRegex(ValueError, '交易日誌'):
            load_chapter(self.path, bid, 0)
        missing = self.path / 'missing.sqlite'
        with self.assertRaises(FileNotFoundError):
            load_chapter(missing, bid, 0)
        self.assertFalse(missing.exists())


if __name__ == '__main__':
    unittest.main()
