"""Rebuild the ten offline G0 controls. Never reads or edits an existing library."""
import argparse
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[3]
APP = ROOT / 'demo' if (ROOT / 'demo/core/server.py').is_file() else ROOT
WPF = ROOT / 'desktop-wpf'
sys.path[:0] = [str(WPF / 'tests'), str(WPF / 'tools'), str(APP / 'tests'), str(APP / 'core')]

import desktop_snapshot
import drafts
import native_reader
import prepare_sample
from store import Store
import test_pre_snapshot
from test_library_handoff import Transfer


def read_only(folder):
    path = (folder / 'library.sqlite').as_uri()
    return sqlite3.connect(path + '?mode=ro&immutable=1', uri=True)


def describe(folder):
    # The full local checkpoint never goes into a release or Git.
    with closing(read_only(folder)) as db:
        if db.execute('PRAGMA integrity_check').fetchone() != ('ok',) or db.execute(
                'PRAGMA foreign_key_check').fetchone():
            raise ValueError('合成資料庫未通過完整性檢查。')
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        keys = ('library_migrations', 'units', 'revisions', 'workspace_drafts', 'draft_copies',
                'draft_watermarks', 'human_decisions', 'paragraph_drafts', 'requests', 'request_dispatches',
                'desktop_commands_v1', 'jobs', 'book_pipelines', 'pipeline_chapters', 'editions')
        values = {k: db.execute('SELECT * FROM ' + k).fetchall() for k in keys if k in tables}
    files = {p.relative_to(folder).as_posix(): sha256(p.read_bytes()).hexdigest()
             for p in folder.rglob('*.epub')}
    marks = {p.relative_to(folder).as_posix(): json.loads(p.read_bytes())
             for p in (folder / 'desktop-reading').glob('*.json')}
    return dict(tables=values, files=files, bookmarks=marks)


def populate(folder):
    store = Store(folder)
    with closing(store.db):
        prepare_sample.populate(store)
        book, = store.db.execute("SELECT id FROM books WHERE title='月光信差'").fetchone()
        final, = store.db.execute("SELECT id FROM books WHERE title='雪國的鐘匠'").fetchone()
        chapter = native_reader.handle(store, 'books', book, dict(action='toc'))['chapters'][0]
        row = native_reader.handle(store, 'books', book, dict(action='page', chapter=0))['items'][2]
        mark = dict(chapter=0, chapter_id=chapter['chapter_id'], id=row['id'], order=row['order'],
                    source=False, start=0, length=2, selected=row['selected'], version=row['version'],
                    draft_version=row['draft_version'])
        (folder / 'desktop-reading').mkdir()
        (folder / 'desktop-reading' / f'work-{book}.json').write_text(json.dumps(
            dict(position=mark, marks=[mark], vertical=False, size=21)), encoding='utf8')
    (folder / '.wpf-preview').write_text('wpf-preview-v1', encoding='ascii')
    return book, final


def create(cases):
    Store(cases / 'empty').db.close()
    for schema in (8, 9):
        # Use the handoff suite's synthetic paused pipeline and receipt.
        fixture = Transfer()
        fixture.source = cases / f'paused-{schema}'
        fixture.paused(schema)
        with closing(read_only(fixture.source)) as db:
            if db.execute('SELECT MAX(version) FROM library_migrations').fetchone()[0] != schema:
                raise ValueError('測例版本錯誤。')
    for label, operation in (
        ('unknown', "UPDATE requests SET receipt=NULL; UPDATE request_dispatches SET state='sent'"),
        ('future', 'UPDATE library_migrations SET version=10'),
    ):
        shutil.copytree(cases / 'paused-9', cases / label)
        with closing(sqlite3.connect(cases / label / 'library.sqlite')) as db:
            db.executescript(operation)
    partial = Store(cases / 'partial')
    with closing(partial.db):
        test_pre_snapshot.create_example(partial)
        test_pre_snapshot.save_parts(partial, [1])
    book, final = populate(cases / 'clean')
    actions = {}
    for label in ('clean', 'conflict', 'copy', 'final'):
        path = cases / label
        bid = final if label == 'final' else book
        if label != 'clean':
            shutil.copytree(cases / 'clean', path)
        store = Store(path)
        with closing(store.db):
            unit = store.units(bid)['items'][0]['id']
            if label != 'clean':
                old = drafts.get(store, unit)
                for text in ('未存的人工修改', '另一視窗的版本'):
                    drafts.save(store, unit, dict(version=old['version'], data=dict(
                        version=old['base'], text=text)))
                if label == 'copy':
                    drafts.discard(store, unit, dict(version=old['version'] + 1))
        # Reopen from disk before checking the displayed action state.
        store = Store(path)
        with closing(store.db):
            card = desktop_snapshot.snapshot(store, bid, dict(chapter=0, include_text=True))['units'][0]
            state = {k: card['actions'][k] for k in ('edit', 'confirm')}
            if any(v['enabled'] != (label in ('clean', 'copy')) for v in state.values()):
                raise ValueError('手改或定案的基準已改變，請查看 ' + label)
            if (card['finalization'] == 'finalized') != (label == 'final'):
                raise ValueError('定案紀錄異常。')
            actions[label] = dict(book=bid, unit=unit, actions=state)
    return dict(actions=actions, cases={p.name: describe(p) for p in sorted(cases.iterdir())})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path, help='new directory outside an existing library')
    args = parser.parse_args()
    dest = args.destination.resolve()
    if os.path.lexists(args.destination) or not dest.parent.is_dir() or any(
            (p / db).exists() for p in dest.parents for db in ('library.sqlite', 'reader.sqlite')):
        parser.error('請在書庫外指定全新的目錄，其父目錄須存在。')
    with TemporaryDirectory(dir=dest.parent) as tmp:
        work = Path(tmp) / 'new'
        cases = work / 'cases'
        cases.mkdir(parents=True)
        result = create(cases)
        (work / 'checkpoint.json').write_text(json.dumps(result, ensure_ascii=False,
                                                       indent=2), encoding='utf8')
        if os.path.lexists(dest):
            raise FileExistsError(dest)
        work.rename(dest)
    print('G0 controls:', ', '.join(sorted(result['cases'])))


if __name__ == '__main__':
    main()
