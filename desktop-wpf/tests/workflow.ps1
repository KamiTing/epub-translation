# Invoked from preview.ps1 -WorkflowRoot <new folder>. No production library or model.
if (!$WorkflowRoot -or (Test-Path -LiteralPath $WorkflowRoot)) { throw 'Use a new folder.' }
$root = (New-Item -ItemType Directory -Path $WorkflowRoot).FullName
$library = Join-Path $root 'isolated'
$fixture = Join-Path $root 'sample.epub'
$base = Split-Path $Exe
$python = [IO.File]::ReadAllText((Join-Path $base 'python.path')).Trim()
$tools = Join-Path (Split-Path $PSScriptRoot) 'tools'
& $python -B (Join-Path $tools 'prepare_sample.py') --core (Join-Path $base 'engine') --destination $library --empty
if ($LASTEXITCODE) { throw 'Empty library not created.' }
$source = @'
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from prepare_sample import make_epub
lines = ["邮递员打开箱子。", "云挡住了阳光。", "雨落在门前。"]
Path(sys.argv[2]).write_bytes(make_epub("小镇邮差", [(line, None) for line in lines], language="zh-Hans"))
'@
& $python -B -c $source $tools $fixture
if ($LASTEXITCODE) { throw 'Fixture unavailable.' }
$launch = '--library "' + $library + '"'
function Find-UI($id) {
    $condition = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::AutomationIdProperty, $id)
    foreach ($element in $window.FindAll([System.Windows.Automation.TreeScope]::Descendants, $condition)) {
        if ($element.Current.BoundingRectangle.Width -gt 0) { return $element }
    }
}
function Wait-UI($id) {
    Wait-Display { $b = Find-UI $id; $b -and $b.Current.IsEnabled } "Control unavailable ($id)" 15
}
function Push-Button($id) {
    Wait-UI $id
    (Find-UI $id).GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
}
function Select-Node($id) {
    Wait-UI $id
    (Find-UI $id).GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Select()
}
function Set-Field($id, $value) {
    Wait-UI $id
    (Find-UI $id).GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).SetValue($value)
}
function Show-Translation {
    if ((Find-UI ToggleWork).Current.Name -eq '開啟翻譯面板') { Push-Button ToggleWork }
}
function Show-Text {
    if ((Find-UI ToggleWork).Current.Name -eq '返回章段編輯') { Push-Button ToggleWork }
}
function Confirm-Local($expected) {
    Push-Button PreviewWork
    Wait-UI PlanScope
    if ((Find-UI Consent) -or (Find-UI PlanCost).Current.Name -notmatch '派送 0 次' -or
            (Find-UI PlanScope).Current.Name -notmatch $expected) { throw 'Unexpected scope or model prompt' }
    Push-Button Commit
    Wait-Display { (Find-UI Status).Current.Name -match '已完成' } 'Local job did not finish' 15
    Show-Text
}
try {
    Start-Preview Home
    Push-Button FirstImport
    Push-Button ImportBook
    Set-Field ImportPath $fixture
    Select-Node ImportChinese
    Push-Button ImportStart
    Select-Node Paragraph2
    Show-Translation
    Select-Node Translate
    Confirm-Local '^1 段.*1 區塊'
    Wait-Display { (Find-UI ChapterProgress).Current.Name -match '1／3 段，待補 2 段.*0／1 區塊' } 'Incorrect partial counts'
    if ((Find-UI BookProgress).Current.Name -notmatch '0／1 章') { throw 'Premature completion' }
    Push-Button MissingCount
    Wait-UI ReviewGoTo
    if ((Find-UI ReviewGoTo).Current.Name -notmatch '第 1 段' -or
        (Find-UI ReviewMissing).Current.Name -ne '待補 2 段') { throw 'Wrong missing paragraph' }
    Push-Button ReviewGoTo
    Wait-UI PreviewMissing
} finally { Stop-Preview }
try {
    Start-Preview Home
    Push-Button Book
    Push-Button OpenStudio
    Select-Node ScopeChapter
    Show-Translation
    Select-Node Pipeline
    Confirm-Local '新增 2、重做 0、沿用 1'
    Wait-Display { (Find-UI ChapterProgress).Current.Name -match '3／3 段.*1／1 區塊' } 'Did not assemble'
    Select-Node Paragraph2
    Wait-Display { (Find-UI TargetText).GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).Current.Value -eq '雲擋住了陽光。' } 'Lost the second paragraph'
    Set-Field TargetText '雲遮住了陽光。'
    [void]$process.CloseMainWindow()
    Push-Button KeepEditing
    Push-Button SaveEdit
    Wait-Display { (Find-UI EditState).Current.Name -in '已儲存','可編輯' } 'Edit not saved'
    Wait-UI UndoCorrection
} finally { Stop-Preview }
try {
    Start-Preview Home
    Push-Button Book
    Push-Button OpenStudio
    Wait-UI UndoCorrection
    function Selected-Phrase {
        (Find-UI TargetText).GetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern).GetSelection()[0].GetText(-1)
    }
    if ((Selected-Phrase) -ne '遮') { throw 'Edit position lost after restart' }
    Push-Button UndoCorrection
    Wait-Display { (Selected-Phrase) -eq '擋' } 'Undo failed to restore the original selection'
    Push-Button EditPhrase
    Set-Field PhraseText '不要儲存'
    Push-Button CancelPhrase
    Push-Button DiscardEdit
    Wait-Display { (Selected-Phrase) -eq '擋' } 'Lost selection after cancelling'
    Write-Host 'WPF-2 passed: partial draft, missing paragraph, assembly, guarded save, restart, undo and cancel.'
} finally { Stop-Preview }
