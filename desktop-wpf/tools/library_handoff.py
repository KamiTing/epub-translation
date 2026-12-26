"""Copy a stopped workshop library into a fresh local directory, in either direction.

Use the trusted receiving core's directory. Only --stage opens the new copy in
that core. Never starts a job. Keep both applications closed during transfer.
"""
import argparse
from contextlib import closing, contextmanager
from hashlib import file_digest
import importlib.util
from itertools import zip_longest
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile


DB = 'library.sqlite'


class Refused(ValueError):
    pass


def _core(path, name):
    spec = importlib.util.spec_from_file_location(name, path / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _plain(path):
    info = path.lstat()
    if (stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode))
            or stat.S_ISREG(info.st_mode) and info.st_nlink != 1):
        raise Refused('拒絕連結、重新解析點、共用硬連結或非常規檔案。')
    return info


def _directory(path):
    if '..' in path.parts or (os.name == 'nt' and str(path).startswith('\\\\')):
        raise Refused('請使用本機目錄，避免跨界路徑。')
    for item in [*reversed(path.parents), path]:
        if not stat.S_ISDIR(_plain(item).st_mode):
            raise Refused('需要現有的本機目錄。')
    return path.resolve(strict=True)


def _tree(root):
    stack = [root]
    while stack:
        for path in stack.pop().iterdir():
            if stat.S_ISDIR(_plain(path).st_mode):
                stack.append(path)


def _digest(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def _copy(root, out, rel, expected=None):
    source, target = root / rel, out / rel
    if not rel.name or rel.is_absolute() or '..' in rel.parts or not source.is_file():
        raise Refused('書庫所需的來源或成品檔案不存在。')
    _plain(source)
    if source.resolve(strict=True) != source or not source.is_relative_to(root):
        raise Refused('資源指向書庫外。')
    target.parent.mkdir(parents=True, exist_ok=True)
    with source.open('rb') as inp, target.open('xb') as dest:
        shutil.copyfileobj(inp, dest, length=1024 * 1024)
        dest.flush()
        os.fsync(dest.fileno())
    digest = _digest(target)
    if digest != _digest(source) or expected is not None and digest != expected:
        raise Refused('來源、結構稿或成品雜湊不符。')
    return digest


def _tables(db):
    return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _check(db, version, *, stage=False):
    db.execute('PRAGMA trusted_schema=OFF')
    if db.execute('SELECT max(version) FROM library_migrations').fetchone()[0] != version:
        raise Refused('書庫結構版本與接手核心不同，未執行升降版。')
    if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)] or db.execute('PRAGMA foreign_key_check').fetchone():
        raise Refused('書庫完整性或外鍵檢驗失敗。')
    tables = _tables(db)
    legacy = stage and version == 8
    required = {'requests', 'request_dispatches', 'jobs', 'book_pipelines', 'pipeline_chapters',
                'reference_runs', 'series_assets', 'workshop_sources', 'workshop_import_entries',
                'workshop_import_batches', 'project_sessions', 'workspace_drafts', 'human_decisions',
                'books', 'units', 'revisions', 'series', 'editions'}
    if stage and (not required <= tables or not legacy and 'paragraph_drafts' not in tables):
        raise Refused('缺少核對工作、稿件、來源或派送狀態所需的表格。')
    for table, condition in (
        ('jobs', "state IN ('running','queued','pausing','paused')"),
        ('book_pipelines', "state IN ('running','queued','pausing')" if stage else
                           "state IN ('running','queued','pausing','paused')"),
        ('reference_runs', "state IN ('queued','running','sent','unknown')"),
        ('editions', "state='creating'"),
        ('workshop_import_batches', "stage IN ('scanning','publishing','cancelling')"),
        ('workshop_import_entries', "stage IN ('queued','scanning')"),
    ):
        if db.execute(f'SELECT 1 FROM {table} WHERE {condition} LIMIT 1').fetchone():
            raise Refused(f'仍有進行中、暫停中或結果未明的工作（{table}）。')
    if db.execute("""SELECT 1 FROM request_dispatches d LEFT JOIN requests r ON r.id=d.request
            WHERE r.id IS NULL OR (r.receipt IS NULL AND
                (d.state IS NULL OR d.state NOT IN ('abandoned','superseded','truncated'))) LIMIT 1""").fetchone():
        raise Refused('有派送尚未核對回執，請先在來源書庫處理。')
    # Older schema-9 builds predate the optional desktop command ledger.
    if (db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='desktop_commands_v1'").fetchone()
            and db.execute("""SELECT 1 FROM desktop_commands_v1
                           WHERE json_extract(result,'$.state')='unknown' LIMIT 1""").fetchone()):
        raise Refused('桌面工作尚未取得確定回執。')
    # These settings are meant to be credential-free. Reject a legacy violation
    # instead of editing the stored job or stripping the user's work sessions.
    for table, column in (('jobs','config'), ('book_pipelines','config'), ('project_sessions','data'),
                          ('reference_runs','spec')):
        if db.execute(f"""SELECT 1 FROM {table} AS t, json_tree(t.{column}) AS j
                WHERE lower(j.key) IN ('api_key','apikey','authorization','password','secret',
                'access_token','refresh_token','session_token','token') AND coalesce(j.value,'')<>'' LIMIT 1""").fetchone():
            raise Refused('設定中含有連線憑證，請透過原程式處理後再交接。')
    counts = {table: 0 if legacy and table not in tables and table == 'paragraph_drafts'
              else db.execute(f'SELECT count(*) FROM {table}').fetchone()[0] for table in
              ('books','series','editions','units','revisions','human_decisions','workspace_drafts',
               'paragraph_drafts','requests','request_dispatches')}
    counts['receipts'] = db.execute('SELECT count(receipt) FROM requests').fetchone()[0]
    return counts


