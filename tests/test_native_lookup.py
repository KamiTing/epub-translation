"""Read-only native lookup using disposable series and mocked extraction."""
from test_parallel_memory import Cases, item, pin, JP
import native_lookup
from store import Conflict


class Lookup(Cases):
    def setUp(self):
        super().setUp()
        self.source = self.make(send=False)
        self.book = self.work()['book']

    def read(self, **body):
        before = self.s.db.total_changes
        result = native_lookup.handle(self.s, self.book, body)
        self.assertEqual(self.s.db.total_changes, before)
        return result

    def preview_at(self, hit, **args):
        return self.read(action='preview', **{k: hit[k] for k in ('chapter', 'paragraph', 'unit')}, **args)

    def test_follow_source_recheck_scope_and_withdrawal(self):
        hits = self.read(query='月岛光')['items']
        self.assertEqual(len(hits), 2)
        earlier, later = hits
        self.assertFalse(self.preview_at(earlier)['items'])
        row = self.extract(self.packet(self.scope(self.source), 1), [item('月島光', '月島光走到星砂塔前。')])[0]
        claim = self.approve(row, entity='new')
        self.assertFalse(self.preview_at(earlier)['items'])
        binding = self.bind(claim, mode='window', until=self.chapters[1][0][0])
        actual = self.preview_at(earlier)
        self.assertEqual(actual['source_language'], 'zh-Hans')
        self.assertFalse(actual['simulated'] or actual['dispatched'])
        self.assertEqual(actual['items'][0]['term']['target'], '月島光')
        self.assertEqual(actual['items'][0]['locations'][0]['paragraph'], 2)
        self.assertTrue(actual['items'][0]['in_paragraph'])
        self.assertFalse(actual['paragraph_items'])  # Partial convert never calls series attachment.
        neighbor = self.preview_at(self.read(query='点了点头')['items'][0])
        self.assertFalse(neighbor['items'][0]['in_paragraph'])
        self.assertFalse(self.preview_at(earlier, remote=True)['items'])
        changed = self.preview_at(earlier, language='ja')
        self.assertTrue(changed['simulated'])
        self.assertFalse(changed['items'])
        self.assertEqual(actual, self.preview_at(earlier))
        self.assertIn('超過核准的適用範圍', self.preview_at(later)['exceptions'])
        self.save('unbind', pin(binding))
        self.restart()
        result = self.preview_at(earlier)
        self.assertFalse(result['items'])
        self.assertIn('已撤回', str(result['exceptions']))

    def test_current_revision_and_focus(self):
        hit = self.read(query='月岛光')['items'][1]
        unit = self.s.unit(hit['unit'])
        with self.s.atomic_write():
            rev = self.s._revision(unit, '新稿測試。', 'manual')
        self.s.select(unit['id'], rev, unit['version'], False)
        found = self.read(query='新稿')['items']
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]['paragraph'], hit['paragraph'])
        self.assertEqual(found[0]['side'], '現稿')
        self.assertEqual(self.preview_at(hit)['target'], '新稿測試。')
        self.assertEqual(self.read(chapter=hit['chapter'], paragraph=hit['paragraph'])['focus'], hit['paragraph'])
        self.assertRaises(Conflict, self.preview_at, dict(hit, chapter=0))
        self.assertRaises(ValueError, self.preview_at, hit, language='invalid')
        self.assertRaises(ValueError, self.preview_at, hit, confirmed=True)

    def test_standalone_partial_and_finalized_text(self):
        from test_pre_snapshot import create_example, save_parts
        import review_state
        self.book, _, ids, _ = create_example(self.s)
        save_parts(self.s, [1])
        hit, = self.read(query='雲擋')['items']
        self.assertEqual(hit['paragraph'], ids[1])
        self.assertTrue(self.preview_at(hit)['partial'])
        save_parts(self.s, [0, 2])
        basis = review_state.projection(self.s, self.book)['_unit_basis'][hit['unit']]
        review_state.verify_unit(self.s, hit['unit'], dict(basis=basis))
        after = self.preview_at(hit)
        self.assertEqual(after['target'], '雲擋住了陽光。')
        self.assertEqual(after['protection'], 'finalized')
        self.assertIn('單書', after['message'])
        self.assertFalse(after['items'])

    def test_japanese_new_window_and_scoped_paragraph(self):
        jp = self.make(JP, 'ja', 'original')
        pair = self.save_groups(self.pair(self.source, jp), [1])
        witness = item('月島光', '月島光走到星砂塔前。', original='月島ひかり',
                       original_quote='月島ひかりは星砂の塔に着いた。')
        row, = self.extract(self.packet(pair, 0), [witness])
        claim = self.approve(row, entity='new', confirmed=True)
        self.book = self.work('第三巻 序章\n雨が降っていた。\n月島ひかりは月を見上げた。\n', 'ja')['book']
        self.bind(claim, target=self.chapters[0][2][0])
        hit, = self.read(query='月島ひかり')['items']
        report = self.preview_at(hit)
        self.assertEqual(report['language'], 'ja')
        self.assertEqual(report['grouped'], 2)
        self.assertFalse(report['items'])
        self.assertEqual(report['paragraph_items'][0]['term']['target'], '月島光')
        self.assertFalse(self.preview_at(hit, language='zh-Hans')['paragraph_items'])
