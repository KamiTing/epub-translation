# PowerShell 7 on Windows. Drive the compiled WPF preview through UI Automation.
param([Parameter(Mandatory)][string] $Exe, [string] $WorkflowRoot, [string] $ReadingRoot)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$Exe = (Resolve-Path -LiteralPath $Exe).Path
$marker = Join-Path (Split-Path $Exe) 'sample\.wpf-preview'
if ([IO.File]::ReadAllText($marker).Trim() -ne 'wpf-preview-v1') { throw 'Not an isolated preview.' }
$launch = '--sample'

function Get-Controls($id) {
    $condition = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::AutomationIdProperty, $id)
    $items = $window.FindAll([System.Windows.Automation.TreeScope]::Descendants, $condition)
    foreach ($element in $items) {
        if (!$element.Current.IsOffscreen -and $element.Current.BoundingRectangle.Width -gt 0) { $element }
    }
}
function Wait-Display([scriptblock] $test, [string] $message, [int] $timeout = 6) {
    $clock = [Diagnostics.Stopwatch]::StartNew()
    do {
        if (& $test) { return }
        Start-Sleep -Milliseconds 60
    } while ($clock.Elapsed.TotalSeconds -lt $timeout)
    throw $message
}
function Start-Preview($expect) {
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $script:process = Start-Process -FilePath $Exe -ArgumentList $launch -PassThru -WindowStyle Hidden
    Wait-Display {
        if ($process.HasExited) { throw 'Application exited before opening the window.' }
        $process.Refresh()
        if ($process.MainWindowHandle -eq 0) { return $false }
        $script:window = [System.Windows.Automation.AutomationElement]::FromHandle($process.MainWindowHandle)
        return [bool](Get-Controls $expect)
    } "Did not reach $expect" 35
    Write-Host "$expect after $($clock.ElapsedMilliseconds) ms"
}
function Stop-Preview {
    if ($process -and !$process.HasExited) {
        [void]$process.CloseMainWindow()
        if (!$process.WaitForExit(25000) -or $process.ExitCode) { throw 'Shutdown not acknowledged.' }
    }
}
function Invoke-Button($id, $which = 0) {
    $button = @(Get-Controls $id)[$which]
    if (!$button) { throw "Button unavailable ($id)" }
    $button.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
}
function Set-Query($query) {
    (Get-Controls 'Search').GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).SetValue($query)
}
function Search-FromHome($query) {
    Invoke-Button Home
    Wait-Display { Get-Controls SubmitSearch } 'Home search unavailable'
    Set-Query $query
    Invoke-Button SubmitSearch
    Wait-Display { Get-Controls Projects } 'Did not navigate to the library'
}
function Check-Results([string] $titles) {
    Wait-Display {
        $list = @(Get-Controls Title | ForEach-Object { $_.Current.Name })
        return ($list -join '/' -eq $titles) -and ([bool](Get-Controls NoResults) -eq ($titles.Length -eq 0))
    } "Unexpected book list or empty-state conflict. Expected [$titles]"
}
function Toggle-Pending {
    (Get-Controls OnlyPending).GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern).Toggle()
}
if ($ReadingRoot) {
    . (Join-Path $PSScriptRoot 'reading.ps1')
    return
}
if ($WorkflowRoot) {
    . (Join-Path $PSScriptRoot 'workflow.ps1')
    return
}
try {
    Start-Preview Home
    Search-FromHome '星渡郵便局'
    Check-Results '月光信差/白塔的回信'
    Toggle-Pending
    Check-Results '月光信差'
    Invoke-Button Book
    Wait-Display { (Get-Controls BookTitle).Current.Name -eq '月光信差' } 'Wrong volume'
    Invoke-Button BackButton
    Check-Results '月光信差'
    Wait-Display { (Get-Controls Book).Current.HasKeyboardFocus } 'Lost the original row'
    Toggle-Pending
    Check-Results '月光信差/白塔的回信'
    Search-FromHome '白塔'
    Check-Results '白塔的回信'
    Toggle-Pending
    Check-Results ''
    Toggle-Pending
    Check-Results '白塔的回信'
    Set-Query '找不到這本'
    Check-Results ''
    Invoke-Button Reset
    Wait-Display { @(Get-Controls Title).Count -eq 4 } 'Reset did not restore all projects'
    Search-FromHome '狐火茶屋'
    Check-Results '狐火茶屋'
    Toggle-Pending
    Check-Results '狐火茶屋'
    Invoke-Button Home
    Wait-Display { Get-Controls Pending } 'Missing pending shortcut'
    Invoke-Button Pending
    Check-Results '狐火茶屋/月光信差'
    Invoke-Button Editions
    Check-Results '雪國的鐘匠 · 閱讀版 1'
    Invoke-Button Book
    Wait-Display { (Get-Controls BookTitle).Current.Name -eq '雪國的鐘匠 · 閱讀版 1' } 'Edition details missing'
    Wait-Display { (Get-Controls Title).Current.Name -eq '雪國的鐘匠' } 'Edition has the wrong source'
    Invoke-Button Book
    Wait-Display { (Get-Controls BookTitle).Current.Name -eq '雪國的鐘匠' } 'Source project unavailable'
    Invoke-Button BackButton
    Wait-Display { (Get-Controls BookTitle).Current.Name -eq '雪國的鐘匠 · 閱讀版 1' } 'Edition context lost'
    Invoke-Button BackButton
    Check-Results '雪國的鐘匠 · 閱讀版 1'
    Invoke-Button Projects
    Check-Results '狐火茶屋/月光信差'

    $owner = $process
    $ownerWindow = $window
    try {
        Start-Preview CloseNotice
        if ((Get-Controls Headline).Current.Name -ne '這份書庫已在使用中' -or (Get-Controls Library)) {
            throw 'Second instance did not stop at the busy notice'
        }
    } finally {
        if ($process.Id -ne $owner.Id) { Stop-Preview }
        $script:process = $owner
        $script:window = $ownerWindow
    }
    Check-Results '狐火茶屋/月光信差'
} finally { Stop-Preview }

try {
    Start-Preview Home
    Search-FromHome '月光信差'
    Check-Results '月光信差'
    if ((Get-Controls Book).Current.Name -notmatch '待人工驗證 1 項.*3 / 4') { throw 'Progress changed on reopen' }
    Invoke-Button Reset
    Invoke-Button Editions
    Check-Results '雪國的鐘匠 · 閱讀版 1'
    Write-Host 'GUI-07 passed; project progress, edition and pending state present after reopening.'
} finally { Stop-Preview }
