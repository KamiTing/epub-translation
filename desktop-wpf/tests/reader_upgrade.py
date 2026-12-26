"""Rehearse reader edits across installed WPF versions in a new synthetic home."""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[1]
REPLACEMENT = '晚風停了。'


def check(ok, message):
    if not ok:
        raise AssertionError(message)


def installed_reader():
    """Run in a fresh -I interpreter with only the installed core and this test directory."""
    def offline(event, args):
        if event in ('socket.connect', 'socket.getaddrinfo', 'socket.sendto', 'subprocess.Popen', 'os.system'):
            raise PermissionError('Offline reader test')

    sys.addaudithook(offline)
    import editions
    import library_lock
    import native_reader
    import paragraph_joins
    import store

    home = Path.cwd()
    core = home / '.runtime/wpf/engine/core'
    check((home / '.native-install-test').read_bytes() == b'synthetic', 'Not a synthetic installation')
    for module in (editions, library_lock, native_reader, paragraph_joins, store):
        check(Path(module.__file__).resolve().parent == core, 'Incorrect core for ' + module.__name__)
    spec = json.load(sys.stdin)
    ids, edition = spec['books'], spec['edition']
    first, second, single = ids
    original = spec['targets'][0].copy()
    edited = spec['edited']

    with library_lock.acquire(home / 'data'), closing((s := store.Store(home / 'data')).db) as db:
        def page(kind, key):
            return native_reader.handle(s, kind, key, dict(action='page', chapter=0))['items']

        def document(op='open', **body):
            return native_reader.handle(s, 'books', first, dict(action='document', chapter=0, op=op, **body))

        def commit(doc, start, end, old, replacement):
            edit = dict(start=start, end=end, old=old, replacement=replacement)
            result = document('commit', expected=doc['version'], command=store.uid(), edits=[edit])
            check(result['status'] == 'saved' and result['version'] != doc['version'], 'Edit not saved')
            return result

        if spec['write']:
            doc = document()
            span = doc['spans'][1]
            doc = commit(doc, span['start'], span['end'], original[1], REPLACEMENT)
            before = [(r['selected'], r['version']) for r in doc['spans']]
            seam = doc['spans'][1]['end']
            doc = commit(doc, seam, seam + 1, '\n', '')
            check(before == [(r['selected'], r['version']) for r in doc['spans']], 'Join changed selected text')
        if edited:
            spec['targets'][0][1] = REPLACEMENT
        groups = {row['id']: row['series_id'] for row in s.books()}
        check(set(groups) == set(ids) and groups[first] and groups[first] == groups[second]
              and groups[single] is None, 'Series or independent book changed')
        check(editions.row(s, edition)['project'] == first, 'Frozen edition detached')
        check([r['target'] for r in page('editions', edition)] == original, 'Frozen text changed')
        frozen = hashlib.sha256(editions.file_bytes(s, edition)).hexdigest()
        selections, joins = [], []
        for book, targets in zip(ids, spec['targets'], strict=True):
            rows = page('books', book)
            check([r['target'] for r in rows] == targets, 'Working text changed')
            joined = edited and book == first
            for field, index in (('join_next', 1), ('join_previous', 2)):
                check([i for i, r in enumerate(rows) if r[field]] == ([index] if joined else []),
                      'Incorrect visible join')
            edges = paragraph_joins.pairs(s, book)
            check(len(edges) == int(joined), 'Incorrect stored join count')
            joins.extend(edges)
            selections.extend((r['id'], r['selected'], r['version']) for r in rows)
        if not spec['baseline']:
            lines = spec['targets'][0].copy()
            if edited:
                lines[1:3] = [''.join(lines[1:3])]
            doc = document()
            check(doc['text'] == '\n'.join(lines), 'Document differs from saved work')
            if edited:
                check(doc['can_undo'], 'Missing document history')
        revisions = db.execute('SELECT count(*) FROM revisions').fetchone()[0]
        check(revisions == len(selections) + int(edited), 'Unexpected revision history')
        check(not db.execute('SELECT 1 FROM request_dispatches').fetchone(), 'Unexpected model dispatch')
        print(json.dumps(dict(series=groups, selections=selections, joins=joins,
                              revisions=revisions, edition_sha256=frozen)))


def inspect(home, fixture, *, baseline=False, edited=False, write=False):
    code = ('import sys;sys.path[:0]=sys.argv[1:3];'
            'from reader_upgrade import installed_reader;installed_reader()')
    spec = dict(fixture, baseline=baseline, edited=edited, write=write)
    result = subprocess.check_output([sys.executable, '-I', '-B', '-X', 'utf8', '-c', code,
                                     home / '.runtime/wpf/engine/core', HERE],
                                     cwd=home, input=json.dumps(spec).encode(), timeout=90)
    return json.loads(result)


