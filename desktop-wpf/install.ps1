[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Package,
    [Parameter(Mandatory)][string]$Core,
    [Parameter(Mandatory)][string]$Backup
)
# Activate only a tested build. Never open the original SQLite database here.
$ErrorActionPreference = 'Stop'
$Package = (Resolve-Path -LiteralPath $Package).Path
$Core = (Resolve-Path -LiteralPath $Core).Path
$runtime = (Resolve-Path -LiteralPath (Join-Path $Core '.runtime')).Path
$active = Join-Path $runtime 'wpf'
$source = Join-Path $Core 'data'
$Backup = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Backup)
if ((Test-Path -LiteralPath $active) -or (Test-Path -LiteralPath $Backup)) {
    throw '既有程式與備份不會被取代。請確認部署位置。'
}
if ((Get-Item -LiteralPath $runtime -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw '執行環境不可為轉接點。'
}
if (!(Test-Path -LiteralPath (Join-Path $source 'library.sqlite') -PathType Leaf) -or
    (Test-Path -LiteralPath (Join-Path $source '.wpf-preview'))) {
    throw '需要既有書庫。範例與預覽書庫不能直接設為正式版。'
}
$python = (Get-Content -Raw -LiteralPath (Join-Path $Package 'python.path')).Trim()
if (![IO.Path]::IsPathFullyQualified($python) -or !(Test-Path -LiteralPath $python -PathType Leaf)) {
    throw '請先在本機建置並驗證發行包。'
}
$version = (Get-Item -LiteralPath (Join-Path $Package '譯本工房.dll')).VersionInfo.ProductVersion
if ($version -ne '0.43.0') { throw '桌面版本不符。' }
$identity = & $python -I -B (Join-Path $Core 'core\build_identity.py') --core-only
if ($LASTEXITCODE) { throw '無法檢查原有核心。' }
$packageIdentity = & $python -I -B (Join-Path $Package 'engine\core\build_identity.py') --core-only
if ($LASTEXITCODE -or ($identity | ConvertFrom-Json).core_build_id -ne ($packageIdentity | ConvertFrom-Json).core_build_id) {
    throw '兩個入口必須使用同一版核心。'
}
$report = & $python -I -B (Join-Path $PSScriptRoot 'tools\library_handoff.py') --core (Join-Path $Core 'core') --source $source --destination $Backup --stage
if ($LASTEXITCODE) { throw '無法安全交接，保留原入口。' }
$status = $report | ConvertFrom-Json
if (!$status.stage -or !$status.integrity -or !$status.foreign_keys -or $status.schema -ne 9) {
    throw '交接結果不完整，保留原入口。'
}
# Publish the entire directory in one rename. Do not copy either sample library.
$stage = Join-Path $runtime ('wpf-staging-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $stage | Out-Null
foreach ($item in 'python.path','譯本工房.dll','譯本工房.deps.json','譯本工房.runtimeconfig.json') {
    Copy-Item -LiteralPath (Join-Path $Package $item) -Destination $stage
}
Copy-Item -LiteralPath (Join-Path $Package '譯本工房.exe') -Destination (Join-Path $stage 'Workshop.exe')
Copy-Item -LiteralPath (Join-Path $Package 'engine') -Destination $stage -Recurse
[IO.File]::WriteAllText((Join-Path $stage 'installed.version'), $version, [Text.UTF8Encoding]::new($false))
[IO.Directory]::Move($stage, $active)
Write-Output "WPF $version 已安裝。原書庫未開啟，已驗證的備份位於 $Backup"
