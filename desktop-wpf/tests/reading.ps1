# Dot-sourced by preview.ps1 -Exe <preview.exe> -ReadingRoot <new folder>.
# Recreate the bundled stories in a fresh shelf. Never write to the bundled sample.
if (!$ReadingRoot -or (Test-Path -LiteralPath $ReadingRoot)) { throw 'Use a new reading test folder.' }
$root = (New-Item -ItemType Directory -Path $ReadingRoot).FullName
$library = Join-Path $root 'isolated'
$base = Split-Path $Exe
$python = [IO.File]::ReadAllText((Join-Path $base 'python.path')).Trim()
$tools = Join-Path (Split-Path $PSScriptRoot) 'tools'
& $python -B (Join-Path $tools 'prepare_sample.py') --core (Join-Path $base 'engine') --destination $library
if ($LASTEXITCODE) { throw 'Sample library not created.' }
$launch = '--library "' + $library + '"'

function Find-ReadingControl($id) {
    $condition = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::AutomationIdProperty, $id)
    foreach ($item in $window.FindAll([System.Windows.Automation.TreeScope]::Descendants, $condition)) {
        if ($item.Current.BoundingRectangle.Width -gt 0) { return $item }
    }
}
function Wait-ReadingControl($id) {
    Wait-Display { (Find-ReadingControl $id).Current.IsEnabled } "Control unavailable ($id)" 15
}
function Invoke-ReadingButton($id) {
    Wait-ReadingControl $id
    (Find-ReadingControl $id).GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
}
function Get-ReadingText {
    (Find-ReadingControl ReaderSurface).GetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern)
}
function Confirm-ReadingMode([bool]$source, [bool]$translation) {
    Wait-Display {
        try {
            $text = (Get-ReadingText).DocumentRange.GetText(-1)
            return $text.Contains('月のない夜') -eq $source -and $text.Contains('無月的夜裡') -eq $translation -and
                $text.Contains('差し出された封筒')
        } catch [System.Windows.Automation.ElementNotAvailableException] { return $false }
    } "Unexpected source, translation or fallback (source=$source, translation=$translation)"
}
function Confirm-ReadingDirection([bool]$vertical) {
    # Check the actual text geometry, not just the layout button's caption.
    Wait-Display {
        try {
            $selection = (Get-ReadingText).GetSelection()
            if (!$selection -or $selection[0].GetText(-1) -ne $phrase) { return $false }
            $boxes = $selection[0].GetBoundingRectangles()
            return $boxes.Count -gt 0 -and (($boxes[0].Height -gt $boxes[0].Width) -eq $vertical)
        } catch [System.Windows.Automation.ElementNotAvailableException] { return $false }
    } "Selection or glyph direction changed unexpectedly (vertical=$vertical)"
}

try {
    Start-Preview Home
    Search-FromHome '月光信差'
    Check-Results '月光信差'
    Invoke-ReadingButton Book
    Invoke-ReadingButton OpenStudio
    Wait-Display { (Find-ReadingControl EditorLocation).Current.Name -match '第 1 段' } 'Expected the first paragraph' 15
    Invoke-ReadingButton ReadStudio
    Wait-ReadingControl ReaderSurface
    Wait-Display { (Find-ReadingControl ReaderTitle).Current.Name -match '工作稿.*月光信差' } 'Wrong book or edition'
    Confirm-ReadingMode $false $true
    Invoke-ReadingButton ReadParallel
    Confirm-ReadingMode $true $true
    Invoke-ReadingButton ReadSource
    Confirm-ReadingMode $true $false
    Invoke-ReadingButton ReadTranslation
    Confirm-ReadingMode $false $true

    $phrase = '銀色翅膀'
    (Get-ReadingText).DocumentRange.FindText($phrase, $false, $false).Select()
    Confirm-ReadingDirection $false
    Invoke-ReadingButton ReadingOptions
    Invoke-ReadingButton Vertical
    Confirm-ReadingDirection $true
    Invoke-ReadingButton Horizontal
    Confirm-ReadingDirection $false
    Invoke-ReadingButton ReadingOptions
    Invoke-ReadingButton BookmarkButton
    Wait-Display { (Find-ReadingControl ReaderNotice).Current.Name -match '已加入書籤' } 'Bookmark not saved'
    Invoke-ReadingButton ReaderMissing
    Wait-Display { (Find-ReadingControl ReaderNotice).Current.Name -match '第 4 段.*原文.*尚未選稿' } 'Wrong fallback location'
    Invoke-ReadingButton Return

    # Reopen the work and navigate back to the saved phrase, independent of the editor's cursor.
    Invoke-ReadingButton ReadStudio
    Wait-ReadingControl ReaderSurface
    Invoke-ReadingButton ReaderContents
    Wait-ReadingControl ReaderChapter0
    Invoke-ReadingButton BookmarkTab
    Wait-Display { (Find-ReadingControl ReaderMark0).Current.Name -match '第 2 段' } 'Saved bookmark missing or misnumbered'
    Invoke-ReadingButton ReaderMark0
    Confirm-ReadingDirection $false
    Invoke-ReadingButton Return

    Wait-ReadingControl Paragraph1
    (Find-ReadingControl Paragraph1).GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Select()
    Wait-Display { (Find-ReadingControl EditorLocation).Current.Name -match '第 1 段' } 'Editor cursor not reset'
    Invoke-ReadingButton PublishBook
    Wait-Display {
        (Find-ReadingControl PublishSummary).Current.Name -match '已存稿 3 / 4 段.*完整選稿 3 / 4 區塊.*待補 1 段'
    } 'Incorrect publication scope or units' 15
    Wait-ReadingControl PublishLocate
    $create = Find-ReadingControl PublishCreate
    if (!$create -or $create.Current.IsEnabled -or (Find-ReadingControl PublishStatus).Current.Name -notmatch '正式匯出受阻') {
        throw 'An incomplete book must block formal publication.'
    }
    Invoke-ReadingButton PublishLocate
    Wait-Display { (Find-ReadingControl EditorLocation).Current.Name -match '區塊 4.*第 4 段' } 'Publication returned to the wrong paragraph' 15
    Write-Host 'WPF-3 passed: source, translation, parallel, fallback, both directions, saved bookmark and blocked publication return.'
} finally {
    # A failed assertion can leave the main window disabled by a modal dialog.
    try {
        if ($process -and !$process.HasExited -and $window) {
            foreach ($id in 'Return','PublishClose') {
                if ((Find-ReadingControl $id).Current.IsEnabled) {
                    Invoke-ReadingButton $id
                    Wait-Display { !(Find-ReadingControl $id) } "Dialog did not close ($id)"
                }
            }
        }
    } finally { Stop-Preview }
}
