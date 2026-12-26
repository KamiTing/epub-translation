"""Rehearse an installed WPF update and rollback, including private-desktop UI Automation.

Only G0 synthetic cases, a verified copy of the 0.45.1 release and a new
output folder are accepted. Invoke via private_desktop.py (see README).
"""
import argparse
from contextlib import closing, nullcontext
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from unittest.mock import patch

WPF = Path(__file__).resolve().parents[1]
SOURCE = WPF.parent if (WPF.parent / 'core/server.py').is_file() else WPF.parent / 'demo'
sys.path[:0] = [str(WPF / 'tools'), str(SOURCE / 'core')]

import library_handoff as handoff
import library_lock
import native_install as installer
import native_package as package


ENTRY = '啟動譯本工房.cmd'
TABLES = ('books', 'units', 'revisions', 'human_decisions', 'jobs', 'book_pipelines', 'pipeline_chapters',
          'requests', 'request_dispatches', 'desktop_commands_v1', 'workspace_drafts', 'draft_copies',
          'paragraph_drafts', 'editions', 'project_sessions')
EDIT = '海的盡頭，矗立著一座白塔。'
SECTIONS = ('compatibility', 'fresh', 'faults', 'migration', 'interrupted', 'rollback')


def check(ok, message):
    if not ok:
        raise AssertionError(message)


def tree(path):
    return {p.relative_to(path).as_posix(): handoff._digest(p) for p in path.rglob('*') if p.is_file()}


def database(folder):
    return closing(sqlite3.connect((folder / handoff.DB).as_uri() + '?mode=ro&immutable=1', uri=True))


def snapshot(folder):
    with database(folder) as db:
        check(db.execute('PRAGMA integrity_check').fetchall() == [('ok',)] and
              not db.execute('PRAGMA foreign_key_check').fetchall(), 'Bad database.')
        tables = handoff._tables(db)
        rows, counts = {}, {}
        for table in TABLES:
            records = list(db.execute('SELECT * FROM ' + table)) if table in tables else []
            rows[table] = hashlib.sha256(json.dumps(records, sort_keys=True).encode()).hexdigest()
            counts[table] = len(records)
        counts['receipts'] = db.execute('SELECT count(receipt) FROM requests').fetchone()[0]
        counts['final'] = db.execute("SELECT count(*) FROM human_decisions WHERE action='confirm'").fetchone()[0]
        edition = {str(rel): handoff._digest(folder / rel) for rel, _ in handoff._media(db)}
        bookmarks = tree(folder / 'desktop-reading')
        return dict(schema=db.execute('SELECT max(version) FROM library_migrations').fetchone()[0],
                    rows=rows, counts=counts, media=edition, bookmarks=bookmarks)


def unchanged(before, after, except_tables=()):
    for name in TABLES:
        if name not in except_tables:
            check(before['rows'][name] == after['rows'][name], 'Changed table ' + name)
    check(before['media'] == after['media'], 'Missing or altered media.')


def interrupted(home, candidate, backup, version, *, crash):
    """Stop after parking the previous program, at the second directory rename."""
    original = Path.rename

    def fault(path, target):
        if target == home / '.runtime/wpf' and path.name == 'program':
            try:
                with library_lock.acquire(home / 'data'):
                    raise AssertionError('Installation released the library before activation.')
            except library_lock.LibraryBusy:
                pass
            if crash:
                os._exit(73)
            raise OSError('synthetic activation failure')
        return original(path, target)

    with patch.object(Path, 'rename', fault):
        installer.install(candidate, home, backup, version)


