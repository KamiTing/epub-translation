"""Launch real loopback cores against disposable copies only. No inference or GUI."""
import contextlib
import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from test_pre_snapshot import create_example, save_parts, Store

import build_identity
import library_lock
import migrations


ROOT = Path(__file__).resolve().parents[1]
NATIVE_VERSION = '0.0.0-native-check'


def fixture(folder):
    data = Path(folder)
    s = Store(data)
    try:
        bid, chapter, ids, pick = create_example(s)
        save_parts(s, [1])
    finally:
        s.db.close()
    return ids


def launch(root, data, host='standalone', **overrides):
    env = {k:v for k,v in os.environ.items()
           if not k.startswith('EPUB_') and k not in ('PYTHONPATH','PYTHONHOME')}
    env.update(EPUB_DATA_DIR=str(data), PYTHONUTF8='1')
    if host != 'standalone':
        env.update(EPUB_DESKTOP_HOST=host, EPUB_DESKTOP_VERSION=NATIVE_VERSION,
                   EPUB_DESKTOP_API='1', EPUB_DESKTOP_LIBRARY=str(migrations.SCHEMA),
                   EPUB_DESKTOP_WATCH='stdin')
    env.update(overrides)
    return subprocess.Popen([sys.executable,'-B','-X','utf8',str(root/'core/server.py')], cwd=root, env=env,
                            stdout=subprocess.PIPE,stderr=subprocess.PIPE,stdin=subprocess.PIPE,
                            encoding='utf8',creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))


def request(info, path, body=None, *, auth=True, expected=200):
    headers = {'Content-Type':'application/json'}
    if auth:
        headers['Authorization'] = 'Bearer '+info['token']
    conn = http.client.HTTPConnection('127.0.0.1', info['port'], timeout=8)
    try:
        conn.request('POST' if body is not None else 'GET', path,
                     json.dumps(body).encode() if body is not None else None, headers)
        r = conn.getresponse()
        data = json.loads(r.read())
        if r.status != expected:
            raise AssertionError((path,r.status))
        return data
    finally:
        conn.close()


