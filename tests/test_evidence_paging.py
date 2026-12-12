import json
import sys
import unittest
import sqlite3
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'core'))
from evidence_paging import review_pages, source_page, envelope_bytes, INSTRUCTION
import chapter_review
import understanding
import term_analysis


class EvidencePagingTests(unittest.TestCase):
    def test_complete_envelope_and_reconstruction(self):
        for text in ('日本語繁體中文😀' * 2000, '\\"\\n\t' * 4000, '', 'a' * 10000):
            body = json.dumps({'source': text}, ensure_ascii=False)
            for limit in (1024, 6144):
                pages = review_pages(body, limit)
                self.assertEqual(''.join(p['json_text'] for p in pages), body)
                cursor = 0
                for index, page in enumerate(pages):
                    self.assertEqual(page['offset'], cursor)
                    cursor += len(page['json_text'])
                    result = dict(page, page=index, total_pages=len(pages), instruction=INSTRUCTION)
                    self.assertLessEqual(envelope_bytes(result), limit)

    def test_legacy_snapshot_keeps_original_offsets(self):
        snap = {'source': '日' * 6000}
        body = json.dumps(snap, ensure_ascii=False)
        self.assertEqual(chapter_review.pages(snap)[0]['json_text'], body[:5000])
        snap['_transport_limits'] = {'version': 'bounded_legacy.1', 'max_tool_result_bytes': 6144}
        pages = chapter_review.pages(snap)
        self.assertEqual(''.join(p['json_text'] for p in pages), body)
        self.assertGreater(len(pages), 2)

    def test_invalid_budget(self):
        for limit in (0, 6145, True):
            with self.assertRaises(ValueError):
                review_pages('正文', limit)

    def test_source_reconstructs_without_cli_sized_results(self):
        text = '原文😀\\"\n' * 1600
        offset, chunks = 0, []
        while offset is not None:
            page = source_page('unit-1', text, offset)
            self.assertLessEqual(envelope_bytes(page), 6144)
            chunks.append(page['source_text'])
            offset = page['next_offset']
        self.assertEqual(''.join(chunks), text)

    def test_analysis_and_occurrence_pages_are_bounded_and_complete(self):
        text='原文😀\\"\n'*2000
        bounds={'version':'bounded_legacy.1','max_tool_result_bytes':6144}
        snap={'_transport_limits':bounds,'source_chapters':[{'chapter':0,'units':[{'unit_id':'u','source_text':text}]}]}
        pages=understanding.pages(snap)
        self.assertEqual(''.join(i['source_text'] for p in pages for i in p['items']),text)
        for index,p in enumerate(pages):
            self.assertLessEqual(envelope_bytes(dict(p,page=index,total_pages=len(pages))),6144)
        hits=[{'unit_id':'u','chapter':0,'start_cp':i,'end_cp':i+2} for i in range(100,3000,100)]
        snap.update(_sources={'u':{'text':text}},draft_chapters=[{'units':[{'unit_id':'u','revision':'r'}]}],_candidate_occurrences={'c':hits})
        offset,seen=0,[]
        while offset is not None:
            result=term_analysis.occurrences(snap,'c',offset)
            self.assertLessEqual(envelope_bytes(result),6144)
            seen.extend(r['start_cp'] for r in result['occurrences'])
            offset=result['next_offset']
        self.assertEqual(seen,[r['start_cp'] for r in hits])

    def test_zero_exploration_budget_still_allows_required_input(self):
        class Store:
            def __init__(self):
                self.db = sqlite3.connect(':memory:')
                self.db.row_factory = sqlite3.Row
                self.db.execute('CREATE TABLE review_access(request,kind,key,data,PRIMARY KEY(request,kind,key))')
            def rows(self, sql, args):
                return self.db.execute(sql, args).fetchall()
        store = Store()
        text = '必要原文😀' * 1200
        snap = {'_transport_limits': {'version': 'bounded_legacy.1', 'max_tool_result_bytes': 6144},
                '_sources': {'u': {'text': text}, 'other': {'text': text}},
                'draft_chapters': [{'units': [{'unit_id': 'u'}]}],
                'max_lookup_calls': 0, 'lookup_limit': 0}
        with patch.object(chapter_review, 'verify'):
            offset, chunks = 0, []
            while offset is not None:
                page = chapter_review.lookup(store, 'r', snap, 'u', offset)
                chunks.append(page['source_text'])
                offset = page['next_offset']
            self.assertEqual(''.join(chunks), text)
            self.assertEqual(store.db.execute("SELECT COUNT(*) FROM review_access WHERE kind='lookup_call'").fetchone()[0], 0)
            # Two retries, then a bounded failure instead of unlimited rereading.
            chapter_review.lookup(store, 'r', snap, 'u', 0)
            chapter_review.lookup(store, 'r', snap, 'u', 0)
            with self.assertRaisesRegex(ValueError, '補讀已達上限'):
                chapter_review.lookup(store, 'r', snap, 'u', 0)
            for target, offset in [('other', 0), ('u', 1)]:
                with self.assertRaisesRegex(ValueError, '額度已用完'):
                    chapter_review.lookup(store, 'r', snap, target, offset)
            with self.assertRaisesRegex(ValueError, '授權章節'):
                chapter_review.lookup(store, 'r', snap, 'unauthorized', 0)
        store.db.close()


if __name__ == '__main__':
    unittest.main()