class Rehearsal:
    def __init__(self, output, cases, previous, candidate, pwsh):
        self.output, self.cases, self.candidate = output, cases, candidate
        output.mkdir()
        self.previous = output / 'previous'
        shutil.copytree(previous, self.previous)
        self.pwsh = [str(pwsh), '-NoProfile', '-NonInteractive', '-File']
        manifest = json.loads((candidate / package.MANIFEST).read_bytes())
        self.version = manifest['desktop_version']
        check(self.version != package.BASELINE, 'Use an identifiable build.')
        self.log = dict(build={k: v for k, v in manifest.items() if k != 'files'},
                        baseline=installer.PREVIOUS_FILES[package.DLL], operations=[], passed=[])
        self.report = output / 'results.json'
        self.step('preflight')
        os.environ['PATH'] = os.pathsep.join([str(pwsh.parent), os.environ['SystemRoot'],
                                              str(Path(os.environ['SystemRoot']) / 'System32')])
        for tool in ('node', 'npm', 'electron', 'esbuild'):
            check(not shutil.which(tool), 'Unexpected build dependency ' + tool)
        text = (SOURCE / ENTRY).read_text(encoding='utf-8').lower()
        check('electron' not in text and 'legacy' not in text, 'Legacy fallback present.')

    def save(self):
        self.report.write_text(json.dumps(self.log, indent=2, ensure_ascii=False), encoding='utf-8')

    def step(self, name):
        self.log['active'] = name
        print(name, flush=True)
        self.save()

    def passed(self, name, **details):
        self.log['passed'].append(dict(case=name, **details))
        self.save()

    def home(self, name, fixture=None):
        path = self.output / name
        path.mkdir()
        shutil.copytree(SOURCE / 'core', path / 'core', ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copyfile(SOURCE / ENTRY, path / ENTRY)
        (path / '.native-install-test').write_text('synthetic', encoding='ascii')
        if fixture:
            shutil.copytree(self.cases / fixture, path / 'data')
        return path

    def install(self, home, name, *, rollback=False, new=False):
        args = [*self.pwsh, WPF / 'install.ps1', '-Package', self.previous if rollback else self.candidate,
                '-Core', home, '-Backup', self.output / name, '-AsJson']
        if rollback:
            args.append('-Rollback')
        if new:
            args.append('-NewLibrary')
        result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        check(result.returncode == 0, result.stdout.decode('utf-8', errors='replace'))
        report = json.loads(result.stdout)
        version = package.BASELINE if rollback else self.version
        active = home / '.runtime/wpf'
        info = package.verify(active, version, installed=True)
        check(info['desktop_sha256'] == (self.log['baseline'] if rollback else self.log['build']['desktop_sha256'])
              and (active / package.MARKER).read_text() == version, 'Wrong active version.')
        check(report['handoff']['integrity'] and report['handoff']['foreign_keys'], 'Handoff failed.')
        self.log['operations'].append(report)
        self.save()
        return report

    def refused(self, home, name, reason, *, rollback=False, new=False, busy=False):
        before = tree(home)
        backup = self.output / name
        try:
            with library_lock.acquire(home / 'data') if busy else nullcontext():
                installer.install(self.previous if rollback else self.candidate, home, backup,
                                  package.BASELINE if rollback else self.version, rollback=rollback, new_library=new)
        except ValueError as error:
            check(reason in str(error), f'Wrong refusal {error} (expected {reason}).')
        else:
            raise AssertionError('Unsafe installation succeeded.')
        check(not backup.exists() and tree(home) == before, 'Refusal changed the installation.')
        self.passed(name, reason=reason, changed_files=0)

    def invalid(self, home, name):
        before = tree(home)
        result = subprocess.run([os.environ['ComSpec'], '/d', '/c', ENTRY], cwd=home, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
        check(result.returncode != 0 and b'install.ps1' in result.stdout and b'PID=' not in result.stdout,
              'Invalid entry did not stop with repair instructions. ' + repr(result.stdout))
        check(before == tree(home), 'Invalid launch changed files.')
        self.passed(name, exit=result.returncode, repair='install.ps1', changed_files=0)

    def window(self, home, action):
        result = subprocess.run([*self.pwsh, WPF / 'tests/native_window.ps1', '-Folder', home, '-Action', action],
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        text = result.stdout.decode('utf-8', errors='replace')
        check(result.returncode == 0, text)
        version = (home / '.runtime/wpf/installed.version').read_text()
        check('version=' + version in text, 'Unexpected running program. ' + text)
        self.log['operations'].append(dict(folder=home.name, action=action, window=text.strip()))
        self.save()

    def fresh(self):
        self.step('fresh')
        home = self.home('全新 安裝')
        self.invalid(home, 'missing-installation')
        self.refused(home, 'no-implicit-database', '找不到原書庫')
        self.install(home, 'fresh-backup', new=True)
        self.window(home, 'Empty')
        check(snapshot(home / 'data')['counts']['books'] == 0, 'Sample leaked into new installation.')
        self.refused(home, 'no-second-library', '只有全新安裝', new=True)
        self.passed('new-library', books=0)

    def migration(self):
        self.step('migration')
        home = self.home('upgrade', 'paused-8')
        original = snapshot(home / 'data')
        before = handoff._digest(home / 'data/library.sqlite')
        report = self.install(home, 'before-upgrade')
        check(handoff._digest(home / 'data/library.sqlite') == before, 'Installer opened original database.')
        check(report['handoff']['resume_previews'] == 1, 'Missing resume preview.')
        backup = Path(report['backup'])
        saved = backup / report['handoff']['pre_stage_backup']
        check(original == snapshot(saved) and original['schema'] == 8, 'Incomplete pre-upgrade backup.')
        restored = self.output / 'restored'
        handoff.transfer(self.candidate / 'engine/core', saved, restored, stage=True)
        self.window(home, 'Home')
        migrated = snapshot(home / 'data')
        check(migrated == snapshot(restored) == snapshot(backup) and migrated['schema'] == 9,
              'Upgraded backup and reopened library disagree.')
        unchanged(original, migrated)
        self.passed('upgrade-and-restore', before=original, reopened=migrated)

    def faults(self):
        self.step('faults')
        home = self.home('repair', 'empty')
        self.install(home, 'before-repair')
        active = home / '.runtime/wpf'
        for name, file, replacement in (
                ('marker', package.MARKER, None), ('executable', package.EXE, None),
                ('installed-core', 'engine/core/server.py', b'changed'), ('version', package.MARKER, b'0.45.1'),
                ('manifest', package.MANIFEST, b'{}')):
            item = active / file
            if replacement is None:
                item.unlink()
            else:
                item.write_bytes(replacement)
            broken = tree(active)
            self.invalid(home, 'missing-or-damaged-' + name)
            result = self.install(home, 'repair-' + name)
            check(tree(Path(result['previous'])) == broken, 'Repair overwrote previous files.')
        db = home / 'data/library.sqlite'
        saved = db.rename(home / 'data/held.sqlite')
        self.invalid(home, 'missing-library')
        self.refused(home, 'missing-library-install', '找不到原書庫')
        db.write_bytes(b'')
        self.invalid(home, 'zero-byte-library')
        db.unlink()
        saved.rename(db)
        self.refused(home, 'busy', '使用中', busy=True)
        original = (home / 'core/server.py').read_bytes()
        (home / 'core/server.py').write_bytes(original + b'\n')
        self.refused(home, 'source-core-mismatch', '核心不符')
        (home / 'core/server.py').write_bytes(original)
        self.window(home, 'Empty')
        self.passed('repaired-and-reopened')

    def interrupted(self):
        self.step('interrupted')
        home = self.home('interruption', 'conflict')
        if (home / 'data/.wpf-preview').exists():
            self.refused(home, 'preview-refused', '預覽副本')
            # Keep the original marker intact. Rehearse on a separately checked
            # handoff of only the synthetic data and its permitted resources.
            source = (home / 'data').rename(self.output / 'preview-conflict')
            handoff.transfer(self.candidate / 'engine/core', source, home / 'data', stage=True)
            check(snapshot(source) == snapshot(home / 'data'), 'Synthetic handoff changed drafts.')
        self.install(home, 'before-interruption')
        active, data = home / '.runtime/wpf', home / 'data'
        old, original = tree(active), tree(data)
        try:
            interrupted(home, self.candidate, self.output / 'soft-stop', self.version, crash=False)
        except OSError as exc:
            check(str(exc) == 'synthetic activation failure', str(exc))
        else:
            raise AssertionError('Missing activation failure.')
        check(tree(active) == old and tree(data) == original, 'Original not restored.')
        self.passed('failed-rename', automatic_restore=True)
        code = ('import sys;sys.path.insert(0,sys.argv[1]);from installation import interrupted;'
                'from pathlib import Path;interrupted(*map(Path,sys.argv[2:5]),sys.argv[5],crash=True)')
        result = subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', '-c', code, WPF / 'tests',
                                 home, self.candidate, self.output / 'hard-stop', self.version])
        check(result.returncode == 73 and not active.exists(), 'Hard stop not reproduced.')
        saved, = active.parent.glob('wpf-saved-*')
        check(tree(saved) == old and tree(data) == original, 'Hard stop lost files.')
        self.invalid(home, 'interrupted-entry')
        self.install(home, 'after-interruption')
        check(tree(active) == old and tree(data) == original, 'Reinstall damaged original files.')
        self.window(home, 'Home')
        check(snapshot(data)['counts']['draft_copies'] == 1 and snapshot(data)['counts']['workspace_drafts'] == 1,
              'Drafts were not preserved.')
        self.passed('hard-stop-and-repair')

    def compatibility(self):
        self.step('compatibility')
        for fixture, reason in [('unknown', '派送'), ('future', '僅支援')]:
            home = self.home(fixture, fixture)
            self.refused(home, fixture + '-install', reason)
            self.refused(home, fixture + '-rollback', reason, rollback=True)

    def rollback(self):
        self.step('rollback')
        home = self.home('round-trip', 'paused-9')
        active, data = home / '.runtime/wpf', home / 'data'
        shutil.copytree(self.previous, active)
        old = tree(active)
        self.invalid(home, 'legacy-marker-only')
        update = self.install(home, 'before-write')
        check(tree(Path(update['previous'])) == old, 'Old installation replaced in place.')
        start = snapshot(data)
        self.window(home, 'Write')
        latest = snapshot(data)
        unchanged(start, latest, {'units', 'revisions', 'desktop_commands_v1'})
        check(latest['counts']['revisions'] == start['counts']['revisions'] + 1 and latest['bookmarks']
              and latest['counts']['final'] == 4 and latest['counts']['receipts'] == 1, 'Missing edit or receipt.')
        with database(data) as db:
            selected, = db.execute('SELECT u.selected FROM units u JOIN revisions r ON u.selected=r.id '
                                   'WHERE r.text=?', (EDIT,)).fetchone()
            receipt, = db.execute('SELECT result FROM desktop_commands_v1').fetchone()
            receipt = json.loads(receipt)
            check(receipt['selected'] == selected and receipt['state'] == 'saved' and
                  receipt['action'] == 'edit' and not receipt['resend'], 'Incorrect command receipt.')
        previous_core = self.previous / 'engine/core/server.py'
        original = previous_core.read_bytes()
        previous_core.write_bytes(original + b'\n')
        self.refused(home, 'incompatible-previous', '封存版不符', rollback=True)
        previous_core.write_bytes(original)
        for name, rollback, action in [('rollback', True, 'Read'), ('return', False, 'Resume')]:
            self.step(name)
            before = tree(data)
            report = self.install(home, 'before-' + name, rollback=rollback)
            check(tree(data) == before and snapshot(Path(report['backup'])) == latest,
                  'A switch replaced the latest library.')
            check(report['handoff']['resume_previews'] == 1, 'Resume scope unavailable to receiving core.')
            self.window(home, action)
            reopened = snapshot(data)
            check(reopened == latest, 'Data changed on reopen. ' + name)
            self.passed(name, reopened=reopened)
        self.passed('new-previous-new', before=start, selected=selected, command_id=receipt['command_id'],
                    new_revisions=1, lost_revisions=0, resent_dispatches=0)

    def run(self, sections):
        self.log['sections'] = list(sections)
        try:
            for section in sections:
                getattr(self, section)()
            self.log.update(active=None, status='passed' if tuple(sections) == SECTIONS else 'selected-passed',
                            real_model_calls=0)
        except Exception as error:
            self.log.update(status='failed', error=str(error))
            raise
        finally:
            self.save()
        print('Passed:', len(self.log['passed']), self.report)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('candidate', 'output', 'cases', 'previous', 'pwsh'):
        parser.add_argument('--' + key, required=True, type=lambda arg: Path(arg).resolve())
    parser.add_argument('--sections', choices=SECTIONS, nargs='+', default=SECTIONS)
    options = vars(parser.parse_args())
    sections = options.pop('sections')
    Rehearsal(**options).run(sections)
