"""Find the native Codex CLI when Explorer has no Codex-specific PATH."""
import functools,json,os,pathlib,shutil,subprocess

@functools.lru_cache(maxsize=1)
def registered_windows_roots():
    if os.name!='nt':return ()
    powershell=pathlib.Path(os.environ.get('SystemRoot',r'C:\Windows'))/'System32/WindowsPowerShell/v1.0/powershell.exe'
    # Fixed, read-only query. No profiles, shell interpolation, credentials, or installation.
    command="[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new(); @(Get-AppxPackage -Name OpenAI.Codex | Select-Object -ExpandProperty InstallLocation) | ConvertTo-Json -Compress"
    try:
        r=subprocess.run([str(powershell),'-NoProfile','-NonInteractive','-WindowStyle','Hidden','-Command',command],capture_output=True,text=True,encoding='utf-8-sig',timeout=12,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        roots=json.loads(r.stdout) if r.returncode==0 and r.stdout.strip() else []
        return tuple(pathlib.Path(p) for p in ([roots] if isinstance(roots,str) else roots) if isinstance(p,str) and pathlib.Path(p).is_absolute())
    except (OSError,ValueError,subprocess.TimeoutExpired):return ()

def resolve_codex():
    explicit=os.environ.get('EPUB_CODEX_PATH')
    if explicit:
        p=pathlib.Path(explicit)
        if p.is_absolute() and p.is_file():return str(p)
        raise ValueError('EPUB_CODEX_PATH 指定的 Codex 執行檔不存在，請修正後重開程式')
    if os.name!='nt':
        exe=shutil.which('codex')
        if exe:return exe
    else:
        # Do not search the working directory or invoke a .cmd/.ps1 wrapper.
        for directory in os.get_exec_path():
            p=pathlib.Path(directory.strip('"'))
            if not directory or not p.is_absolute() or p.resolve()==pathlib.Path.cwd():continue
            exe=p/'codex.exe'
            if exe.is_file():return str(exe)
        for _ in range(2):
            for root in registered_windows_roots():
                exe=root/'app/resources/codex.exe'
                if exe.is_file():return str(exe)
            registered_windows_roots.cache_clear()
        local=os.environ.get('LOCALAPPDATA')
        if local:
            for sub in ('Programs/Codex/resources/codex.exe','Programs/Codex/app/resources/codex.exe'):
                exe=pathlib.Path(local)/sub
                if exe.is_file():return str(exe)
    raise ValueError('找不到可用的 Codex 執行檔。已檢查 PATH 與 Windows 的 Codex 安裝；若是自訂安裝，請設定 EPUB_CODEX_PATH 為完整執行檔路徑後重開程式。')
