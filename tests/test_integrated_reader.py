"""The editable native reader shares the existing Store, including series membership."""
from contextlib import closing
from pathlib import Path
import json
import sqlite3
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'core'), str(ROOT / 'desktop-wpf/tools')]

import chapter_routes
import desktop_snapshot
import editions
import library_handoff
import native_reader
import prepare_sample
from store import Store, Conflict, uid

# Original short fixture, no external service or private book.
BOOKS = {
    '星港郵便局　上巻': [
        ('岬に青い灯がともった。', '岬角亮起一盞藍燈。'),
        ('風がやんだ。', '風停了。'),
        ('霧が晴れた。', '霧散了。'),
        ('小さな船が港に入ってきた。', '小船駛進了港口。'),
        ('「配達をお願いします」', '「麻煩你送一封信。」'),
        ('封筒には、明日の日付が書かれていた。', '信封上寫的是明天的日期。')],
    '星港郵便局　下巻': [
        ('風がやんだ。', '風停了。'),
        ('港にはもう誰もいなかった。', '港邊已經空無一人。')],
    '雪の標本': [
        ('風がやんだ。', '風停了。'),
        ('白い結晶が手のひらに落ちた。', '白色結晶飄落掌心。')]
}


def example(folder, preview=False):
    folder.mkdir()
    keys = []
    series = uid()
    s = Store(folder)
    with closing(s.db):
        for i,(title,lines) in enumerate(BOOKS.items()):
            book = s.import_book(prepare_sample.make_epub(title, lines), 'ja', 'source')
            keys.append(book)
            with s.db:
                if i == 0:
                    s.db.execute('INSERT INTO series VALUES(?,?,?)',(series,'星港郵便局',time.time()))
                if i < 2:
                    s.db.execute("INSERT INTO series_books VALUES(?,?,?,'main',?)",(series,book,i+1,time.time()))
                chapter_routes.record_choice(s, book, {'0':'ja'}, {'0':'ja'})
            for unit,(original,target) in zip(s.units(book)['items'], lines, strict=True):
                if unit['source_text'] != original:
                    raise ValueError('Unexpected paragraph split')
                s.revision(unit, target, '驗收範例', select=True)
        snap = editions.preview(s, keys[0])
        frozen = editions.create(s, keys[0], dict(request_key='before-edits', draft=True, acknowledge_saved=True,
            title='星港郵便局　初版', preview_revision=snap['revision']))['id']
    if preview:
        (folder/'.wpf-preview').write_text('wpf-preview-v1',encoding='ascii')
    return keys, frozen


def read(s,book,op='open',**data):
    return native_reader.handle(s,'books',book,dict(action='document',op=op,chapter=0,**data))


class SharedReader(unittest.TestCase):
    def test_reopen_with_installer_schema_policy(self):
        import native_package
        with tempfile.TemporaryDirectory() as tmp:
            home=Path(tmp)/'library'
            example(home)
            native_package.check_library(home)
            with closing(sqlite3.connect(home/'library.sqlite')) as db:
                db.execute("PRAGMA trusted_schema=OFF")
                self.assertEqual(db.execute("PRAGMA quick_check").fetchone(),('ok',))

    def test_model_writes_stay_outside_engine(self):
        from model_runtime import runtime_dir
        from unittest.mock import patch
        import local_services
        import llama_draft
        with tempfile.TemporaryDirectory() as tmp:
            home=Path(tmp)
            exe=home/'sakura-nvfp4-work/llama-cpp/llama-server.exe'
            weights=home/'local-inference/models'/llama_draft.PROFILES['sakura'][2]
            for f in (exe,weights):
                f.parent.mkdir(parents=True)
                f.touch()
            self.assertEqual(runtime_dir(home),home/'.runtime')
            for package, expected in [(home/'preview',home/'preview/.runtime'),
                                      (home/'.runtime/wpf',home/'.runtime')]:
                engine=package/'engine'
                engine.mkdir(parents=True)
                (package/'native.json').touch()
                if package.name=='wpf':
                    (package/'installed.version').touch()
                (engine/'inference.path').write_text(str(home),encoding='utf8')
                self.assertEqual(runtime_dir(engine),expected)
                with patch('local_services.check_start'), patch('subprocess.Popen') as run:
                    local_services.launch(engine,'sakura')
                    self.assertEqual(Path(run.call_args.kwargs['stdout'].name),expected/'llama-sakura.log')
                self.assertEqual([f.name for f in engine.iterdir()],['inference.path'])


    def test_book_isolation_stale_guard_and_frozen_edition(self):
        with tempfile.TemporaryDirectory() as folder:
            home=Path(folder)/'library'
            (first,second,single),edition=example(home)
            s=Store(home)
            with closing(s.db):
                original=read(s, first)
                others=[read(s,key)['text'] for key in (second,single)]
                memory=editions.file_bytes(s,edition)
                anchor=original['text'].index('風停了。')
                command=uid()
                edit=dict(expected=original['version'], command=command,
                          edits=[dict(start=anchor,end=anchor+2,old='風停',replacement='晚風停')])
                read(s,first,'commit',**edit)
                result=read(s,first,'receipt',command=command)
                self.assertEqual(result['status'],'saved')
                self.assertEqual(read(s,first)['text'],original['text'].replace('風停','晚風停'))
                self.assertEqual([read(s,key)['text'] for key in (second,single)],others)
                self.assertEqual(desktop_snapshot.snapshot(s,first,dict(chapter=0,include_text=True))
                                 ['paragraphs'][1]['target'],'晚風停了。')
                for book in (first,second,single):
                    with self.assertRaises((Conflict,ValueError)):
                        read(s,book,'commit',**dict(edit,command=uid()))
                with self.assertRaises(ValueError):
                    native_reader.handle(s,'editions',edition,dict(action='document',op='open',chapter=0))
                self.assertEqual(editions.file_bytes(s,edition), memory)
            reopened=Store(home)
            with closing(reopened.db):
                self.assertIn('晚風停了。',read(reopened, first)['text'])
                self.assertEqual([read(reopened,key)['text'] for key in (second,single)],others)
                self.assertEqual(editions.file_bytes(reopened,edition),memory)

    def test_pending_input_stops_handoff_before_switching(self):
        with tempfile.TemporaryDirectory() as folder:
            home=Path(folder)/'library'
            ids,_=example(home)
            pending=home/'desktop-reading'/('work-'+ids[0]+'.reader-pending')
            pending.parent.mkdir(exist_ok=True)
            pending.write_bytes(b'pending')
            s=Store(home)
            with closing(s.db):
                with self.assertRaisesRegex(Conflict,'閱讀器'):
                    editions.preview(s,ids[0])
                self.assertIn('publication',editions.preview(s,ids[1]))
            copy=Path(folder)/'backup'
            with self.assertRaisesRegex(library_handoff.Refused,'閱讀器'):
                library_handoff.transfer(ROOT/'core',home,copy,stage=True)
            self.assertFalse(copy.exists())
            self.assertEqual(pending.read_bytes(),b'pending')


if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--window':
        root=Path(sys.argv[2]).resolve()
        root.mkdir()
        ids,eid=example(root/'library', preview=True)
        (root/'reader-fixture.json').write_text(json.dumps(dict(books=ids,edition=eid)),encoding='ascii')
    else:
        unittest.main()
