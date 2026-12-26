@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0" || goto repair
for %%F in (installed.version Workshop.exe python.path native.json native_package.py) do if not exist ".runtime\wpf\%%F" goto repair
if not exist "data\library.sqlite" goto repair
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -Command "$ErrorActionPreference='Stop'; $root='.runtime\wpf'; $py=[IO.File]::ReadAllText($root+'\python.path').Trim(); if ($py -notmatch '^[A-Za-z]:\\.+\\python\.exe$') {exit 1}; $dll=Get-ChildItem -LiteralPath $root -Filter *.dll -File; if ($dll.Count -ne 1 -or $dll.VersionInfo.ProductVersion -cne [IO.File]::ReadAllText($root+'\installed.version').Trim()) {exit 1}; & $py -I -B -X utf8 ($root+'\native_package.py') launch; exit $LASTEXITCODE"
if errorlevel 1 goto repair
exit /b 0
:repair
echo 無法啟動譯本工房。先核對原書庫 data\library.sqlite 和 Python 環境，再關閉程式並用原生套件執行 desktop-wpf\install.ps1 修復。請勿建立空庫取代原書庫。
pause
exit /b 1
