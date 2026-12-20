param(
    [string]$Partial,
    [string]$Filled,
    [string]$Frame,
    [string]$Description
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$fixtures = Join-Path $root 'fixtures\desktop'
if (-not (Test-Path -LiteralPath $fixtures -PathType Container)) {
    $fixtures = Join-Path $root 'demo\fixtures\desktop'
}
if (-not $Partial) { $Partial = Join-Path $fixtures 'partial.json' }
if (-not $Filled) { $Filled = Join-Path $fixtures 'filled.json' }
if ($Description -and !$Frame) { throw 'Supply -Frame with -Description' }
$fx = Join-Path $env:windir 'Microsoft.NET\Framework64\v4.0.30319'
$bin = Join-Path $PSScriptRoot 'bin'
New-Item -Path $bin -ItemType Directory -Force | Out-Null
$exe = Join-Path $bin 'ContractCheck.exe'
& "$fx\csc.exe" /nologo /codepage:65001 /target:exe /optimize+ /reference:System.Runtime.Serialization.dll "/out:$exe" "$PSScriptRoot\Desktop.cs" "$PSScriptRoot\ContractCheck.cs"
if ($LASTEXITCODE -ne 0) { throw 'ContractCheck failed to compile' }
$inputs = @($Partial, $Filled)
if ($Frame) { $inputs += $Frame }
if ($Description) { $inputs += $Description }
& $exe @inputs
if ($LASTEXITCODE -ne 0) { throw 'ContractCheck failed' }
