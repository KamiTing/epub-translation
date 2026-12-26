"""從已凍結的 0.45.1、D 與 R05 實際入口驗交接，只建立自寫書及隔離副本。"""
from contextlib import closing, contextmanager
from hashlib import sha256
from http.client import HTTPConnection
import json
import os
from pathlib import Path
from queue import Queue
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

import reader_handoff as handoff
from reader_backup import restore
from reader_sample import make_source
from reader_session import Session


HOME = Path(__file__).resolve().parents[2]
OUTPUTS = Path(os.environ.get('READER_R06_FROZEN_OUTPUTS') or
               next((folder for folder in HOME.parents if folder.name == 'outputs'), HOME / 'outputs'))
OLD = OUTPUTS / 'WPF-0.45.1/engine/core/server.py'
D = OUTPUTS / 'Native-Only-D/0.46.0-rc.6/engine/core/server.py'
R05 = OUTPUTS / 'Reader-R05/engine/experiments/reader/reader_session.py'
PY = [sys.executable, '-B', '-X', 'utf8']
HASHES = {
    OLD: 'fb7e23ec38aceca5bc46476c2ce25795f324ce35a3536ceb2e3b9d4d6454885f',
    D: 'cdbd43083a6939b3bcec98cfbfc03af6513ff592472b1b4b1b9eedc461d679c3',
    R05: 'be9e2a4c2a396e25eabba9371abd363315bded0f9de9b39a1cbee81e6a777e33',
}


def _env(folder, script):
    safe = {k: os.environ[k] for k in ('SYSTEMROOT', 'PATH', 'TEMP', 'TMP', 'WINDIR') if k in os.environ}
    return dict(safe, EPUB_DATA_DIR=str(folder), EPUB_DESKTOP_HOST='native', EPUB_DESKTOP_API='1',
                EPUB_DESKTOP_LIBRARY='9', EPUB_DESKTOP_WATCH='stdin',
                EPUB_DESKTOP_VERSION='0.45.1' if script == OLD else '0.46.0-rc.6')


@contextmanager
def _server(script, folder):
    with subprocess.Popen([*PY, script], env=_env(folder, script), cwd=folder.parent,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW) as proc:
        try:
            replies = Queue()
            Thread(target=lambda: replies.put(proc.stdout.readline()), daemon=True).start()
            ready = json.loads(replies.get(timeout=30))
            if ready['status'] != 'ready':
                raise AssertionError(ready.get('error_code'))

            def request(path, body=None):
                # 只對剛啟動的本機核心發送書庫操作，不使用代理或真實模型。
                with closing(HTTPConnection('127.0.0.1', ready['port'], timeout=10)) as conn:
                    payload = None if body is None else json.dumps(body).encode()
                    conn.request('GET' if body is None else 'POST', path, payload,
                                 {'Authorization': 'Bearer ' + ready['token'], 'Content-Type': 'application/json'})
                    response = conn.getresponse()
                    return response.status, json.loads(response.read())

            yield request
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                raise
        if proc.returncode != 0:
            raise AssertionError('核心未正常關閉')


def _hashes(root):
    return {p.relative_to(root): sha256(p.read_bytes()).hexdigest() for p in root.rglob('*') if p.is_file()}


