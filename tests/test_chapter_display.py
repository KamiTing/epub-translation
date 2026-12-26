"""Shared local chapter captions. Only self-written input and a fresh library."""
from pathlib import Path
import json
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'core'))
import chapter_labels
import chapter_routes
import editions
import manual_review
import native_knowledge
import native_reader
import source_catalog
import volume_plan
from series_workshop import Workshop
from store import Conflict, Store

TITLES = ['0　潮騒', '00　青い灯', '1.5　橋', 'xx　手紙', '.5　風', 'xx　手紙', '００３５　夜明け']
LINES = ['船が出た。', '青い灯が見えた。', '橋を渡った。', '一通目の手紙だ。',
         '風が吹いた。', '二通目の手紙だ。', '朝が来た。']


def sample(store):
    """Freeze the original order, then put the later letter into an earlier volume."""
    with tempfile.TemporaryDirectory() as temp:
        text = Path(temp) / '潮汐信箱.txt'
        text.write_bytes(''.join(f'{title}\n{line}\n' for title, line in zip(TITLES, LINES)).encode())
        work = Workshop(store)
        batch = work.start([str(text)])['id']
        limit = time.monotonic()+10
        while (state := work.get(batch))['stage'] != 'ready':
            if time.monotonic() >= limit:
                raise RuntimeError('章標範例未能匯入')
            time.sleep(.03)
        data = work.publish(batch, {'title':'潮汐信箱', 'request_key':'sample-labels',
                                    'entries':[{'id':state['entries'][0]['id'], 'order':1}]})
        bid = data['entries'][0]['book']
    preview = editions.preview(store, bid)
    frozen = editions.create(store, bid, dict(request_key='label-edition', title='潮汐信箱・匯出時的目錄',
                                              draft=True, acknowledge_saved=True, preview_revision=preview['revision']))
    change = dict(revision=volume_plan.view(store, bid)['revision'],
                  volumes=[dict(title='前卷', chapters=[0, 1, 2, 5]), dict(title='後卷', chapters=[3, 4, 6])])
    impact = volume_plan.change(store, bid, change)
    volume_plan.save(store, bid, dict(change, preview_revision=impact['preview_revision']))
    return bid, frozen['id']


def prepare_shelf(shelf):
    """Create an isolated preview. Never attach to an existing directory."""
    shelf.mkdir()
    store = Store(shelf)
    try:
        sample(store)
    finally:
        store.db.close()
    (shelf / '.wpf-preview').write_text('wpf-preview-v1', encoding='ascii')


class Captions(unittest.TestCase):
    def test_author_text_is_distinct_from_ids(self):
        names = chapter_labels.captions([(20, ' 0 '), (2, '00'), (17, '.5'), (6, '1.5'), (32, '15'),
                                         (7, 'xx'), (5, ''), (9, 'xx')])
        self.assertEqual(list(names.values())[:5], ['0','00','.5','1.5','15'])
        self.assertEqual(names[5], '未題名（目錄位置 7）')
        self.assertIn('目錄位置 6', names[7])
        self.assertIn('目錄位置 8', names[9])
        with self.assertRaises(ValueError):
            chapter_labels.captions([(3, 'a'), (3, 'a')])

    def test_reordered_work_and_frozen_edition(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp)/'library')
            try:
                book, edition = sample(store)
                order = [0,1,2,5,3,4,6]
                labels = chapter_labels.for_book(store, book)
                self.assertEqual(list(labels), order)
                self.assertEqual(labels[5], 'xx　手紙（同名章節　·　目錄位置 4）')
                self.assertEqual(labels[3], 'xx　手紙（同名章節　·　目錄位置 5）')
                self.assertEqual(labels[6], TITLES[6])
                work = native_reader._toc(store, book)['chapters']
                self.assertEqual([(c['id'], c['title']) for c in work], [(n,TITLES[n]) for n in order])
                frozen = native_reader._edition_toc(store, *native_reader._edition(store, edition))
                self.assertEqual([c['title'] for c in frozen['chapters']], TITLES)
                series = store.db.execute('SELECT series FROM series_books WHERE book=?',(book,)).fetchone()[0]
                sections = source_catalog.work(store, series, book)['sections']
                self.assertEqual([s['number'] for s in sections], list(range(len(TITLES))))
                self.assertEqual([s['number'] for s in sorted(sections,key=lambda s:s['contents_position'])], order)
                old = '第 6 章初稿已備妥，確認後可繼續長篇理解。'
                run = dict(config=json.dumps(dict(workflow=dict(review_mode='human', pause_at=['draft']))), book=book)
                message = manual_review.stop_reason(store,run,5,'translate',['example'],None)
                self.assertEqual(message, chapter_labels.pause_caption(store,book,old))
                self.assertIn(labels[5],message)
                self.assertEqual(chapter_labels.pause_caption(store,book,'第 6 章是原文'), '第 6 章是原文')
                result = native_knowledge._outcome(store,book,[dict(status='conflict',chapter=3,reason='已修改')],'reverted')
                self.assertEqual(result['conflicts'], [labels[3]+' · 已修改'])
                chapter_routes.remember(store,book,{'2':'zh-Hant'})
                with self.assertRaisesRegex(Conflict, '1\\.5　橋'):
                    chapter_routes.require_model(store,book,[2])
            finally:
                store.db.close()


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--prepare-window':
        folder = Path(sys.argv[2]).resolve()
        folder.mkdir()
        prepare_shelf(folder / 'library')
        (folder / '.native-install-test').write_text('synthetic', encoding='ascii')
    else:
        unittest.main()
