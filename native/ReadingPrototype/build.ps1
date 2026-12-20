$ErrorActionPreference = 'Stop'
$fx = Join-Path $env:windir 'Microsoft.NET\Framework64\v4.0.30319'
$bin = Join-Path $PSScriptRoot 'bin'
New-Item -Path $bin -ItemType Directory -Force | Out-Null
$exe = Join-Path $bin 'ReadingPrototype.exe'
$refs = @('WindowsBase','PresentationCore','PresentationFramework') | ForEach-Object { "/reference:$fx\WPF\$_.dll" }
& "$fx\csc.exe" /nologo /target:winexe /platform:x64 /optimize+ /codepage:65001 /reference:System.Xaml.dll $refs "/resource:$PSScriptRoot\Reader.xaml,Reader.xaml" "/out:$exe" "$PSScriptRoot\Reader.cs" "$PSScriptRoot\Story.cs"
if ($LASTEXITCODE -ne 0) { throw 'Build failed' }
Write-Output $exe
