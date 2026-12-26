[CmdletBinding(DefaultParameterSetName='Existing')]
param(
    [Parameter(Mandatory)][string]$Package,
    [Parameter(Mandatory)][string]$Core,
    [Parameter(Mandatory)][string]$Backup,
    [Parameter(ParameterSetName='New')][switch]$NewLibrary,
    [Parameter(ParameterSetName='Previous')][switch]$Rollback,
    [switch]$AsJson
)
$ErrorActionPreference = 'Stop'
$Package = (Resolve-Path -LiteralPath $Package).Path
$Core = (Resolve-Path -LiteralPath $Core).Path
$Backup = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Backup)
$python = [IO.File]::ReadAllText((Join-Path $Package 'python.path')).Trim()
if ($python -notmatch '^[A-Za-z]:\\.+\\python\.exe$' -or !(Test-Path -LiteralPath $python -PathType Leaf)) {
    throw '請先在本機建置並驗證原生發行包及 Python 環境。'
}
$version = (Get-Item -LiteralPath (Join-Path $Package '譯本工房.dll')).VersionInfo.ProductVersion
if (!$version) { throw '無法辨識原生桌面版本。' }
$mode = @()
if ($NewLibrary) { $mode += '--new-library' }
if ($Rollback) { $mode += '--rollback' }
$installer = Join-Path $PSScriptRoot 'tools\native_install.py'
$result = & $python -I -B -X utf8 $installer --root $Package --home $Core --backup $Backup --version $version @mode
if ($LASTEXITCODE) { throw '無法安全安裝。請核對上方原因。切勿用舊備份覆蓋書庫。' }
if ($AsJson) { Write-Output $result; return }
$report = $result | ConvertFrom-Json
Write-Host "已安裝原生桌面 $version。書庫備份位於 $Backup"
if ($report.previous) { Write-Host "原程式另存於 $($report.previous)" }
Write-Output $report
