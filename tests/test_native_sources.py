"""Series source grants, mismatched pair coverage and receipt-only access after revocation."""
from unittest.mock import patch

import test_parallel_memory as fixtures
from test_inline_groups import request
from test_series_sources import editable
import dispatch_state
import native_usage
import reference_delivery
import reference_runs
import series_memory
import source_catalog
from store import uid, Conflict


class NativeSourcePermissions(fixtures.Cases):
    def test_reenable_clears_whole_file_then_only_one_range_is_reauthorized(self):
        file = self.reference(read=True, trusted=True, cite=True, send=True)
        old = editable(file)
        grants = ('read', 'trusted', 'cite', 'send')
        self.assertEqual(len(old['areas']), 4)
        for i in range(4):
            self.proof(file, i)
        for rev in (1, 2):
            action = dict(source=file['source'], revision=rev, enabled=rev == 2)
            key = uid()
            ack = self.save('enabled', action, key=key)
            self.assertEqual(ack, self.save('enabled', action, key=key))
            self.assertRaises(Conflict, self.save, 'enabled', action)
            self.assertRaises(Conflict, self.save, 'edit', old)
            self.restart()
            latest = self.index()['sources'][0]
            self.assertEqual((latest['revision'], latest['enabled']), (rev + 1, rev == 2))
            self.assertFalse(any(a[g] for a in latest['areas'] for g in grants))
            for i in range(4):
                self.assertRaises(Conflict, self.proof, latest, i)
        new = editable(latest)
        new['areas'][2]['read'] = True
        self.save('edit', new)
        restored = self.index()['sources'][0]
        self.assertEqual([(i, g) for i, a in enumerate(restored['areas']) for g in grants if a[g]], [(2, 'read')])
        self.proof(restored, 2)
        for i in [0, 1, 3]:
            self.assertRaises(Conflict, self.proof, restored, i)
        self.assertEqual([a['id'] for a in file['areas']], [a['id'] for a in restored['areas']])
        self.assertEqual(self.s.rows('PRAGMA foreign_key_check'), [])

    def test_different_volume_pair_grants_no_implicit_alignment_or_consent(self):
        zh = self.make()
        jp = self.make(fixtures.JP.replace('第一巻', '第七巻'), 'ja', 'original', trusted=False, cite=False)
        self.assertEqual([r['areas'][0]['volume'] for r in (jp, zh)], [7, 1])
        before = self.index()['sources']
        pair = self.pair(jp, zh)
        self.assertTrue(all(group['state'] == 'pending' for group in pair['groups']))
        selected = self.save_groups(pair, [1])
        self.assertEqual(len(self.rows(selected)), 1)
        self.assertEqual(self.index()['actual']['extracted'], 0)
        packet = self.packet(selected, 0)
        self.assertNotIn('千夏', str(self.preview(packet)['messages']))
        self.save('withdraw', self.params['pair'])
        self.restart()
        self.assertRaises(Conflict, self.preview, packet)
        self.assertRaises(Conflict, self.rows, selected)
        self.assertEqual(self.index()['sources'], before)
        self.assertTrue(self.rows(self.scope(jp)))
        self.assertTrue(self.rows(self.scope(zh)))

    def test_disable_revokes_queued_request_but_preserves_usage_after_reauthorization(self):
        zh = self.make(send=True)
        jp = self.make(fixtures.JP, 'ja', 'original', send=True)
        pair = self.save_groups(self.pair(zh, jp), [1])
        name = fixtures.item('月島光', '月島光走到星砂塔前。', original='月島ひかり',
                             original_quote='月島ひかりは星砂の塔に着いた。')
        packet = self.packet(pair, 0)
        candidate = self.extract(packet, [name])[0]
        approved = self.approve(candidate, entity='new', confirmed=True)
        self.work('第二巻 序章\n月島ひかりは月を見上げた。\n', 'ja')
        self.unit = self.chapters[0][1][1]
        self.book = self.unit['book']
        self.bind(approved, include_example=True)

        def assignment(backend):
            snapshot = request(self.unit, task='translate', terms=[])
            reference_delivery.attach(self.s, self.unit, dict(backend=backend), [], snapshot)
            return snapshot

        # Construct a pending request using the normal test ledger. No network
        # service is started. The remote flag must have been usable beforehand.
        snap = assignment('codex')
        self.assertTrue(snap['prior_examples'])
        self.assertTrue(snap['terms'])
        self.assertTrue(snap['_series_references'][0]['pin']['remote'])
        req = fixtures.FirstUse.insert(self, snap)
        self.assertIsNotNone(dispatch_state.check(self.s, req, snap))
        history = native_usage.history(self.s, self.sid, fixtures.pin(approved))
        self.assertEqual(history['total'], 1)
        previous = dict(packet, request_key=uid(), confirmed=True, signature=self.preview(packet)['signature'])

        def blocked():
            for backend in ('codex', 'convert'):
                current = assignment(backend)
                self.assertFalse(current.get('terms'))
                self.assertNotIn('prior_examples', current)
            self.assertRaises(Conflict, dispatch_state.check, self.s, req, snap)
            self.assertRaises(Conflict, self.preview, packet)
            self.assertRaises(Conflict, self.rows, self.scope(zh))
            self.assertRaises(Conflict, series_memory.detail, self.s, self.sid, fixtures.pin(approved))
            with patch.object(reference_runs.threading, 'Thread') as worker:
                self.assertRaises(Conflict, reference_runs.start, self.s, self.root, self.sid, previous)
                worker.assert_not_called()
            self.assertEqual(native_usage.history(self.s, self.sid, fixtures.pin(approved)), history)
            self.assertEqual(self.s.db.execute('SELECT count(*) FROM reference_runs').fetchone()[0], 1)

        for rev in (1, 2):
            self.save('enabled', dict(source=zh['source'], revision=rev, enabled=rev == 2))
            blocked()
        reauthorized = editable(source_catalog.revision(self.s, self.sid, zh['source']))
        reauthorized['areas'][0].update(read=True, trusted=True, cite=True, send=True)
        self.save('edit', reauthorized)
        self.assertTrue(self.rows(self.scope(source_catalog.revision(self.s, self.sid, zh['source']))))
        blocked()
