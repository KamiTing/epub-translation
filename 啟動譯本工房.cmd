@echo off
cd /d "%~dp0"
if not exist ".runtime\wpf\installed.version" goto legacy
start "" ".runtime\wpf\Workshop.exe" --installed
exit /b
:legacy
start "" ".runtime\electron\electron.exe" "."
