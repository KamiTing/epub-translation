param(
    [Parameter(Mandatory=$true)][string]$Output,
    [Parameter(Mandatory=$true)][string]$Python,
    [string]$Dotnet = "dotnet"
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath "$PSScriptRoot\..\..\..").Path
$core = if (Test-Path -LiteralPath "$root\demo\core") { "$root\demo\core" } else { "$root\core" }
$exe = (Resolve-Path -LiteralPath $Python).Path
if (Test-Path -LiteralPath $Output) { throw "Choose a new output folder. Existing reader copies must be preserved." }
& $Dotnet publish "$PSScriptRoot\ReaderSession.csproj" -c Release --self-contained false -p:UseSharedCompilation=false -o $Output -v:q
if ($LASTEXITCODE) { throw 'WPF publish failed.' }
$dir = (Resolve-Path -LiteralPath $Output).Path
& $exe -I -B -X utf8 "$core\build_identity.py" --export-core "$dir\engine" | Out-Null
if ($LASTEXITCODE) { throw 'Could not copy core.' }
$modules = New-Item -ItemType Directory -Path "$dir\engine\experiments\reader" -Force
foreach ($file in 'reader_document','reader_document_sqlite','reader_history','reader_output','reader_sample','reader_session',
                  'reader_impact','reader_lookup','reader_proposals','reader_revisions','reader_workflow',
                  'reader_tools','reader_term_undo','reader_term_identity','reader_backup',
                  'reader_publication','reader_publication_resources','reader_whole_publication',
                  'reader_whole_resources','reader_release','reader_handoff','reader_handoff_files') {
    Copy-Item -LiteralPath "$root\experiments\reader\$file.py" -Destination $modules.FullName
}
[System.IO.File]::WriteAllText("$dir\python.path", $exe)
