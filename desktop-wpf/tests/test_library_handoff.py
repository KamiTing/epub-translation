"""Transfer disposable workspaces only. No model, live library or GUI."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

WPF = Path(__file__).resolve().parents[1]
CORE = WPF.parent / 'core'
if not CORE.exists():
    CORE = WPF.parent / 'demo' / 'core'
sys.path[:0] = [str(WPF / 'tools'), str(CORE), str(CORE.parent / 'tests')]

import library_handoff as handoff
import library_lock
import prepare_sample
from store import Store, uid


class Transfer(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / 'stopped'
        self.target = self.root / 'copy'
        self.library = self.source / handoff.DB
        store = Store(self.source)
        store.db.close()

    def copy(self):
        return handoff.transfer(CORE, self.source, self.target, preview=True)

    def paused(self, version):
        import book_pipeline
        original = Store(self.source)
        with closing(original.db) as db:
            prepare_sample.populate(original)
            bid, = db.execute("SELECT id FROM books ORDER BY created LIMIT 1").fetchone()
            profiles = dict(translation=dict(backend='codex', model='sample'),
                            understanding=dict(backend='codex', model='sample'),
                            audit=dict(backend='codex', model='sample'))
            run = book_pipeline.create(original, bid, profiles)
            with db:
                db.execute("UPDATE book_pipelines SET config=? WHERE id=?", (json.dumps(profiles), run))
                db.execute("INSERT INTO jobs VALUES('job',?,?,'completed',0,1,1,NULL,0)",
                           (bid, json.dumps(dict(_pipeline_id=run))))
                db.execute("INSERT INTO requests VALUES('r','job',0,'u','{}','saved')")
                db.execute("INSERT INTO request_dispatches VALUES('d','r','receipted',0,0)")
                if version == 8:
                    db.execute('DROP TABLE paragraph_drafts')
                    db.execute('DROP TABLE volume_edits')
                    db.execute('DROP TABLE desktop_commands_v1')
                    db.execute("UPDATE library_migrations SET version=8")
        return run

    def stage(self):
        return handoff.transfer(CORE, self.source, self.target, preview=True, stage=True)

    def test_upgrade_only_copy_keeps_complete_eight_and_paused_run(self):
        run = self.paused(8)
        before = handoff._digest(self.library)
        self.assertRaises(handoff.Refused, self.copy)
        result = self.stage()
        self.assertEqual(handoff._digest(self.library), before)
        self.assertEqual(result['source_schema'], 8)
        self.assertEqual(result['schema'], 9)
        self.assertEqual(result['resume_previews'], 1)
        self.assertNotIn(run, json.dumps(result))
        backup = self.target / result['pre_stage_backup']
        for path, expected in ((backup, 8), (self.target, 9)):
            with closing(sqlite3.connect(path / handoff.DB)) as db:
                self.assertEqual(db.execute('SELECT max(version) FROM library_migrations').fetchone()[0], expected)
                self.assertEqual(db.execute('SELECT id,state FROM book_pipelines').fetchall(), [(run, 'paused')])
                self.assertEqual(db.execute('SELECT state FROM request_dispatches').fetchall(), [('receipted',)])
                self.assertEqual(db.execute('SELECT receipt FROM requests').fetchall(), [('saved',)])
                for rel, digest in handoff._media(db):
                    self.assertEqual(handoff._digest(path / rel), digest)
                if expected == 9:
                    migrated = db.execute('SELECT backup FROM library_migrations WHERE version=9').fetchone()[0]
                    self.assertTrue(Path(migrated).is_file())
                else:
                    self.assertNotIn('paragraph_drafts', handoff._tables(db))

    def test_schema_nine_paused_requires_explicit_stage(self):
        self.paused(9)
        self.assertRaises(handoff.Refused, self.copy)
        result = self.stage()
        self.assertEqual(result['resume_previews'], 1)
        self.assertIsNone(result['pre_stage_backup'])

    def test_stage_blocks_worker_unknown_delivery_and_unusable_settings(self):
        self.paused(8)
        with closing(sqlite3.connect(self.library)) as db:
            for sql, reason in (
                    ("UPDATE jobs SET state='paused'", 'jobs'),
                    ("UPDATE book_pipelines SET state='running'", 'book_pipelines'),
                    ("UPDATE requests SET receipt=NULL", '派送'),
                    ("UPDATE book_pipelines SET config='{}'", '續跑'),
                    ("UPDATE library_migrations SET version=7", '版本')):
                with self.subTest(reason=reason):
                    db.execute(sql)
                    db.commit()
                    with self.assertRaisesRegex(handoff.Refused, reason):
                        self.stage()
                    self.assertFalse(self.target.exists())
                    db.execute("UPDATE jobs SET state='completed'")
                    db.execute("UPDATE book_pipelines SET state='paused'")
                    db.execute("UPDATE requests SET receipt='saved'")
                    db.commit()

    def test_stage_refuses_same_count_revision_change(self):
        self.paused(9)
        with closing(sqlite3.connect(self.library)) as before, closing(sqlite3.connect(':memory:')) as after:
            before.backup(after)
            after.execute("UPDATE requests SET receipt='changed'")
            self.assertRaises(handoff.Refused, handoff._compare, before, after)

    def test_stage_missing_dispatch_and_ambiguous_pauses(self):
        self.paused(8)
        with closing(sqlite3.connect(self.library)) as db:
            db.execute("""INSERT INTO book_pipelines
                          SELECT 'other',book,config,state,created,error FROM book_pipelines""")
            db.commit()
            with self.assertRaisesRegex(handoff.Refused, '暫停流程'):
                self.stage()
            db.execute('DROP TABLE request_dispatches')
            db.commit()
            with self.assertRaisesRegex(handoff.Refused, '缺少'):
                self.stage()
        self.assertFalse(self.target.exists())

    def test_stage_rejects_side_effects_from_recovery(self):
        self.paused(8)
        with closing(sqlite3.connect(self.library)) as db:
            # Startup would promote this interrupted job with a complete
            # receipt to completed. Do not silently publish that status change.
            db.execute("UPDATE jobs SET state='interrupted'")
            db.commit()
        before = handoff._digest(self.library)
        with self.assertRaisesRegex(handoff.Refused, '變動'):
            self.stage()
        self.assertEqual(before, handoff._digest(self.library))
        self.assertFalse(self.target.exists())

    def test_round_trip_with_new_work_and_edition(self):
        original = Store(self.source)
        with closing(original.db) as db:
            prepare_sample.populate(original)
            book, = db.execute('SELECT id FROM books ORDER BY created LIMIT 1').fetchone()
            edition, = db.execute('SELECT id FROM editions').fetchone()
            unit, = db.execute('SELECT id FROM units WHERE book=? AND selected IS NULL LIMIT 1', (book,)).fetchone()
        files = ['wpf-models.json', f'desktop-positions/{book}.json', f'desktop-reading/work-{book}.json',
                 f'desktop-reading/edition-{edition}.json']
        for file, data in zip(files, [dict(translation=dict(backend='convert')), dict(unit=unit),
                                      dict(marks=[], vertical=True), dict(size=21)], strict=True):
            path = self.source / file
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps(data), encoding='utf8')
        for file in ('session.json', 'token.txt', '.runtime/auth.json', '.imports/temp.epub', 'test.pending'):
            path = self.source / file
            path.parent.mkdir(exist_ok=True)
            path.write_text('excluded')
        before = handoff._digest(self.library)
        summary = self.copy()
        self.assertEqual(before, handoff._digest(self.library))
        self.assertEqual(summary['media'], 9)
        self.assertEqual(summary['settings'], 4)
        self.assertEqual(summary['counts']['books'], 4)
        self.assertEqual((self.target / '.wpf-preview').read_text(), 'wpf-preview-v1')
        self.assertFalse((self.source / '.wpf-preview').exists())
        self.assertFalse(any((self.target / name).exists() for name in ('session.json', 'token.txt', '.runtime', '.imports')))
        active = Store(self.target)
        with closing(active.db) as db:
            active.edit(unit, '接手後的新稿。', active.unit(unit)['version'])
            db.execute("INSERT INTO jobs VALUES(?,?,?,'completed',0,1,1,NULL,0)", ('job', book, '{}'))
            db.execute("INSERT INTO requests VALUES('req','job',0,?,'{}','saved')", (unit,))
            db.commit()
        back = self.root / 'fallback'
        info = handoff.transfer(CORE, self.target, back)
        self.assertEqual(info['counts']['receipts'], 1)
        self.assertFalse((back / '.wpf-preview').exists())
        self.assertTrue((self.target / '.wpf-preview').exists())
        for file in files:
            self.assertEqual((back / file).read_bytes(), (self.source / file).read_bytes())
        restored = Store(back)
        with closing(restored.db) as db:
            self.assertEqual(db.execute('SELECT text FROM revisions WHERE id=?',
                                        (restored.unit(unit)['selected'],)).fetchone()[0], '接手後的新稿。')
            self.assertEqual(db.execute('SELECT receipt FROM requests').fetchone()[0], 'saved')
            import editions
            self.assertTrue(editions.file_bytes(restored, edition))
        self.assertEqual(before, handoff._digest(self.library))

    def test_busy_or_existing_target_and_nested_paths(self):
        with library_lock.acquire(self.source):
            self.assertRaises(handoff.Refused, self.copy)
        self.assertRaises(handoff.Refused, handoff.transfer, CORE, self.source, self.source / 'nested')
        self.target.mkdir()
        self.assertRaises(handoff.Refused, self.copy)
        self.assertFalse(list(self.target.iterdir()))

    def test_series_sources_and_pending_import_are_self_contained(self):
        from test_parallel_memory import Cases, item
        from series_workshop import Workshop
        import native_lookup
        import source_catalog
        case = Cases()
        case.setUp()
        self.addCleanup(case.doCleanups)
        source = case.make()
        bid = case.work()['book']
        row = case.extract(case.packet(case.scope(source), 1), [item('月島光', '月島光走到星砂塔前。')])[0]
        case.bind(case.approve(row, entity='new'))
        pending = case.scan('第三卷 序章\n月岛光来到了大门前。\n')
        case.s.db.close()
        summary = handoff.transfer(CORE, case.s.path, self.target)
        self.assertEqual(summary['media'], 8)
        restored = Store(self.target)
        with closing(restored.db):
            result = native_lookup.handle(restored, bid, dict(query='月岛光'))['items'][0]
            hit = native_lookup.handle(restored, bid, dict(action='preview', chapter=result['chapter'],
                                      unit=result['unit'], paragraph=result['paragraph']))
            self.assertEqual(hit['items'][0]['term']['target'], '月島光')
            stage = source_catalog.stage(Workshop(restored), pending['batch'], pending['entry'], {})
            self.assertEqual(stage['snapshot'], pending['snapshot'])

    def test_unsettled_and_incompatible_are_blocked(self):
        with closing(sqlite3.connect(self.library)) as db:
            db.execute("INSERT INTO jobs VALUES('job','bid','{}','running',0,0,1,NULL,0)")
            db.commit()
            self.assertRaises(handoff.Refused, self.copy)
            db.execute("UPDATE jobs SET state='interrupted'")
            db.execute("INSERT INTO requests VALUES('r','job',0,'u','{}',NULL)")
            db.execute("INSERT INTO request_dispatches VALUES('d','r','started',0,0)")
            db.commit()
            with self.assertRaisesRegex(handoff.Refused, '派送'):
                self.copy()
            db.execute("UPDATE request_dispatches SET state='abandoned'")
            db.execute("INSERT INTO desktop_commands_v1 VALUES(NULL,'c','i',?,0)", (json.dumps(dict(state='unknown')),))
            db.commit()
            with self.assertRaisesRegex(handoff.Refused, '桌面'):
                self.copy()
            db.execute("UPDATE desktop_commands_v1 SET result='{}'")
            db.execute("UPDATE library_migrations SET version=999")
            db.commit()
            with self.assertRaisesRegex(handoff.Refused, '版本'):
                self.copy()
        self.assertFalse(self.target.exists())

    def test_bad_assets_and_unsafe_settings_fail_closed(self):
        original = Store(self.source)
        with closing(original.db):
            key = original.import_book(prepare_sample.make_epub('甲', [('今日は晴れ。', '')]), 'ja', 'source')
        profile = self.source / 'wpf-models.json'
        profile.write_text('{"translation":{"api_key":"dummy"}}')
        self.assertRaises(handoff.Refused, self.copy)
        profile.write_text('{}')
        (self.source / (key + '.epub')).write_bytes(b'changed')
        self.assertRaises(handoff.Refused, self.copy)
        self.assertFalse(self.target.exists())

    def test_nested_hardlink(self):
        outside = self.root / 'outside'
        outside.write_text('external')
        folder = self.source / 'nested'
        folder.mkdir()
        try:
            (folder / 'linked').hardlink_to(outside)
        except PermissionError:
            self.skipTest('Creating hard links is not permitted on this volume')
        self.assertRaises(handoff.Refused, self.copy)
        self.assertFalse(self.target.exists())

    def test_wal_pages_and_foreign_keys(self):
        with closing(sqlite3.connect(self.library)) as db:
            db.execute('PRAGMA wal_autocheckpoint=0')
            db.execute("INSERT INTO series_books VALUES('bad','absent',1,'main',0)")
            db.commit()
            self.assertTrue((self.source / 'library.sqlite-wal').is_file())
            self.assertRaises(handoff.Refused, self.copy)
            db.execute('DELETE FROM series_books')
            db.execute("INSERT INTO series VALUES(?, 'latest', 0)", (uid(),))
            db.commit()
            self.assertEqual(self.copy()['counts']['series'], 1)


if __name__ == '__main__':
    unittest.main()
