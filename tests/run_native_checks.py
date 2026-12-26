"""Build the mandatory Windows migration checks from an isolated source copy."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT.parent if ROOT.name == 'demo' else ROOT
WPF = PROJECT/'desktop-wpf'
PYTHON = [sys.executable, '-B', '-X', 'utf8']
BASE = ('test_build_identity', 'test_desktop_contract', 'test_manual_drafts',
        'test_reuse_coverage', 'test_pre_snapshot')
MIGRATION = (
    'test_core_startup', 'test_profile_roundtrip', 'test_profile_persistence',
    'test_model_roles.Roles.test_old_snapshots_and_profiles_are_not_upgraded_on_resume',
    'test_model_roles.Roles.test_reference_confined_to_local_settings',
    'test_model_roles.Roles.test_port_never_overrides_explicit_selection',
    'test_library_lock.LibraryLockTests.test_another_process_is_denied_and_abrupt_exit_releases',
    'test_library_lock.LibraryLockTests.test_windows_access_denied_is_not_a_lock_conflict',
    'test_library_lock.LibraryLockTests.test_physical_alias_uses_the_same_lock',
    'test_dispatch_exit',
    'test_book_pipeline.PipelineTests.test_partial_audit_receipt_pauses_and_resumes_only_remaining_checks',
    'test_book_pipeline.PipelineTests.test_unknown_analysis_dispatch_resume_does_not_create_or_call_again',
    'test_book_pipeline.PipelineTests.test_unknown_audit_dispatch_resume_does_not_repeat')


def require(value, reason):
    if not value:
        raise RuntimeError(reason)


def clean_environment(work, dotnet):
    env = {name:os.environ[name] for name in ('SystemRoot','WINDIR','COMSPEC','PATHEXT',
           'PROCESSOR_ARCHITECTURE','NUMBER_OF_PROCESSORS','ProgramFiles','ProgramFiles(x86)','ProgramW6432')
           if name in os.environ}
    system = Path(env['SystemRoot'])
    env.update(PATH=os.pathsep.join(map(str, (system/'System32', system, dotnet.parent))),
               DOTNET_ROOT=str(dotnet.parent), DOTNET_CLI_HOME=str(work), DOTNET_NOLOGO='1',
               DOTNET_CLI_TELEMETRY_OPTOUT='1', DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE='1',
               DOTNET_ADD_GLOBAL_TOOLS_TO_PATH='0', MSBUILDDISABLENODEREUSE='1', UseSharedCompilation='false',
               NUGET_PACKAGES=str(work/'nuget'), TEMP=str(work), TMP=str(work), PYTHONUTF8='1',
               PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1', USERPROFILE=str(work/'user'),
               APPDATA=str(work/'user/Roaming'), LOCALAPPDATA=str(work/'user/Local'))
    for name in ('APPDATA','LOCALAPPDATA'):
        Path(env[name]).mkdir(parents=True)
    for tool in ('node','npm','npx','electron','esbuild'):
        require(not shutil.which(tool, path=env['PATH']), f'{tool} on test PATH')
    return env


def clean_tree(root):
    forbidden = {'.js','.jsx','.mjs','.cjs','.ts','.tsx'}
    names = {'node_modules','package.json','package-lock.json','node.exe','npm.cmd','npx.cmd',
             'electron.exe','esbuild.exe'}
    matches = [str(p) for p in root.rglob('*') if p.suffix.lower() in forbidden or p.name.lower() in names]
    require(not matches, str(matches))


def copy_source(root, target, *, previous=False):
    (target/'core').mkdir(parents=True)
    (target/'tests').mkdir()
    for file in [*(root/'core').glob('*.py'), root/'core/openai_efforts.json', root/'requirements.lock.txt']:
        shutil.copyfile(file, target/file.relative_to(root))
    if previous:
        # reuse_upgrade only needs these fixtures to create the paused work on the old core.
        for name in ('test_book_pipeline.py','test_model_roles.py','understanding_fixture.py','test_core.py'):
            shutil.copyfile(root/'tests'/name, target/'tests'/name)
    else:
        for file in (root/'tests').glob('*.py'):
            shutil.copyfile(file, target/'tests'/file.name)
        for folder in ('fixtures','tests/fixtures'):
            shutil.copytree(root/folder, target/folder)
    clean_tree(target)


def copy_wpf(target):
    for file in WPF.rglob('*'):
        rel = file.relative_to(WPF)
        if 'obj' in rel.parts or 'bin' in rel.parts or not file.is_file():
            continue
        if rel.parts[0] == 'tests' and rel.parts[1] not in ('test_library_handoff.py','native-profiles'):
            continue
        if file.suffix.lower() not in {'.cs','.csproj','.xaml','.manifest','.props','.py','.config'}:
            continue
        (target/rel.parent).mkdir(parents=True, exist_ok=True)
        shutil.copyfile(file, target/rel)
    clean_tree(target)


def check(options):
    work, dotnet = options.work.resolve(), options.dotnet.resolve(strict=True)
    work.mkdir(parents=True)
    env = clean_environment(work, dotnet)
    previous = work/'previous'
    source = work/'source'
    demo = source/'demo' if ROOT.name == 'demo' else source
    wpf = source/'desktop-wpf'
    copy_source(ROOT, demo)
    copy_source(options.previous.resolve(strict=True), previous, previous=True)
    copy_wpf(wpf)
    report = dict(passed=False, integrated=options.integrated, path=env['PATH'], real_model_requests=0,
                  suites={}, negative={}, commands={})

    def record():
        (work/'report.json').write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf8')

    def run(label, *args, cwd=source, bad=False):
        print(label, flush=True)
        report['current_step'] = label
        report['commands'][label] = dict(args=list(map(str,args)), cwd=str(cwd))
        record()
        proc = subprocess.run(args, env=dict(env, EPUB_DATA_DIR=str(work/('db-'+label))), cwd=cwd,
                              capture_output=True, timeout=300)
        (work/(label+'.log')).write_bytes(proc.stdout+proc.stderr)
        if bad:
            require(proc.returncode != 0 and b'SyntaxError' in proc.stderr and b'server.py' in proc.stderr,
                    'Broken core did not stop '+label)
            report['negative'][label] = dict(exit=proc.returncode, reason='server.py SyntaxError')
        elif proc.returncode:
            raise RuntimeError(f'{label} failed, see {work/(label+".log")}')
        return proc.stdout.decode('utf8'), proc.stderr.decode('utf8',errors='replace')

    def suite(label, path, names):
        _, err = run(label, *PYTHON, '-m', 'unittest', '-v', *names, cwd=path)
        total = int(re.search(r'^Ran (\d+) tests? in ', err, re.MULTILINE)[1])
        require(total >= len(names) and err.count(' ... ok') == total and err.rstrip().endswith('OK'),
                f'{label} missing, skipped or incomplete')
        report['suites'][label] = dict(tests=total, failures=0, errors=0, skipped=0)

    def identity(label, path):
        return json.loads(run(label,*PYTHON,path/'core/build_identity.py','--core-only')[0])

    report['core'] = core = identity('identity',demo)
    report['previous'] = old = identity('previous-identity',previous)
    report['sdk'] = run('sdk',dotnet,'--version')[0].strip()
    if options.assembly:
        assembly = options.assembly.resolve(strict=True)
        packaged = identity('packaged-identity',assembly.parent/'engine')
        require(core == packaged, 'Published engine does not match the tested sources')
    else:
        require(not options.integrated, 'Integrated mode needs --assembly from the actual package')
        run('build', dotnet,'build','-c','Release','-p:Version=0.0.0-native-check',wpf/'Workshop.csproj')
        assembly = wpf/'bin/Release/net10.0-windows/譯本工房.dll'
    report['desktop_sha256'] = hashlib.sha256(assembly.read_bytes()).hexdigest()
    project = wpf/'tests/native-profiles'
    run('probe',dotnet,'build','-c','Release',project/'NativeProfiles.csproj')
    probe = project/'bin/Release/net10.0-windows/NativeProfiles.dll'
    profiles = json.loads(run('profiles', *PYTHON, demo/'tests/native_profiles.py',
                              dotnet,probe,assembly,work/'profiles')[0])
    require(len(profiles['rejected']) == len(profiles['allowed']) == 7, 'Missing WPF cases')
    report.update(host=profiles['host'], denied=7, allowed=7,
                  profile_requests=sum(row['simulated_requests'] for row in profiles['allowed']))
    suite('baseline',demo/'tests',BASE)
    suite('migration',demo/'tests',MIGRATION)
    suite('handoff',wpf/'tests',('test_library_handoff',))
    if options.integrated:
        suite('drafts',demo/'tests',('test_desktop_drafts',))
    broken = work/'broken'
    copy_source(demo,broken)
    (broken/'core/server.py').write_bytes(b'if :')
    run('bad-identity',*PYTHON,broken/'core/build_identity.py','--core-only',bad=True)
    for name in ('check_acceptance','reuse_acceptance','reuse_upgrade'):
        upgrade = name == 'reuse_upgrade'
        script = 'tests/'+name+'.py'
        run('bad-'+name, *PYTHON, broken/script, *([broken] if upgrade else []), bad=True)
        out, _ = run(name, *PYTHON, demo/script, *([previous] if upgrade else []))
        rows = list(map(json.loads,out.splitlines())) if upgrade else [json.loads(out)]
        for row, identity_expected in zip(rows, [old,core] if upgrade else [core], strict=True):
            require((row['version'],row['core_build_id']) ==
                    (identity_expected['core_version'], identity_expected['core_build_id']), 'Version mismatch')
    clean_tree(source)
    clean_tree(previous)
    report['passed'] = True
    report.pop('current_step')
    record()
    print(work/'report.json')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dotnet',type=Path,required=True)
    parser.add_argument('--previous',type=Path,required=True,help='Trusted previous root with core and tests')
    parser.add_argument('--work',type=Path,required=True,help='New directory for all test output')
    parser.add_argument('--assembly',type=Path,help='Published WPF DLL beside engine/')
    parser.add_argument('--integrated',action='store_true',help='Also require draft integration and a published assembly')
    check(parser.parse_args())
