"""Lose an HTTP confirmation, query its receipt, then read the new draft on two packaged cores.

Use generated G0 cases, the trusted 0.45.1 backup and a fresh output directory.
This is an IPC compatibility check. It does not install software or start a desktop.
"""
import argparse
import contextlib
import http.client
import json
import os
from pathlib import Path
import queue
import shutil
import sqlite3
import sys
import subprocess
import threading
import time

WPF = Path(__file__).resolve().parents[1]
HOME = WPF.parent if (WPF.parent / 'core').is_dir() else WPF.parent / 'demo'
sys.path[:0] = [str(WPF / 'tools'), str(HOME / 'tests')]
import native_install
import native_package
from test_core_startup import launch, request

COMMAND = 'draft-disconnected-receipt-1'


def evidence(data, book, unit):
    with contextlib.closing(sqlite3.connect((data / 'library.sqlite').as_uri() + '?mode=ro', uri=True)) as db:
        def rows(sql, *args):
            return db.execute(sql, args).fetchall()
        protected = {t: rows('SELECT * FROM ' + t + ' ORDER BY rowid') for t in (
            'human_decisions', 'requests', 'request_dispatches', 'editions', 'edition_payloads',
            'edition_units', 'edition_reading', 'draft_copies', 'paragraph_drafts')}
        protected['files'] = {p.relative_to(data): p.read_bytes() for folder in ('editions', 'desktop-reading')
                              for p in (data / folder).rglob('*') if p.is_file()}
        selected, = rows('SELECT selected,version FROM units WHERE id=? AND book=?', unit, book)
        revisions = dict(rows('SELECT id,text FROM revisions WHERE unit=?', unit))
        drafts = rows('SELECT data FROM workspace_drafts WHERE unit=?', unit)
        receipts = rows('SELECT result FROM desktop_commands_v1 WHERE book=? AND command_id=?', book, COMMAND)
        return protected, selected, revisions, drafts, receipts


@contextlib.contextmanager
def running(data, package, version, core):
    with launch(package / 'engine', data, 'native', EPUB_DESKTOP_VERSION=version) as process:
        try:
            ready = queue.Queue()
            threading.Thread(target=lambda: ready.put(process.stdout.readline()), daemon=True).start()
            info = json.loads(ready.get(timeout=20))
            assert info.get('status') == 'ready', info.get('error_code')
            assert info['core_build_id'] == core and info['desktop_version'] == version
            yield info
        finally:
            process.stdin.close()
            try:
                exit_code = process.wait(15)
            except subprocess.TimeoutExpired:
                process.kill()
                raise
            if exit_code != 0:
                raise RuntimeError('Native host failed to exit cleanly')


def verify(app, previous, cases, work):
    if not __debug__:
        raise RuntimeError('Run without Python optimization')
    for name in list(os.environ):
        if name.startswith(('OPENAI_', 'ANTHROPIC_', 'GEMINI_', 'GOOGLE_', 'CODEX_')):
            del os.environ[name]
    version = json.loads((app / 'native.json').read_bytes())['desktop_version']
    native_install.validate(app, HOME, version, False)
    native_install.validate(previous, HOME, native_package.BASELINE, True)
    core = native_package.identity(app / 'engine')[1]
    new = app, version, core
    old = previous, native_package.BASELINE, native_install.PREVIOUS_CORE
    assert new[1] != old[1] and new[2] != old[2]
    source = cases / 'conflict'
    assert (source / '.wpf-preview').is_file()
    work.mkdir(parents=True, exist_ok=False)
    data = work / 'library'
    shutil.copytree(source, data)
    with contextlib.closing(sqlite3.connect((data / 'library.sqlite').as_uri() + '?mode=ro', uri=True)) as db:
        (book, unit), = db.execute('SELECT u.book,u.id FROM units u JOIN workspace_drafts d ON d.unit=u.id')
    prefix = '/desktop/v1/books/' + book + '/'
    before = evidence(data, book, unit)
    assert before[0]['draft_copies'] and before[0]['editions'] and before[0]['files'] and not before[-1]
    draft = json.loads(before[3][0][0])['text']
    assert draft == '未存的人工修改'

    def call(operation, **args):
        return request(host, prefix + operation, dict(api_version=1, **args))['data']

    def card():
        return next(u for u in call('snapshot', query={'chapter': 0})['snapshot']['units'] if u['id'] == unit)

    with running(data, *new) as host:
        row = card()
        assert (row['selected'], row['version']) == before[1]
        active, late = row['draft_items']
        assert active['id'] == 'active' and late['id'] != 'active'
        spec = dict(chapter=0, unit_id=unit, item_id=active['id'], item_version=active['version'],
                    **{k: row[k] for k in ('selected', 'version', 'source_sha256', 'draft_version')})
        preview = call('draft', spec=spec)
        assert preview['text'] == draft and not preview['adopt_blocked']
        body = dict(api_version=1, command_id=COMMAND, action='adopt_draft', spec=spec,
                    preview_revision=preview['preview_revision'])
        # Write exactly once. Close without reading the reply, even if it is already available.
        with contextlib.closing(http.client.HTTPConnection('127.0.0.1', host['port'], timeout=8)) as conn:
            conn.request('POST', prefix + 'confirm', json.dumps(body).encode(),
                         {'Authorization': 'Bearer ' + host['token'], 'Content-Type': 'application/json'})
        for _ in range(30):
            receipt = call('receipt', command_id=COMMAND)
            if receipt['state'] == 'saved':
                break
            time.sleep(0.1)
        assert receipt['state'] == 'saved' and receipt['resend'] is False
        assert receipt['previous'] == before[1][0] and receipt['preview_revision'] == preview['preview_revision']
        assert receipt['version'] == before[1][1] + 1 and receipt['selected'] not in before[2]
        assert card()['draft_items'] == [late]

    expected = receipt['selected'], receipt['version']

    def check():
        protected, selected, revisions, drafts, receipts = evidence(data, book, unit)
        assert protected == before[0], [k for k, v in protected.items() if before[0][k] != v]
        assert selected == expected and revisions == {**before[2], expected[0]: draft}
        assert not drafts and len(receipts) == 1 and json.loads(receipts[0][0]) == receipt

    check()
    for package in (old, new):
        with running(data, *package) as host:
            row = card()
            assert (row['selected'], row['version']) == expected
            assert call('receipt', command_id=COMMAND) == receipt
            if package == new:
                assert row['draft_items'] == [late]
        check()
    result = dict(hosts=[(v, b) for _, v, b in (new, old, new)], confirmations=1, resend=0,
                  receipts=1, new_revisions=1, late_copies_preserved=1, preserved=list(before[0]))
    (work / 'result.json').write_text(json.dumps(result, indent=2), encoding='utf8')
    print('PASS: one revision, one receipt and zero retries across', version, old[1], version)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('app', 'previous', 'cases', 'work'):
        parser.add_argument('--' + name, type=Path, required=True)
    verify(**{k: v.resolve() for k, v in vars(parser.parse_args()).items()})
