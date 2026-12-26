# Dot-sourced only from native_window.ps1 on a private desktop using test_chapter_display.sample.
function Find-Caption([string]$Id, [string]$Text = '') {
    $condition = if ($Id) {
        [System.Windows.Automation.PropertyCondition]::new([System.Windows.Automation.AutomationElement]::AutomationIdProperty,$Id)
    } else {
        [System.Windows.Automation.PropertyCondition]::new([System.Windows.Automation.AutomationElement]::NameProperty,$Text)
    }
    foreach ($e in $window.FindAll([System.Windows.Automation.TreeScope]::Descendants, $condition)) {
        if ($e.Current.BoundingRectangle.Width -gt 0 -and $e.Current.Name.Contains($Text)) { $e }
    }
}
function Wait-Caption([string]$Id,[string]$Text,[int]$Which=0) {
    $clock=[Diagnostics.Stopwatch]::StartNew()
    do {
        $found = @(Find-Caption $Id $Text)
        if ($found.Count -gt $Which -and $found[$Which].Current.IsEnabled) { return $found[$Which] }
        Start-Sleep -Milliseconds 75
    } while ($clock.Elapsed.TotalSeconds -lt 12 -and !$process.HasExited)
    $labels = @(Find-Caption $Id | ForEach-Object { $_.Current.Name })
    throw "Missing caption [$Text] for $Id ($Which), found $labels"
}
function Select-Caption([string]$Id,[string]$Text,[int]$Which=0) {
    (Wait-Caption $Id $Text $Which).GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
}
function Check-ReadingPage([string]$Position, [string]$Line) {
    [void](Wait-Caption ChapterName "目錄位置 $Position")
    $text=(Wait-Caption ReaderSurface '').GetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern)
    if (!$text.DocumentRange.GetText(-1).Contains($Line)) { throw "Wrong reader destination for $Position" }
    Invoke-Control Return
    [void](Wait-Caption ShelfQuery '')
}
function Show-Letters {
    Invoke-Control ShelfToggle
    [void](Wait-Caption ShelfQuery '')
    (Get-ValueControl ShelfQuery).SetValue('ＸＸ')
    [void](Wait-Caption ShelfCount '找到 2 章')
}

[void](Wait-Control ContextLabel { param($Item) $Item.Current.Name -eq '獨立書庫' })
Invoke-Control Book
[void](Wait-Caption BookTitle '潮汐信箱')
Invoke-Control ShelfToggle
[void](Wait-Caption ShelfQuery '')
foreach ($pair in @(@('０　潮','0　潮騒'), @('００　青','00　青い灯'), @('１．５','1.5　橋'), @('.5 風','.5　風'), @('0035','００３５　夜明け'))) {
    (Get-ValueControl ShelfQuery).SetValue($pair[0])
    [void](Wait-Caption ShelfCount '找到 1 章')
    [void](Wait-Caption ShelfChapterTitle $pair[1])
}
(Get-ValueControl ShelfQuery).SetValue('前卷')
[void](Wait-Caption ShelfCount '找到 4 章')
(Get-ValueControl ShelfQuery).SetValue('潮騒前卷')
[void](Wait-Caption ShelfCount '找不到符合的章節')
Write-Output 'PASS shelf titles and independent chapter and volume search'
(Get-ValueControl ShelfQuery).SetValue('xx')
[void](Wait-Caption ShelfCount '找到 2 章')
Select-Caption ShelfRead '目錄位置 4'
Check-ReadingPage '4' '二通目'
Write-Output 'PASS work copy opens the second letter at the fourth position'
Select-Caption ShelfEdit '目錄位置 5'
[void](Wait-Caption EditorLocation 'xx　手紙（同名章節　·　目錄位置 5）')
[void](Wait-Caption Chapter4 '目錄位置 5')
[void](Wait-Caption Chapter6 '目錄位置 4')
if ((Wait-Control ToggleWork).Current.Name -match '開啟|顯示') { Invoke-Control ToggleWork }
[void](Wait-Caption Scope '目錄位置 5')
Invoke-Control OpenReview
[void](Wait-Caption Heading '目錄位置 5')
Select-Caption '' '關閉待辦'
[void](Wait-Caption OpenReview '')
Invoke-Control ReadStudio
[void](Wait-Caption ChapterName '目錄位置 5')
$text=(Wait-Caption ReaderSurface '').GetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern)
if (!$text.DocumentRange.GetText(-1).Contains('一通目')) { throw 'Editor opened the wrong letter.' }
Invoke-Control Return
[void](Wait-Caption StudioBack '')
Invoke-Control StudioBack
[void](Wait-Caption OpenStudio '')
Write-Output 'PASS shelf to editor, workflow, review, reader and back'
Show-Letters
Select-Caption ShelfEdit '目錄位置 4'
[void](Wait-Caption EditorLocation '目錄位置 4')
Invoke-Control StudioBack
[void](Wait-Caption OpenStudio '')
Write-Output 'PASS explicit selection outranks previously saved editor position'
Invoke-Control BackButton
Invoke-Control Library
Invoke-Control Editions
[void](Wait-Caption Title '匯出時的目錄')
Invoke-Control Book
[void](Wait-Caption BookTitle '匯出時的目錄')
Show-Letters
if (Find-Caption ShelfEdit) { throw 'A frozen edition must not offer editing.' }
Select-Caption ShelfRead '目錄位置 4'
Check-ReadingPage '4' '一通目'
Select-Caption ShelfRead '目錄位置 6'
Check-ReadingPage '6' '二通目'
Write-Output 'PASS frozen edition opens both same-name chapters in the original order'