def _compare(before, after):
    """Compare all original business columns and row identities in bounded memory.

    Additive migrations may introduce columns, but may not drop a column, alter
    a persisted choice, append a dispatch or consume a pre-existing receipt.
    """
    for name, sql in before.execute("SELECT name,sql FROM sqlite_master WHERE type='table'"):
        if name.startswith('sqlite_') or name in ('library_migrations', 'progress_versions'):
            continue
        if not re.fullmatch('[A-Za-z0-9_]+', name):
            raise Refused('書庫包含無法核對的表格。')
        info = list(before.execute(f'PRAGMA table_info("{name}")'))
        fields = [row[1] for row in info]
        current = {row[1] for row in after.execute(f'PRAGMA table_info("{name}")')}
        if not set(fields) <= current or not all(re.fullmatch('[A-Za-z0-9_]+', f) for f in fields):
            raise Refused('升版後原資料表或欄位缺漏。')
        order = ['rowid']
        if re.search(r'WITHOUT\s+ROWID', sql, re.I):
            order = [row[1] for row in sorted(info, key=lambda r: r[5]) if row[5]]
        else:
            fields.insert(0, 'rowid')
        cols = ','.join(f'"{f}"' for f in fields)
        by = ','.join(f'"{f}"' for f in order)
        query = f'SELECT {cols} FROM "{name}" ORDER BY {by}'
        if any(a != b for a, b in zip_longest(before.execute(query), after.execute(query))):
            raise Refused('核心開啟後，既有工作、稿件或紀錄有變動。未發布副本。')


def _inspect_copy(path):
    """Run only in an isolated interpreter pointing to the receiving core."""
    def offline(event, args):
        if event in ('socket.connect', 'socket.getaddrinfo', 'socket.sendto', 'subprocess.Popen', 'os.system'):
            raise PermissionError('offline')
    sys.addaudithook(offline)
    import desktop_contract
    import desktop_work
    import desktop_workflow
    import library_lock
    import manual_analysis
    from store import Store

    if desktop_contract.API != 1:
        return 25
    with library_lock.acquire(path), closing((store := Store(path)).db) as db:
        # No launcher, server, provider or worker is started. Check that the
        # manual-analysis recovery step would not introduce a paused job.
        manual_analysis.recover(store)
        db.execute('PRAGMA query_only=ON')
        for run, bid in db.execute("SELECT id,book FROM book_pipelines WHERE state='paused'"):
            active = desktop_work.current(store, bid, {})
            if (active['mode'] != 'pipeline' or active['id'] != run or active['state'] != 'paused'
                    or active['worker_active'] or not active['safe_to_close'] or active['unresolved']
                    or active['unknown_command_id'] or not active['chapters']):
                return 21
            try:
                result = desktop_workflow.decide(store, bid, {'run': run})
            except (KeyError, ValueError, TypeError):
                return 22
            action = result['actions']['resume']
            if not action['enabled'] or not result['preview']:
                return 23
            if result['preview']['chapters'] != active['chapters']:
                return 24
    return 0


