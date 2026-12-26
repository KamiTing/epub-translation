"""WPF-only integration check. Start with run_native_checks.py on Windows."""
import hashlib
import json
from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
from unittest.mock import patch

from test_profile_roundtrip import (JA, Store, book_pipeline, dumps, historical_profiles,
                                    host, message, model_reports, project_state, sample, server, transport)
from test_core_startup import fixture
import build_identity


ROOT = Path(__file__).resolve().parents[1]
TEXT = '「明天要出門嗎？」少女問道。庭中的白花隨風搖曳。'


def start_hosts(run, path):
    fixture(path)
    core = build_identity.build_core(ROOT)['core_build_id']
    args = [sys.executable, ROOT, path, core]
    with closing(sqlite3.connect(path/'library.sqlite')) as db:
        before = db.execute('SELECT id,receipt FROM requests').fetchall()
        assert len(before) == 1 and before[0][1]
    crash = json.loads(run('crash', *args, code=75))
    assert crash['second'] == 'library_busy'
    reopen = json.loads(run('resume', *args))
    assert reopen == dict(version=crash['version'], reopened=True, graceful=True)
    with closing(sqlite3.connect(path/'library.sqlite')) as db:
        assert before == db.execute('SELECT id,receipt FROM requests').fetchall()
        assert db.execute('SELECT count(*) FROM paragraph_drafts').fetchone()[0] == 1
    return dict(crash=crash, exit=75, reopen=reopen, preserved_receipts=len(before))


def prepare(path, old):
    # This is an incompatible input, never an accepted native profile. The two
    # existing copies and the database must all survive an unsuccessful Save.
    path.mkdir(parents=True)
    (path/'wpf-models.json').write_text(dumps(old), encoding='utf8')
    s = Store(path)
    with closing(s.db):
        book = s.import_book(sample(JA, JA), 'ja')
        project_state.save(s, book, 'setup', dict(version=0, data=dict(profiles=old)))
    return hashlib.sha256((path/'library.sqlite').read_bytes()).hexdigest()


def rejection(path, old, digest):
    reason = (path/'rejection.txt').read_text('utf8')
    assert 'Qwen4 僅供參考譯本提取' in reason and (path/'again.txt').read_text('utf8') == reason
    assert (path/'wpf-models.json').read_bytes() == dumps(old).encode()
    blocked = json.loads((path/'blocked.json').read_bytes())
    assert blocked == dict(old, translation={})
    try:
        book_pipeline.validate_profiles(blocked, 'ja')
    except ValueError as error:
        assert '初譯' in str(error)
    else:
        raise AssertionError('Unresolved role was accepted for new work')
    assert hashlib.sha256((path/'library.sqlite').read_bytes()).hexdigest() == digest
    with closing(sqlite3.connect((path/'library.sqlite').as_uri()+'?mode=ro', uri=True)) as db:
        row, = db.execute("SELECT data,version FROM project_sessions WHERE kind='setup'")
        assert json.loads(row[0])['profiles'] == old and row[1] == 1
        for table in ('jobs','requests','request_dispatches'):
            assert db.execute(f'SELECT count(*) FROM {table}').fetchone()[0] == 0
    draft = old['translation']
    return dict(model=draft['model'], endpoint=draft['base_url'], mode=draft['output_mode'],
                reason=reason, warning_on_open=True, blind_save_blocked=True, reopened=True,
                unchanged_database_sha256=digest, requests=0)


