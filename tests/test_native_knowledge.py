"""Offline WPF knowledge commands, with separate readers and durable receipts."""
import sqlite3
import tempfile
import unittest

from test_core import make_epub
import desktop_contract
import hierarchy
import native_knowledge
import review_state
from store import Conflict, Store, uid


class NativeKnowledge(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.store = Store(self.root)
        self.addCleanup(self.store.db.close)
        self.bid = self.store.import_book(make_epub(), 'zh-Hans', 'source')
        self.a, self.b = self.store.units(self.bid)['items'][1:3]
        self.store.revision(self.a, '𠮷小春、小春。', '機器', select=True)
        self.store.revision(self.b, '小春笑了。', '機器', select=True)
        pid = next(p for p, b in hierarchy.blocks(self.store, self.bid, 0)[2] if b.unit == self.a['id'])
        self.spec = dict(chapter=0, paragraph=pid, unit=self.a['id'], span=[5, 7],
                         old='小春', new='春人君', scope='chapter')

    def send(self, **body):
        return native_knowledge.execute(self.store, self.bid, body)

    def receipt(self, command):
        return desktop_contract.handle(self.store, self.bid, 'receipt',
                                       dict(api_version=1, command_id=command))['data']

    def test_term_receipt_is_atomic_and_versioned(self):
        term = dict(id=None, version=0, source='小春', target='春人', note='', kind='人物', aliases=[])
        request = dict(action='save', command_id=uid(), term=term)
        self.store.db.execute("""CREATE TEMP TRIGGER stop_receipt BEFORE INSERT ON desktop_commands_v1
                                 BEGIN SELECT RAISE(ABORT,'receipt failed'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.send(**request)
        self.assertEqual(self.store.terms(self.bid), [])
        self.assertEqual(self.receipt(request['command_id'])['state'], 'not_found')
        self.store.db.execute('DROP TRIGGER stop_receipt')
        saved = self.send(**request)
        self.assertEqual(self.receipt(request['command_id']), saved)
        self.assertEqual(self.send(**request), dict(saved, replayed=True))
        edit = dict(term, **saved['result'], target='春人君')
        with self.assertRaises(Conflict):
            self.send(**dict(request, term=edit))
        self.send(action='save', command_id=uid(), term=edit)
        with self.assertRaises(Conflict):
            self.send(action='save', command_id=uid(), term=edit)
        self.assertEqual(self.store.terms(self.bid)[0]['version'], 2)

    def test_late_unlocked_finalization_rejects_old_preview(self):
        view = self.send(action='preview', spec=self.spec)
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM changes').fetchone()[0], 0)
        other = Store(self.root)
        self.addCleanup(other.db.close)
        key = self.b['id']
        basis = review_state.projection(other, self.bid)['_unit_basis'][key]
        review_state.verify_unit(other, key, dict(basis=basis))
        self.assertFalse(other.unit(key)['locked'])
        for revision in [view['revision'], self.send(action='preview', spec=self.spec)['revision']]:
            with self.assertRaises(Conflict):
                self.send(action='apply', command_id=uid(), spec=self.spec, revision=revision,
                          ids=[m['id'] for m in view['matches']])
        self.assertEqual(self.send(action='history'), [])
        self.assertEqual(len(other.revisions(self.a['id'])), 1)

    def test_utf16_occurrences_reopen_and_undo_preserve_newer_edit(self):
        local = self.send(action='preview', spec=dict(self.spec, scope='here'))
        self.assertEqual([m['offset'] for m in local['matches']], [5])
        view = self.send(action='preview', spec=dict(self.spec, scope='volume'))
        self.assertEqual([h['original'] for h in view['matches']], [False, True, False])
        apply = dict(action='apply', command_id=uid(), spec=dict(self.spec, scope='volume'),
                     revision=view['revision'], ids=[m['id'] for m in view['matches'][1:]])
        saved = self.send(**apply)
        self.assertEqual(saved['result']['count'], 2)
        self.store.edit(self.b['id'], '另一句人工修改。', 2)
        self.store.db.close()
        self.store = Store(self.root)
        self.addCleanup(self.store.db.close)
        self.assertEqual(self.receipt(apply['command_id']), saved)
        self.assertTrue(self.send(**apply)['replayed'])
        batch, = self.send(action='history')
        self.assertEqual(batch['changes'][0]['after'], '𠮷小春、春人君。')
        undo = dict(action='undo', command_id=uid(), id=batch['id'])
        result = self.send(**undo)
        self.assertEqual(result['result']['count'], 1)
        self.assertEqual(len(result['result']['conflicts']), 1)
        self.assertEqual(self.send(**undo), dict(result, replayed=True))
        self.assertEqual(self.store.unit(self.a['id'])['version'], 3)
        self.assertEqual(self.store.revisions(self.b['id'])[0]['text'], '另一句人工修改。')


class SeriesCandidate(unittest.TestCase):
    def test_relationship_requires_literal_evidence_and_stays_unapproved(self):
        import test_parallel_memory as fixture
        case = fixture.Cases()
        self.addCleanup(case.doCleanups)
        case.setUp()
        reference = case.make()
        case.work()
        book = case.chapters[0][0][1]['book']
        item = fixture.item('姊姊', '千夏是月島光的姊姊。', kind='relation',
                            subject='月島光', predicate='姊姊', object='千夏')
        entry, = case.extract(case.packet(case.scope(reference), 3), [item])
        claim = fixture.pin(entry)
        def send(**body):
            return native_knowledge.execute(case.s, book, body)
        self.assertFalse(send(action='evidence', claim=claim)['paired'])
        changes = dict(surface='姊姊', quote=item['quote'], subject='千夏', predicate='姊姊',
                       object='月島光', original='', original_quote='', note='修正方向')
        def edit(**values):
            return send(action='edit_claim', claim=claim, command_id=uid(), edits=dict(changes, **values))
        with self.assertRaises(Conflict):
            edit(subject='引句外的人')
        edit()
        with self.assertRaises(Conflict):
            edit()
        latest, = send(action='series', offset=0, query='千夏')['items']
        self.assertEqual((latest['revision'], latest['state'], latest['item']['subject'],
                          latest['item']['object'], latest['bindings']), (2, 'candidate', '千夏', '月島光', []))


if __name__ == '__main__':
    unittest.main()
