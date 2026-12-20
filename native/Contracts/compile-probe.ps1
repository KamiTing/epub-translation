$ErrorActionPreference = 'Stop'
$fx = Join-Path $env:windir 'Microsoft.NET\Framework64\v4.0.30319'
$bin = Join-Path $PSScriptRoot 'bin'
New-Item -Path $bin -ItemType Directory -Force | Out-Null
$exe = Join-Path $bin 'CoreProbe.exe'
& "$fx\csc.exe" /nologo /codepage:65001 /target:exe /optimize+ /reference:System.Runtime.Serialization.dll "/out:$exe" "$PSScriptRoot\Desktop.cs" "$PSScriptRoot\CoreProbe.cs"
if ($LASTEXITCODE -ne 0) { throw 'CoreProbe failed to compile' }
