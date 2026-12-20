[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Python,
    [Parameter(Mandatory)][string]$Output,
    [string]$Core = (Split-Path $PSScriptRoot -Parent),
    [string]$DotNet = 'dotnet'
)
$ErrorActionPreference = 'Stop'
$Python = (Resolve-Path -LiteralPath $Python).Path
if (!$PSBoundParameters.ContainsKey('Core') -and !(Test-Path -LiteralPath (Join-Path $Core 'core\build_identity.py'))) {
    $Core = Join-Path $Core 'demo'
}
$Core = (Resolve-Path -LiteralPath $Core).Path
$Output = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Output)
if (Test-Path -LiteralPath $Output) { throw 'Use a new output folder. Existing libraries are never replaced.' }
$builder = Join-Path $Core 'core\build_identity.py'
if (!(Test-Path -LiteralPath $builder -PathType Leaf)) { throw 'Specify the folder containing core\build_identity.py.' }
$env:DOTNET_CLI_TELEMETRY_OPTOUT = '1'
$env:DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE = '1'
$env:DOTNET_NOLOGO = '1'
& $DotNet publish (Join-Path $PSScriptRoot 'Workshop.csproj') -c Release --self-contained false -o $Output
if ($LASTEXITCODE) { throw 'Desktop build failed.' }
$engine = Join-Path $Output 'engine'
& $Python -B $builder --export-core $engine
if ($LASTEXITCODE) { throw 'Core export failed.' }
$inference = Split-Path $Core -Parent
if (Test-Path -LiteralPath (Join-Path $inference 'local-inference\models') -PathType Container) {
    [IO.File]::WriteAllText((Join-Path $engine 'inference.path'), $inference, [Text.UTF8Encoding]::new($false))
}
$agy = Join-Path $Core '.runtime\agy\agy.exe'
if (Test-Path -LiteralPath $agy -PathType Leaf) {
    $cli = New-Item -ItemType Directory -Path (Join-Path $engine '.runtime\agy') -Force
    Copy-Item -LiteralPath $agy -Destination $cli.FullName
}
& $Python -B (Join-Path $PSScriptRoot 'tools\prepare_sample.py') --core $engine --destination (Join-Path $Output 'library') --empty
if ($LASTEXITCODE) { throw 'Empty preview library could not be created.' }
& $Python -B (Join-Path $PSScriptRoot 'tools\prepare_sample.py') --core $engine --destination (Join-Path $Output 'sample')
if ($LASTEXITCODE) { throw 'Isolated sample could not be created.' }
[IO.File]::WriteAllText((Join-Path $Output 'python.path'), $Python, [Text.UTF8Encoding]::new($false))
Write-Host "Ready: $Output"