def _stage(core, cold, out, destination, prior, counts, resources):
    # Keep a separate *complete* schema-8 library before the receiving core
    # starts. The migration's own SQLite-only backup is not sufficient.
    backup = None
    if prior == 8:
        backup = out.parent / 'pre-stage-v8'
        shutil.copytree(out, backup)
    # -I ignores PYTHONPATH and the caller's cwd. Never import server.py or
    # allow diagnostic output from the core to escape into the transfer report.
    code = ("import sys;sys.path[:0]=sys.argv[1:3];"
            "from library_handoff import _inspect_copy;sys.exit(_inspect_copy(sys.argv[3]))")
    status = subprocess.run([sys.executable, '-I', '-B', '-c', code, str(Path(__file__).resolve().parent),
                             str(core), str(out)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, cwd=out.parent).returncode
    if status:
        raise Refused({
            21: '暫停流程無法唯一定位、尚未停止或仍有未確認派送。',
            22: '接手核心無法讀取暫停流程的原設定或範圍。',
            23: '暫停流程未通過原設定續跑預覽，請核對語言、原模型、卷界及派送紀錄。',
            24: '續跑預覽的章節或階段與保存資料不符。',
            25: '接手核心不支援桌面 API 1。',
        }.get(status, '無法使用接手核心離線開啟並檢查副本。請確認核心相依套件及書庫完整性。'))
    with closing(sqlite3.connect(cold / DB)) as before, closing(sqlite3.connect(out / DB)) as after:
        before.execute('PRAGMA trusted_schema=OFF')
        after.execute('PRAGMA trusted_schema=OFF')
        if backup:
            with closing(sqlite3.connect(backup / DB)) as original:
                if _check(original, 8, stage=True) != counts:
                    raise Refused('升版前完整備份驗證失敗。')
                _compare(before, original)
            # The core stores an absolute path for its own pre-migration DB.
            # Point only the newly appended row at the final published location.
            record = after.execute('SELECT backup FROM library_migrations WHERE version=9').fetchone()
            old = record[0] if record else None
            if not old or Path(old).parent != out / 'backups' or not Path(old).is_file():
                raise Refused('接手核心沒有建立升版前資料庫備份。')
            with after:
                after.execute('UPDATE library_migrations SET backup=? WHERE version=9',
                              (str(destination / 'backups' / Path(old).name),))
            backup = backup.rename(out / 'backups' / backup.name)
        if _check(after, 9, stage=True) != counts:
            raise Refused('開啟副本後筆數不符。')
        _compare(before, after)
        paused = after.execute("SELECT count(*) FROM book_pipelines WHERE state='paused'").fetchone()[0]
    for folder in (out, backup):
        if folder and any(_digest(folder / rel) != expected for rel, expected in resources.items()):
            raise Refused('開啟副本後素材或個人設定有變動。')
    return dict(source_schema=prior, paused_pipelines=paused, resume_previews=paused,
                pre_stage_backup='backups/pre-stage-v8' if backup else None, stage=True)


def _id(value):
    if not isinstance(value, str) or not re.fullmatch('[a-f0-9]{32}', value):
        raise Refused('來源識別碼無效。')
    return value


def _media(db):
    # No caller path, saved import path, private session directory or old
    # migration backup is ever consulted. Ready imports have resumable content.
    for folder, query in (
        ('', 'SELECT b.id,w.scan FROM books b LEFT JOIN workshop_sources w ON b.id=w.book'),
        ('.series-sources', 'SELECT asset,scan FROM series_assets'),
        ('.series-imports', "SELECT id,scan FROM workshop_import_entries WHERE stage='ready'"),
    ):
        for ident, raw in db.execute(query):
            key = _id(ident)
            scan = json.loads(raw) if raw else {}
            if not scan.get('manuscript') and not folder:
                yield Path(key + '.epub'), scan.get('sha256')
                continue
            extension = scan['source_format']
            if extension not in ('txt', 'epub'):
                raise Refused('無法確認原始格式。')
            yield Path(folder, key + '.' + extension), scan['original_sha256']
            yield Path(folder, key + '.twbook'), scan['manuscript']['sha256']
    for ident, digest in db.execute("SELECT id,sha256 FROM editions WHERE state='ready'"):
        yield Path('editions', _id(ident) + '.epub'), digest


_ROLE = set('''backend model base_url local_only reasoning_effort output_mode profile_role protocol
    prompt_template output_contract service_kind context_window_tokens output_reserve_tokens conversion_policy
    draft_policy task max_source_chars input_presentation instruction_role term_analysis recheck_effort'''.split())
_MARK = set('chapter chapter_id id order source start length selected version draft_version'.split())
_POSITION = set('chapter_id paragraph unit selected version draft_version start length offset undo_command'.split())


def _settings(db):
    yield Path('wpf-models.json'), set('translation understanding audit reference'.split()) | _ROLE
    for ident, in db.execute('SELECT id FROM books'):
        yield Path('desktop-positions', _id(ident) + '.json'), _POSITION
    for kind, table in (('work','books'), ('edition','editions')):
        for ident, in db.execute('SELECT id FROM ' + table):
            yield Path('desktop-reading', kind + '-' + _id(ident) + '.json'), _MARK | set(
                'position marks view people terms vertical size'.split())


def _validate_settings(path, keys):
    def validate(pairs):
        if len(dict(pairs)) != len(pairs) or not set(dict(pairs)) <= keys:
            raise Refused('個人設定的欄位無法安全移轉。')
        for key, value in pairs:
            if key == 'base_url' and value and any(c in value for c in '@?#'):
                raise Refused('模型端點含使用者資訊、查詢或片段，未複製。')
            if isinstance(value, str) and re.search(r'(?i)bearer\s|sk-[a-z0-9_-]{16,}|token\s*=', value):
                raise Refused('設定疑似包含憑證。')
        return dict(pairs)
    if path.stat().st_size > 4 * 1024 * 1024 or not isinstance(
            json.loads(path.read_bytes(), object_pairs_hook=validate), dict):
        raise Refused('無法驗證個人設定。')


@contextmanager
def locked_transfer(core, source, destination, *, preview=False, stage=False):
    """Keep the original library locked until the installer finishes switching programs."""
    core = _directory(Path(core).absolute())
    source = _directory(Path(source).absolute())
    destination = Path(destination).absolute()
    parent = _directory(destination.parent)
    destination = parent / destination.name
    if (not destination.name or destination.name.endswith(('.', ' ')) or ':' in destination.name
            or os.path.lexists(destination) or destination.is_relative_to(source)):
        raise Refused('目標必須是來源書庫外尚不存在的新目錄。')
    if not (core / 'server.py').is_file() or not (source / DB).is_file():
        raise Refused('請指定核心目錄與含 library.sqlite 的來源書庫。')
    lock = _core(core, 'library_lock')
    version = _core(core, 'migrations').SCHEMA
    if stage and version != 9:
        raise Refused('隔離升版只支援接手核心的書庫版本 9。')
    _tree(source)
    try:
        owner = lock.acquire(source)
    except lock.LibraryLockError as exc:
        raise Refused(str(exc)) from None
    with owner, tempfile.TemporaryDirectory(prefix='.handoff-', dir=parent) as folder:
        _tree(source)
        # A legacy reader cannot reconcile a pending edit with a command
        # receipt. Do not hand off a library while local input is outstanding.
        if any((source / 'desktop-reading').glob('work-*.reader-pending')):
            raise Refused('閱讀器仍有尚未確認的修改，請先回到原書核對並保存或捨棄，再切換版本。')
        # Open only cold copies so SQLite cannot create a shared-memory file,
        # run recovery or checkpoint the original's last committed WAL pages.
        temp = Path(folder)
        out = temp / 'copy'
        out.mkdir()
        if (source / (DB + '-journal')).exists():
            raise Refused('書庫留有交易日誌，請先由原核心確認正常關閉。')
        saved = {name: _copy(source, temp, Path(name)) for name in (DB, DB + '-wal') if (source / name).exists()}
        resources = {}
        with closing(sqlite3.connect(temp / DB)) as frozen, closing(sqlite3.connect(out / DB)) as target:
            prior = frozen.execute('SELECT max(version) FROM library_migrations').fetchone()[0]
            if stage and prior not in (8, 9):
                raise Refused('隔離升版只支援來源書庫版本 8 或 9。')
            counts = _check(frozen, prior if stage else version, stage=stage)
            frozen.backup(target)
            if _check(target, prior, stage=stage) != counts:
                raise Refused('資料庫備份筆數不符。')
            files = 0
            for rel, digest in _media(target):
                resources[rel] = _copy(source, out, rel, digest)
                files += 1
            settings = 0
            for rel, fields in _settings(target):
                if (source / rel).exists():
                    _validate_settings(source / rel, fields)
                    resources[rel] = _copy(source, out, rel)
                    _validate_settings(out / rel, fields)
                    settings += 1
        info = _stage(core, temp, out, destination, prior, counts, resources) if stage else {}
        if preview:
            (out / '.wpf-preview').write_bytes(b'wpf-preview-v1')
        if any((_digest(source / name) if (source / name).exists() else None) != saved.get(name)
               for name in (DB, DB + '-wal', DB + '-journal')):
            raise Refused('交接期間來源資料庫有變動，未發布副本。')
        if os.path.lexists(destination):
            raise Refused('目標已存在，未覆寫。')
        out.rename(destination)
        yield dict(schema=version, counts=counts, media=files, settings=settings,
                   integrity=True, foreign_keys=True, preview=preview, **info)


def transfer(core, source, destination, *, preview=False, stage=False):
    with locked_transfer(core, source, destination, preview=preview, stage=stage) as result:
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('core', 'source', 'destination'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--preview', action='store_true', help='Mark only the output for WPF preview.')
    parser.add_argument('--stage', action='store_true',
                        help='Check a schema-8/9 copy with core 9 offline and preview paused pipelines.')
    args = parser.parse_args()
    try:
        print(json.dumps(transfer(**vars(args)), ensure_ascii=True))
    except Refused as exc:
        parser.exit(1, f'交接已停止。{exc}\n')
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, RecursionError):
        parser.exit(1, '交接已停止。請核對路徑、磁碟空間、核心與書庫檔案。\n')


if __name__ == '__main__':
    main()
