import unittest
import test_parallel_memory as fixture
import native_usage


class Usage(unittest.TestCase):
    def test_requests_not_permissions_and_no_double_count(self):
        case = fixture.FirstUse()
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.addCleanup(case.tearDown)
        db = case.s.db
        case.bind(case.claim)
        def read():
            return native_usage.history(case.s, case.sid, fixture.pin(case.claim))
        self.assertEqual(read()['total'], 0)
        rid = case.insert(case.snapshot())
        self.assertIn('未確認派送', read()['items'][0]['status'])
        db.execute("INSERT INTO request_dispatches VALUES('test',?,'started',1,1)", (rid,))
        db.execute("INSERT INTO reference_uses SELECT request,book,'translate',pins,created FROM reference_receipts WHERE request=?", (rid,))
        self.assertIn('結果未確認', read()['items'][0]['status'])
        db.execute("UPDATE requests SET receipt='{}' WHERE id=?", (rid,))
        result = read()
        self.assertEqual(result['total'], 1)
        self.assertEqual(result['items'][0]['chapter'], case.unit['chapter'])
        self.assertIn('已存回執', result['items'][0]['status'])
        self.assertNotIn(case.entry['surface'], str(result))
        self.assertRaises(fixture.Conflict, native_usage.history, case.s, '0'*32, fixture.pin(case.claim))
