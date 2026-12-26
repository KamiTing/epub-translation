"""Windows clean-room check. Uses only a generated library and an existing SDK + Python env."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DEMO = ROOT / 'demo' if (ROOT / 'demo/core/server.py').is_file() else ROOT
WPF = ROOT / 'desktop-wpf'


def check(folder):
    sdk = ROOT / 'local-validation/WPF-0/tools/sdk/dotnet.exe'
    dotnet = str(sdk) if sdk.is_file() else shutil.which('dotnet')
    shell = shutil.which('pwsh')
    if not dotnet or not shell:
        raise RuntimeError('Requires PowerShell 7 and .NET 10 SDK')
    env = {k: v for k, v in os.environ.items() if not k.startswith(('EPUB_', 'NODE_', 'NPM_', 'PYTHON', 'DOTNET_'))}
    windows = Path(os.environ['SystemRoot'])
    env.update(PATH=os.pathsep.join(map(str, (windows/'System32', windows, Path(dotnet).parent))),
               DOTNET_ROOT=str(Path(dotnet).parent), DOTNET_CLI_HOME=str(folder/'home'),
               DOTNET_NOLOGO='1', DOTNET_CLI_TELEMETRY_OPTOUT='1', DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE='1',
               DOTNET_ADD_GLOBAL_TOOLS_TO_PATH='0',
               UseSharedCompilation='false', MSBUILDDISABLENODEREUSE='1', PYTHONUTF8='1',
               PYTHONDONTWRITEBYTECODE='1', TEMP=str(folder), TMP=str(folder))
    for exe in ('node', 'npm', 'electron', 'esbuild'):
        if shutil.which(exe, path=env['PATH']):
            raise RuntimeError(f'Unexpected {exe} on test PATH')

    def run(*args, cwd=folder, capture=False):
        return subprocess.run(args, cwd=cwd, env=env, check=True, stdout=subprocess.PIPE if capture else None).stdout

    py = sys.executable
    src, out = folder/'demo', folder/'publish'
    identity = json.loads(run(py, '-I', '-B', DEMO/'core/build_identity.py', '--export-core', src, capture=True))
    native = folder/'desktop-wpf'
    shutil.copytree(WPF, native, ignore=shutil.ignore_patterns('bin', 'obj', 'artifacts', '__pycache__', 'tests'))
    run(dotnet, '--version')
    run(shell, '-NoProfile', '-File', native/'build.ps1', '-Python', py, '-DotNet', dotnet, '-Output', out)
    forbidden = [p.name for p in out.rglob('*') if p.suffix.lower() in {'.js', '.mjs', '.cjs', '.jsx'}
                 or p.name.lower() in {'node_modules', 'node.exe', 'electron.exe', 'package.json', 'package-lock.json'}]
    if forbidden:
        raise RuntimeError(forbidden)
    print('Published without JS or Node artifacts. Core:', identity['core_build_id'], flush=True)

    # Exercise the same host and catalog sources as the WPF build, without opening a window.
    probe = folder/'probe'
    probe.mkdir()
    for name in ('CoreHost.cs', 'CoreApi.cs', 'OwnedJob.cs', 'LibraryCatalog.cs'):
        shutil.copy2(native/name, probe)
    shutil.copy2(HERE/'Probe.cs', probe)
    shutil.copy2(native/'NuGet.Config', probe)
    (probe/'Probe.csproj').write_text("""<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>
        <TargetFramework>net10.0-windows</TargetFramework><OutputType>Exe</OutputType>
        <ImplicitUsings>enable</ImplicitUsings><Nullable>enable</Nullable><NuGetAudit>false</NuGetAudit>
        </PropertyGroup></Project>""", encoding='utf8')
    run(dotnet, 'build', '-c', 'Release', '--nologo', cwd=probe)
    program = probe/'bin/Release/net10.0-windows/Probe.dll'
    run(dotnet, program, out, identity['core_build_id'], 'clean')
    # Reproduce two editors saving against the same initial draft generation.
    sys.path.insert(0, str(out/'engine/core'))
    import drafts
    from store import Store, Conflict
    store = Store(out/'sample')
    try:
        key, = store.db.execute("""SELECT u.id FROM units u JOIN books b ON u.book=b.id
                                  WHERE b.title='月光信差' ORDER BY u.ordinal LIMIT 1""").fetchone()
        old = drafts.get(store, key)
        for text in ('未存的人工修改', '另一視窗的版本'):
            drafts.save(store, key, dict(version=old['version'], data=dict(version=old['base'], text=text)))
        book = store.unit(key)['book']
        if len(drafts.list_book(store, book)) != 1 or len(drafts.copies(store, book)) != 1:
            raise RuntimeError('Expected one active draft and one late copy')
    finally:
        store.db.close()
    run(dotnet, program, out, identity['core_build_id'], 'draft')

    # Resolve the active draft through the Python core only, not via the WPF UI.
    store = Store(out/'sample')
    try:
        active = drafts.comparison(store, key, 'active')
        copy, = drafts.copies(store, book)
        before = store.revisions(key)
        try:
            drafts.discard(store, key, dict(version=old['version']))
        except Conflict:
            pass
        else:
            raise RuntimeError('Stale discard unexpectedly succeeded')
        store.edit(key, active['data']['text'], active['base'], draft_version=active['version'])
        if (drafts.get(store, key)['data'] is not None or len(store.revisions(key)) != len(before) + 1
                or drafts.comparison(store, key, copy['id'])['copy']['text'] != '另一視窗的版本'):
            raise RuntimeError('Failed to retain revision history or late copy')
    finally:
        store.db.close()
    run(dotnet, program, out, identity['core_build_id'], 'resolved')

    tests = src/'tests'
    tests.mkdir()
    for path in (DEMO/'tests').glob('*.py'):
        shutil.copy2(path, tests)
    shutil.copytree(DEMO/'tests/fixtures', tests/'fixtures')
    shutil.copytree(DEMO/'fixtures', src/'fixtures')
    (native/'tests').mkdir()
    shutil.copy2(WPF/'tests/test_library_handoff.py', native/'tests')
    run(py, '-B', '-m', 'unittest', 'test_build_identity', 'test_desktop_contract', 'test_manual_drafts',
        'test_reuse_coverage', 'test_pre_snapshot', cwd=tests)
    run(py, '-B', '-m', 'unittest', '-v', 'test_library_handoff', cwd=native/'tests')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='native-only-', dir=ROOT) as temp:
        check(Path(temp))