def rehearse(candidate, previous, output):
    sys.path[:0] = [str(HERE), str(SOURCE / 'tests')]
    import installation as base
    from test_integrated_reader import BOOKS, example

    handoff, package, installer = base.handoff, base.package, base.installer
    candidate = handoff._directory(candidate.absolute())
    previous = handoff._directory(previous.absolute())
    output = handoff._directory(output.absolute().parent) / output.name
    check(output.name and not os.path.lexists(output) and not any(
        output.is_relative_to(p) for p in (candidate, previous, SOURCE)), 'Use a new independent output folder')
    check(not any(p.name.lower() in ('data', '.runtime') for p in (output, *output.parents))
          and not any((p / handoff.DB).exists() for p in output.parents), 'Output is inside an installation')
    version = json.loads(package.regular(candidate / package.MANIFEST).read_bytes())['desktop_version']
    check(version != package.BASELINE and (previous / package.MARKER).read_text().strip() == package.BASELINE,
          'Expected a candidate and the archived 0.45.1 installation')
    output.mkdir()
    home = output / 'home'
    home.mkdir()
    (home / '.native-install-test').write_bytes(b'synthetic')
    shutil.copyfile(SOURCE / base.ENTRY, home / base.ENTRY)
    shutil.copytree(SOURCE / 'core', home / 'core', ignore=shutil.ignore_patterns('__pycache__'))
    data, active = home / 'data', home / '.runtime/wpf'
    keys, frozen = example(data)
    fixture = dict(books=keys, edition=frozen, targets=[[t for _, t in rows] for rows in BOOKS.values()])
    with base.library_lock.acquire(data):
        pass  # Create the normal lock file before comparing the complete directory.
    log = dict(status='running', candidate=version, baseline=package.BASELINE, operations=[])

    def save():
        (output / 'results.json').write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding='utf8')

    def switch(name, rollback=False):
        log['active'] = name
        save()
        before = base.tree(data)
        backup = output / ('before-' + name)
        target = package.BASELINE if rollback else version
        report = installer.install(previous if rollback else candidate, home, backup, target, rollback=rollback)
        check(base.tree(data) == before, 'Installer changed the library: ' + name)
        check(base.snapshot(data) == base.snapshot(backup), 'Incomplete backup: ' + name)
        with base.database(data) as original, base.database(backup) as saved:
            handoff._compare(original, saved)
        info = package.verify(active, target, installed=True)
        check((active / package.MARKER).read_text().strip() == target and
              info['core_build_id'] == report['core_build_id'] and
              report['handoff']['integrity'] and report['handoff']['foreign_keys'], 'Invalid receiving program')
        log['operations'].append(dict(step=name, **report))
        save()

    try:
        switch('baseline', rollback=True)
        initial = inspect(home, fixture, baseline=True)
        switch('upgrade')
        check(inspect(home, fixture) == initial, 'Upgrade changed the original library')
        before = base.snapshot(data)
        log['active'] = 'edit-and-join'
        save()
        latest = inspect(home, fixture, edited=True, write=True)
        after = base.snapshot(data)
        base.unchanged(before, after, {'units', 'revisions', 'desktop_commands_v1'})
        changed = [i for i, (old, new) in enumerate(zip(initial['selections'], latest['selections'], strict=True))
                   if old != new]
        check(changed == [1] and initial['edition_sha256'] == latest['edition_sha256']
              and initial['series'] == latest['series'], 'Unexpected change outside the selected paragraph')
        check(after['counts']['desktop_commands_v1'] == before['counts']['desktop_commands_v1'] + 2,
              'Missing edit or join receipt')

        pending = data / 'desktop-reading' / ('work-' + keys[0] + '.reader-pending')
        pending.parent.mkdir(exist_ok=True)
        with pending.open('xb') as output_file:
            output_file.write(b'synthetic pending edit')
        marked = base.tree(data), base.tree(active)
        blocked = output / 'blocked-backup'
        try:
            installer.install(previous, home, blocked, package.BASELINE, rollback=True)
        except handoff.Refused as error:
            check('閱讀器' in str(error), 'Unrelated rollback refusal')
        else:
            raise AssertionError('Rollback accepted pending reader input')
        check(not blocked.exists() and marked == (base.tree(data), base.tree(active)), 'Refusal changed files')
        pending.rename(output / 'synthetic-pending.bin')
        log['pending_rollback_blocked'] = True
        for name, rollback in (('rollback', True), ('return', False)):
            switch(name, rollback)
            check(inspect(home, fixture, baseline=rollback, edited=True) == latest, 'Lost reader state: ' + name)
            check(base.snapshot(data) == after, 'Reopen changed library records: ' + name)
        log.update(status='passed', active=None, books=len(keys), series=1, standalone=1,
                   frozen_sha256=latest['edition_sha256'], joins=len(latest['joins']), real_model_calls=0,
                   new_revisions=latest['revisions'] - initial['revisions'], lost_revisions=0)
    except Exception as error:
        log.update(status='failed', error=str(error))
        raise
    finally:
        save()
    print(output / 'results.json')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('candidate', 'previous', 'output'):
        parser.add_argument('--' + option, type=Path, required=True)
    rehearse(**vars(parser.parse_args()))