@unittest.skipUnless(os.name == 'nt', '交接限 Windows')
class FrozenEntries(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not all(p.is_file() for p in HASHES):
            if 'READER_R06_FROZEN_OUTPUTS' in os.environ:
                raise AssertionError('指定目錄缺少驗證用的三個凍結入口')
            raise unittest.SkipTest('需另備 0.45.1、D 及 R05 的實際入口才可執行')
        for entry, expected in HASHES.items():
            if sha256(entry.read_bytes()).hexdigest() != expected:
                raise AssertionError('驗證所需的凍結入口版本不符')
        temp = TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.seed = Path(temp.name) / '原庫'
        cls.book = make_source(cls.seed)
        cls.baseline = _hashes(cls.seed)

    def _denied(self, script, root, reason):
        run = subprocess.run([*PY, script], cwd=root.parent, env=_env(root, script),
                             input=b'', capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(run.returncode, 2)
        response = json.loads(run.stdout)
        self.assertEqual((response['status'], response['error_code'], response['resend']), ('error', reason, False))
        self.assertFalse({'port', 'token'} & response.keys())

    def _round_trip(self, script):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            root, before, saved, old = [base / name for name in ('交接庫', '接手前', '回退前', '相容稿')]
            handoff.stage(self.seed, root)
            with _server(script, root) as core:
                status, preview = core(f'/books/{self.book}/export-preview')
                self.assertEqual(status, 200)
                first = core(f'/books/{self.book}/units?chapter=0')[1]['items'][0]
                with self.assertRaisesRegex(ValueError, '使用中|關閉'):
                    handoff.upgrade(root, self.book, before)
                self.assertFalse(before.exists())
                self.assertFalse((root / 'reader.sqlite').exists())
                self.assertEqual(core('/health')[0], 200)
            handoff.upgrade(root, self.book, before)
            with closing(Session(root)) as session:
                self._denied(script, root, 'library_busy')
                session.request('commit', chapter=0, change=dict(command='new', expected=0, edits=[
                    dict(start=0, end=0, old='', replacement='新版。')]))
                current = session.h.read(self.book, 0)
            protected = _hashes(root)
            self._denied(script, root, 'incompatible_api')
            with closing(Session(root)) as reopened:
                self.assertEqual(reopened.h.read(self.book, 0), current)
            self.assertEqual(_hashes(root), protected)
            self.assertEqual(handoff.rollback(root, saved, old), 1)
            self._denied(script, root, 'incompatible_api')
            with self.assertRaisesRegex(ValueError, '停用'):
                Session(root)
            with _server(script, old) as core:
                status, item = core('/units/' + first['id'])
                self.assertEqual(status, 200)
                self.assertEqual(item['translation'], current.paragraphs[0])
                self.assertTrue(item['locked'])
                self.assertNotEqual(first['selected'], item['selected'])
                self.assertEqual(core('/units/' + first['id'] + '/edit',
                                      dict(version=first['version'], text='過期選稿。'))[0], 409)
                publish = dict(request_key='pre-upgrade', draft=True, acknowledge_saved=True,
                               preview_revision=preview['revision'])
                self.assertEqual(core(f'/books/{self.book}/editions', publish)[0], 409)
                new_preview = core(f'/books/{self.book}/export-preview')[1]['revision']
                self.assertNotEqual(new_preview, preview['revision'])
                self.assertEqual(core(f'/books/{self.book}/editions', dict(publish, request_key='current-version',
                                                                        preview_revision=new_preview))[0], 200)
            restored = base / '找回新版'
            restore(saved, restored)
            self._denied(script, restored, 'incompatible_api')
            with closing(Session(restored)) as recovered:
                self.assertEqual(recovered.h.read(self.book, 0), current)
                self.assertEqual(recovered.h.get_receipt('new')['version'], 1)
            self.assertEqual(_hashes(self.seed), self.baseline)
            self.assertEqual(sha256(script.read_bytes()).hexdigest(), HASHES[script])

    def test_native_release_0451(self):
        self._round_trip(OLD)

    def test_native_only_d(self):
        self._round_trip(D)

    def test_frozen_reader_cannot_open_edit_export_or_reimport_selection(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / '書庫'
            handoff.stage(self.seed, root)
            handoff.upgrade(root, self.book, base / '備份')
            with closing(Session(root)) as session:
                session.h.commit(self.book, 0, 'new', 0, [dict(start=0, end=0, old='', replacement='新稿')])
            initial = _hashes(root)
            requests = [dict(op='start'), dict(op='commit', chapter=0, owner=self.book,
                change=dict(command='r05', expected=1, edits=[dict(start=0, end=0, old='', replacement='舊稿')])),
                dict(op='preview', owner=self.book, chapter=0, expected=1)]
            run = subprocess.run([*PY, R05, root], cwd=base, env=_env(root, R05),
                                 input=b''.join(json.dumps(r).encode() + b'\n' for r in requests),
                                 capture_output=True, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(run.returncode, 0)
            responses = [json.loads(line) for line in run.stdout.splitlines()]
            self.assertEqual(len(responses), len(requests))
            for result in responses:
                self.assertFalse(result['ok'])
                self.assertIn('副本', result['error'])
            clone = base / '過期選稿'
            run = subprocess.run([*PY, R05, clone, '--copy', root, '--book', self.book], cwd=base,
                                 env=_env(root, R05), input=b'', capture_output=True, timeout=20,
                                 creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertNotEqual(run.returncode, 0)
            self.assertIn(b'no such table: books', run.stderr)
            self.assertFalse(clone.exists())
            self.assertEqual(_hashes(root), initial)


if __name__ == '__main__':
    unittest.main()