class Startup(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='.pre04-',dir=ROOT)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.data = self.root/'目錄 with spaces'
        self.ids = fixture(self.root/'seed')
        shutil.copytree(self.root/'seed',self.data)
        self.portable = self.root/'standalone'
        self.core = build_identity.export_core(ROOT,self.portable)

    def reject(self, root, host, reason, **overrides):
        with launch(root,self.data,host,**overrides) as process:
            try:
                out, err = process.communicate(timeout=12)
            except subprocess.TimeoutExpired:
                process.kill()
                raise
            self.assertNotEqual(process.returncode,0)
            self.assertNotIn('token',out)
            self.assertNotIn(str(self.data),out+err)
            reply = json.loads(out)
            self.assertEqual((reply['status'],reply['error_code']),('error',reason))
            self.assertNotIn('port',reply)
            self.assertFalse(reply['resend'])

    @contextlib.contextmanager
    def running(self, root, host='standalone'):
        import queue
        import threading
        with launch(root,self.data,host) as process:
            try:
                lines = queue.Queue()
                threading.Thread(target=lambda:lines.put(process.stdout.readline()),daemon=True).start()
                ready = json.loads(lines.get(timeout=15))
                self.assertEqual(ready['status'],'ready')
                self.assertEqual(ready['desktop_host'],host)
                self.assertEqual(ready['core_build_id'],self.core['core_build_id'])
                self.assertEqual(ready['desktop_version'],None if host=='standalone' else NATIVE_VERSION)
                self.assertEqual(ready['api_version'],1)
                self.assertEqual(ready['library_version'],migrations.SCHEMA)
                request(ready,'/desktop/v1',auth=False,expected=401)
                info = request(ready,'/desktop/v1')
                self.assertEqual({k:ready[k] for k in info},info)
                self.assertNotIn('token',info)
                yield process,ready
                if process.poll() is None:
                    request(ready,'/shutdown',{})
                self.assertEqual(process.wait(10),0)
            finally:
                if process.poll() is None:
                    process.stdin.close()
                    try:
                        process.wait(4)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(5)

    def read_partial(self, ready):
        reply = request(ready,'/desktop/v1/books/example/snapshot',dict(api_version=1,query=dict(chapter=0)))
        snap = reply['data']['snapshot']
        self.assertEqual(snap['counts']['saved_paragraphs'],1)
        self.assertEqual(snap['counts']['selected_units'],0)
        self.assertEqual(snap['missing'],[self.ids[0],self.ids[2]])
        self.assertEqual(snap['paragraphs'][1]['partial_request'],'request-2')
        self.assertEqual([r['request'] for r in snap['receipts']],['request-2'])
        return reply['data']['cursor']

    def test_portable_and_desktop_cannot_take_each_others_library(self):
        self.assertEqual({p.name for p in self.portable.iterdir()},{'core','requirements.lock.txt'})
        with self.running(self.portable) as (_,ready):
            v = request(ready,'/health')['build']
            self.assertEqual(v,self.core)
            self.reject(ROOT,'native','library_busy')
            before = self.read_partial(ready)
        with self.running(ROOT,'native') as (owner,ready):
            self.assertEqual(request(ready,'/health')['build'],self.core)
            self.reject(ROOT,'native','library_busy')
            self.reject(self.portable,'native','library_busy')
            self.assertNotEqual(before['stream_id'],self.read_partial(ready)['stream_id'])
            # The pipe belongs to this host alone. EOF simulates its disappearance.
            owner.stdin.close()
            self.assertEqual(owner.wait(10),0)
        with self.running(self.portable,'native') as (_,ready):
            self.read_partial(ready)

    def test_refused_boot_does_not_migrate_recover_or_clean_imports(self):
        file = self.data/'library.sqlite'
        old = migrations.SCHEMA-1
        with contextlib.closing(sqlite3.connect(file)) as db, db:
            db.execute('UPDATE library_migrations SET version=?',(old,))
            db.execute("INSERT INTO book_pipelines VALUES('old','example','{}','running',0,NULL)")
        imports = self.data/'.imports'
        imports.mkdir(exist_ok=True)
        marker = 'a'*32
        (imports/(marker+'.json')).write_text(json.dumps(dict(id=marker,stage='queued')),encoding='utf8')
        source = imports/(marker+'.twbook')
        source.write_text('synthetic',encoding='utf8')
        def read():
            with contextlib.closing(sqlite3.connect(file.as_uri()+'?mode=ro',uri=True)) as db:
                return db.execute("""SELECT (SELECT MAX(version) FROM library_migrations),
                                      state FROM book_pipelines WHERE id='old'""").fetchone()
        def untouched():
            self.assertEqual(read(),(old,'running'))
            self.assertFalse((self.data/'backups').exists())
            self.assertEqual(source.read_text(encoding='utf8'),'synthetic')
        self.reject(self.portable,'native','incompatible_api',EPUB_DESKTOP_API='2')
        self.reject(ROOT,'native','incompatible_api',EPUB_DESKTOP_VERSION='invalid-version')
        self.reject(ROOT,'electron','incompatible_api',EPUB_DESKTOP_VERSION=self.core['core_version'])
        self.reject(self.portable,'native','incompatible_api',EPUB_DESKTOP_LIBRARY='999')
        self.assertFalse((self.data/'.library.lock').exists())
        untouched()
        with library_lock.acquire(self.data):
            self.reject(self.portable,'native','library_busy')
            self.reject(ROOT,'native','library_busy')
            untouched()
        with self.running(self.portable,'native'):
            self.assertEqual(read(),(migrations.SCHEMA,'paused'))
            self.assertEqual(len(list((self.data/'backups').glob('*.sqlite'))),1)
            self.assertFalse(source.exists())
        with self.running(ROOT,'native'):
            self.assertEqual(read(),(migrations.SCHEMA,'paused'))
            self.assertEqual(len(list((self.data/'backups').glob('*.sqlite'))),1)

    def test_newer_library_refuses_recovery_and_releases_ownership(self):
        path = self.data/'library.sqlite'
        newer = migrations.SCHEMA+1
        with contextlib.closing(sqlite3.connect(path)) as db, db:
            db.execute('UPDATE library_migrations SET version=?',(newer,))
            db.execute("INSERT INTO book_pipelines VALUES('future','example','{}','running',0,NULL)")
        before = hashlib.sha256(path.read_bytes()).digest()
        self.reject(self.portable,'native','incompatible_api')
        self.assertEqual(hashlib.sha256(path.read_bytes()).digest(),before)
        with library_lock.acquire(self.data), contextlib.closing(
                sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
            self.assertEqual(db.execute('SELECT MAX(version) FROM library_migrations').fetchone()[0],newer)
            self.assertEqual(db.execute("SELECT state FROM book_pipelines WHERE id='future'").fetchone()[0],'running')
            self.assertFalse((self.data/'backups').exists())


if __name__ == '__main__':
    unittest.main()
