"""Native import request shapes, grouped recovery and published source snapshots."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'core'))
import source_catalog
from store import Conflict, uid
import txt_source
from test_formatter import BANNER, FOOT, SOURCE, PERSON, LINES, CREDITS, volume
from test_series_sources import SourceFixture, ref


TEXT = '\r\n\r\n'.join([BANNER, '第一章 星夜', SOURCE, PERSON, *['    ' + v for v in LINES],
                          '＊　＊　＊', '', '　「晚安。」', FOOT])


class NativeCleanupTests(SourceFixture):
    def stage(self, data, **settings):
        return source_catalog.stage(self.w, data['batch'], data['entry'], dict(settings=settings))

    def publish(self, data, stage, **settings):
        areas = [dict(area, role='body', language='ja') for area in stage['areas']]
        chapters = {row['id']: dict(language='ja') for row in stage['sections']}
        source = self.add(dict(data, settings=dict(chapters=chapters, **settings), areas=areas))
        return self.save('publish', ref(source))['book']

    def test_batch_keep_credits_restore_spaces_reopen_and_protect_edited_copy(self):
        data = self.scan(TEXT)
        scan = self.w.entry(data['batch'], data['entry'])['scan']
        groups = scan['formatter']['groups']
        self.assertEqual([g['kind'] for g in groups], ['banner', 'credits', 'advert'])
        keep = dict(clean_extras=True, keep_groups=[groups[1]['id']], clean_spacing=False)
        auto = self.stage(data)
        restored = self.stage(data, **keep)
        blocks = lambda stage: sum(s['blocks'] for s in stage['sections'])
        self.assertEqual(blocks(restored), blocks(auto) + 2)
        self.assertEqual(auto, self.stage(data))  # a preview never commits its draft
        self.assertEqual(self.s.books(), [])
        book = self.publish(data, restored, **keep)
        self.restart()
        layout = self.w.layout(book)
        self.assertEqual({k: layout['settings'][k] for k in keep}, keep)
        self.assertEqual(layout['preview']['scope']['excluded'], 2)
        self.assertEqual(layout['preview']['scope']['included'], blocks(restored))
        self.assertTrue(all(ch['language'] == 'ja' for ch in layout['settings']['chapters'].values()))
        self.assertEqual((self.s.path / (book + '.txt')).read_bytes(), TEXT.encode())
        output = lambda: txt_source.extract(self.s.export(book, False, True)[0]).decode()
        actual = output()
        self.assertIn(SOURCE + '\n\n' + PERSON + '\n\n    ' + LINES[0], actual)
        self.assertNotIn(BANNER, actual)
        self.assertNotIn(FOOT, actual)
        self.assertIn('＊　＊　＊', actual)
        unit = self.s.units(book, query=LINES[0])['items'][0]
        self.s.edit(unit['id'], unit['source_text'].replace('雪夜', '冬夜'), 0)
        with self.assertRaises(Conflict):
            self.w.publish_layout(book, dict(layout['settings'], version=1, clean_spacing=True))
        self.assertIn('冬夜', output())
        self.assertEqual(self.w.layout(book)['settings'], layout['settings'])
        self.assertEqual((self.root / '星塔_正確.txt').read_bytes(), TEXT.encode())

    def test_epub_restoring_whole_sheet_recomputes_range_and_its_language(self):
        data = self.scan(volume('<h1>第一章</h1><p>清晨，旅人沿著小徑出發。</p>', CREDITS))
        info = self.w.entry(data['batch'], data['entry'])['scan']['formatter']
        self.assertTrue(info['groups'][0]['whole'])
        keep = dict(clean_extras=True, clean_spacing=True, keep_groups=[info['groups'][0]['id']])
        restored = self.stage(data, **keep)
        self.assertNotEqual(data['areas'][0]['last'], restored['areas'][0]['last'])
        book = self.publish(data, restored, **keep)
        self.assertTrue(self.s.units(book, query=PERSON)['total'])
        self.assertIn(restored['areas'][0]['last'], self.w.layout(book)['settings']['chapters'])

    def test_single_txt_cancel_and_skip_duplicate_leave_existing_choices_untouched(self):
        data = self.scan(TEXT)
        self.w.cancel(data['batch'])
        self.assertEqual(self.s.books(), [])

        def submit(spacing):
            item = self.scan(TEXT)
            detail = self.w.entry(item['batch'], item['entry'])
            group = detail['scan']['formatter']['groups'][1]
            row = dict(id=item['entry'], language='zh-Hans', order=1, kind='main', duplicate='skip',
                       clean_extras=True, clean_spacing=spacing, keep_groups=[group['id']] if spacing else [])
            result = self.w.publish(item['batch'], dict(title='星夜', request_key=uid(), entries=[row]))
            return result['entries'][0]

        first = submit(True)
        self.assertEqual(first['status'], 'published')
        book = first['book']
        self.assertTrue(self.s.units(book, query=PERSON)['total'])
        self.assertFalse(self.s.units(book, query=BANNER)['total'])
        self.assertFalse(self.s.units(book, query='    ' + LINES[0])['total'])
        prior = self.w.layout(book)['settings']
        second = submit(False)
        self.assertEqual((second['status'], second['book']), ('skipped', book))
        self.restart()
        self.assertEqual(self.w.layout(book)['settings'], prior)
        self.assertEqual(len(self.s.books()), 1)
        self.assertEqual(self.s.db.execute('SELECT count(*) FROM jobs').fetchone()[0], 0)