def delivery(path, old, number):
    # Only settings returned by the *second process's* ModelSettings.Profiles()
    # may reach the worker. The historical file is an independent oracle.
    actual = json.loads((path/'reopened.json').read_bytes())
    assert actual == json.loads((path/'wpf-models.json').read_bytes())
    for role in ('understanding', 'audit', 'reference'):
        assert actual[role] == old[role]
    draft = actual['translation']
    assert draft['model'] == f'fixture-chat-{number}' and draft['protocol'] == 'openai_chat'
    assert draft['local_only'] is True and host.target(draft) is None
    for field in ('base_url','output_mode','output_contract','conversion_policy','prompt_template'):
        assert draft[field] == old['translation'][field]
    book_pipeline.validate_profiles(actual, 'ja')
    received = []

    def respond(request, timeout):
        received.append((request.full_url, json.loads(request.data)))
        reply = TEXT if draft['output_mode'] == 'plain' else dumps(
            dict(translations=[dict(id=1,text=TEXT)],names=[],doubts=[]))
        return transport(message(reply))

    s = Store(path)
    with closing(s.db), patch.object(server, 'store', s):
        book = s.import_book(sample(JA, JA), 'ja')
        project_state.save(s, book, 'setup', dict(version=0, data=dict(profiles=actual)))
        restored = project_state.get(s, book, 'setup')['data']['profiles']
        assert restored == actual
        with patch('providers.urllib.request.build_opener') as opener, patch.object(host,'launch') as launch:
            opener.return_value.open.side_effect = respond
            job = server.start_job(dict(book=book, scope='chapter', chapter=0,
                                         config=restored['translation'], language_overrides={}))['id']
            limit = time.monotonic()+15
            while not server.controls[job]['finished'] and time.monotonic() < limit:
                time.sleep(.01)
            assert server.controls[job]['finished']
            launch.assert_not_called()
        state, error = s.db.execute('SELECT state,error FROM jobs WHERE id=?',(job,)).fetchone()
        assert state == 'completed', (state,error)
        request, = s.db.execute('SELECT id,receipt FROM requests')
    (url, wire), = received
    assert url == draft['base_url']+'/chat/completions' and wire['model'] == draft['model']
    assert 'enable_thinking' not in wire and 'reasoning_effort' not in wire
    assert ('response_format' in wire) == (draft['output_mode'] == 'structured')
    assert ('只輸出正文譯文' in wire['messages'][0]['content']) == (draft['output_mode'] == 'plain')
    if 'response_format' in wire:
        assert wire['response_format']['type'] == 'json_schema'
    # Reopen the SQLite library, link the reply, request, dispatch, report, job and selected revision.
    reopened = Store(path)
    with closing(reopened.db):
        book_pipeline.recover(reopened)
        assert project_state.get(reopened, book, 'setup')['data']['profiles'] == actual
        row, = reopened.db.execute("""SELECT r.id,r.receipt,d.state,j.config,u.selected,v.text
            FROM requests r JOIN request_dispatches d ON d.request=r.id JOIN jobs j ON j.id=r.job
            JOIN units u ON u.id=r.unit JOIN revisions v ON v.id=u.selected
            WHERE j.id=? AND j.state='completed'""",(job,))
        assert tuple(request) == tuple(row[:2]) and row[2] == 'receipted'
        receipt = json.loads(row[1])
        assert receipt['saved'] and receipt['candidate_id'] == row[4] and row[5] == TEXT
        job_config = json.loads(row[3])
        for field in ('model','base_url','output_mode','protocol','output_contract'):
            assert job_config[field] == draft[field]
        report = model_reports.read(reopened, row[0])
        assert report['protocol'] == 'openai_chat' and report['output_contract'] == draft['output_contract']
        assert report['effort_state'] == 'unknown'
        assert reopened.db.execute('SELECT count(*) FROM request_dispatches').fetchone()[0] == 1
    return dict(model=wire['model'], endpoint=url, mode=draft['output_mode'], contract=report['output_contract'],
                protocol=report['protocol'], simulated_requests=len(received), receipt=receipt['hash'],
                restored_selection=True, reopened=True)


def check(dotnet, probe, assembly, work):
    def run(op, *args, code=0):
        result = subprocess.run([dotnet, probe, assembly, op, *args], stdout=subprocess.PIPE, timeout=120)
        if result.returncode != code:
            raise RuntimeError(f'{op} failed with exit {result.returncode}, expected {code}')
        return result.stdout

    work.mkdir()
    configs = historical_profiles()
    assert len(configs) == 7
    assert [c['translation']['output_mode'] for c in configs] == [
        'legacy','plain','structured','plain','structured','legacy','plain']
    assert [c['translation']['base_url'] for c in configs] == (
        ['http://127.0.0.1:11441/v1']*6 + ['http://127.0.0.1:17401/v1'])
    (work/'cases.json').write_text(dumps(configs), encoding='utf8')
    digests = []
    for i, old in enumerate(configs, 1):
        (work/'allowed'/str(i)).mkdir(parents=True)
        digests.append(prepare(work/'rejected'/str(i), old))
    for branch in ('restore', 'corrected'):
        prepare(work/branch/'1', configs[0])
    startup = start_hosts(run, work/'host')
    run('save', work)
    run('reopen', work)
    choices = {}
    for branch, model in (('restore','sakura-14b-v2-nvfp4-fp8attn-q8embd.gguf'),('corrected','fixture-chat-1')):
        result = json.loads((work/branch/'1/reopened.json').read_bytes())
        assert result['translation']['model'] == model and result == dict(configs[0],translation=result['translation'])
        choices[branch] = model
    denied, allowed = [], []
    for i, old in enumerate(configs, 1):
        denied.append(rejection(work/'rejected'/str(i), old, digests[i-1]))
        allowed.append(delivery(work/'allowed'/str(i), old, i))
    return dict(host=startup, rejected=denied, allowed=allowed, explicit_choices=choices, real_model_requests=0)


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('Run without Python optimization')
    def offline(event, args):
        if event == 'socket.connect':
            raise AssertionError('Unexpected socket in offline fixture worker')
    sys.addaudithook(offline)
    print(json.dumps(check(*map(Path, sys.argv[1:])), ensure_ascii=False, indent=2))
