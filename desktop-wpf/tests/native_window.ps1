# Use private_desktop.py and a synthetic installation or test_chapter_display fixture.
param(
    [Parameter(Mandatory)][string]$Folder,
    [Parameter(Mandatory)][ValidateSet('Home','Write','Read','Resume','Empty','Chapters','ImportClose')][string]$Action
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
Add-Type @'
using System.Runtime.InteropServices;
using System.Text;
public static class IsolatedWindow {
    [DllImport("user32")] static extern nint GetThreadDesktop(uint id);
    [DllImport("kernel32")] static extern uint GetCurrentThreadId();
    delegate bool WindowProc(nint hwnd, nint ptr);
    [DllImport("user32")] static extern bool EnumDesktopWindows(nint desktop, WindowProc proc, nint ptr);
    [DllImport("user32")] static extern uint GetWindowThreadProcessId(nint hwnd, out int pid);
    [DllImport("user32")] static extern bool IsWindowVisible(nint hwnd);
    [DllImport("user32")] public static extern bool IsWindowEnabled(nint hwnd);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern int GetWindowText(nint hwnd, StringBuilder text, int size);
    [DllImport("user32")] public static extern bool PostMessageW(nint hwnd, int message, nint a, nint b);
    public static nint Find(int process) {
        nint result = 0;
        EnumDesktopWindows(GetThreadDesktop(GetCurrentThreadId()), (hwnd, ptr) => {
            GetWindowThreadProcessId(hwnd, out var pid);
            if (pid != process || !IsWindowVisible(hwnd)) return true;
            var title = new StringBuilder(256);
            if (GetWindowText(hwnd, title, 256) == 0 || !title.ToString().StartsWith("譯本工房")) return true;
            result = hwnd;
            return false;
        }, 0);
        return result;
    }
    [DllImport("user32", CharSet=CharSet.Unicode)]
    static extern bool GetUserObjectInformation(nint obj, int index, StringBuilder text, int size, out int needed);
    public static bool IsPrivate() {
        var name = new StringBuilder(128);
        return GetUserObjectInformation(GetThreadDesktop(GetCurrentThreadId()), 2, name, 256, out _)
            && name.ToString().StartsWith("Workshop-");
    }
}
'@
if (![IsolatedWindow]::IsPrivate() -or
    [IO.File]::ReadAllText((Join-Path $Folder '.native-install-test')) -cne 'synthetic') {
    throw 'Run only on a private desktop with a disposable fixture.'
}
function Find-Control([string]$Id) {
    $condition = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::AutomationIdProperty, $Id)
    foreach ($item in $window.FindAll([System.Windows.Automation.TreeScope]::Descendants, $condition)) {
        if (!$item.Current.IsOffscreen -and $item.Current.BoundingRectangle.Width -gt 0) { return $item }
    }
}
function Wait-Control([string]$Id, [scriptblock]$Check = { param($Element) $Element.Current.IsEnabled }) {
    $clock = [Diagnostics.Stopwatch]::StartNew()
    do {
        if ($process.HasExited) { throw "Window closed before $Id." }
        $process.Refresh()
        if (!$script:main) {
            $hwnd = [IsolatedWindow]::Find($process.Id)
            if ($hwnd -ne [IntPtr]::Zero) {
                $script:main = $hwnd
            }
        }
        if ($script:main) {
            $script:window = [System.Windows.Automation.AutomationElement]::FromHandle($script:main)
            $item = Find-Control $Id
            if ($item -and (& $Check $item)) { return $item }
            if ((Find-Control CloseNotice)) { throw "Unexpected error at $Id. $((Find-Control Headline).Current.Name)" }
        }
        Start-Sleep -Milliseconds 90
    } while ($clock.Elapsed.TotalSeconds -lt 40)
    throw "Control $Id unavailable in $($process.MainWindowTitle). Automation root $($window.Current.Name) $($window.Current.ClassName)."
}
function Invoke-Control([string]$Id) {
    (Wait-Control $Id).GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
}
function Get-ValueControl([string]$Id) {
    (Wait-Control $Id).GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
}
$exe = Join-Path $Folder '.runtime\wpf\Workshop.exe'
if ($Action -eq 'Chapters') {
    $exe = Join-Path $Folder 'app\譯本工房.exe'
    $shelf = Join-Path $Folder 'library'
    if ([IO.File]::ReadAllText((Join-Path $shelf '.wpf-preview')) -cne 'wpf-preview-v1') { throw 'Isolated fixture only' }
    $process = Start-Process -FilePath $exe -ArgumentList @('--library', ('"' + $shelf + '"')) -WindowStyle Hidden -PassThru
} else {
    $entry = Join-Path $Folder '啟動譯本工房.cmd'
    $reply = (& $entry | Out-String)
    if ($LASTEXITCODE -or $reply -notmatch 'Workshop.exe --installed PID=(\d+)') { throw "Launch failed. $reply" }
    $process = Get-Process -Id ([int]$Matches[1])
}
if ($process.Path -ne $exe) { throw 'Unexpected image.' }
try {
    [void](Wait-Control Home)
    if ($Action -eq 'ImportClose') {
        # Empty synthetic installation with a local sample.epub. Send exactly one
        # WM_CLOSE at modal dismissal, before waiting for the first paragraph.
        $fixture = (Resolve-Path -LiteralPath (Join-Path $Folder 'sample.epub')).Path
        Invoke-Control FirstImport
        Invoke-Control ImportBook
        (Get-ValueControl ImportPath).SetValue($fixture)
        if ([IsolatedWindow]::IsWindowEnabled($script:main)) { throw 'Import dialog did not open.' }
        $handle = $process.Handle
        Invoke-Control ImportStart
        $timer = [Diagnostics.Stopwatch]::StartNew()
        while (![IsolatedWindow]::IsWindowEnabled($script:main)) {
            if ($timer.Elapsed.TotalSeconds -gt 20) { throw 'Import did not finish.' }
            [Threading.Thread]::Sleep(1)
        }
        if (![IsolatedWindow]::PostMessageW($script:main,16,0,0) -or !$process.WaitForExit(12000) -or
            $process.ExitCode -ne 0) { throw 'First close after import was not acknowledged.' }
        if (@(Get-ChildItem -LiteralPath (Join-Path $Folder 'data') -Filter '*.epub').Count -ne 1) {
            throw 'Expected exactly one imported book.'
        }
        Write-Output 'ImportClose passed, one close and one book.'
        return
    }
    if ($Action -eq 'Chapters') {
        . (Join-Path $PSScriptRoot 'chapter_window.ps1')
        return
    }
    [void](Wait-Control ContextLabel { param($Item) $Item.Current.Name -eq '正式書庫' })
    if ($process.Modules.ModuleName -match '^(?:electron|node|libcef|chrome|webview2loader)\.') {
        throw 'Unexpected browser module.'
    }
    if ($Action -eq 'Empty') { [void](Wait-Control FirstImport) }
    if ($Action -notin 'Empty','Home') {
        (Get-ValueControl Search).SetValue('白塔的回信')
        Invoke-Control SubmitSearch
        [void](Wait-Control Title { param($Item) $Item.Current.Name -eq '白塔的回信' })
        Invoke-Control Book
        Invoke-Control OpenStudio
        $target = Get-ValueControl TargetText
        $original = '海的盡頭矗立著一座白塔。'
        $latest = '海的盡頭，矗立著一座白塔。'
        if ($Action -eq 'Write') {
            if ($target.Current.Value -cne $original) { throw 'Wrong original text.' }
            $target.SetValue($latest)
            Invoke-Control SaveEdit
            [void](Wait-Control UndoCorrection)
        }
        if ($target.Current.Value -cne $latest) { throw 'Revision did not survive.' }
        Invoke-Control ReadStudio
        $text = (Wait-Control ReaderSurface).GetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern)
        $range = $text.DocumentRange.FindText('一座白塔', $false, $false)
        if (!$range) { throw 'Missing translation in the reader.' }
        if ($Action -eq 'Write') {
            $range.Select()
            Invoke-Control BookmarkButton
            [void](Wait-Control ReaderNotice { param($Item) $Item.Current.Name -match '已加入書籤' })
        } else {
            Invoke-Control ReaderContents
            [void](Wait-Control ReaderChapter0)
            Invoke-Control BookmarkTab
            Invoke-Control ReaderMark0
            [void](Wait-Control ReaderSurface { $text.GetSelection()[0].GetText(-1) -ceq '一座白塔' })
        }
        Invoke-Control Return
        [void](Wait-Control TargetText)
        Write-Output "Verified revision and bookmark $latest"
    }
    if ($Action -eq 'Resume') {
        Invoke-Control StudioBack
        Invoke-Control Home
        (Get-ValueControl Search).SetValue('月光信差')
        Invoke-Control SubmitSearch
        [void](Wait-Control Title { param($Item) $Item.Current.Name -eq '月光信差' })
        Invoke-Control Book
        Invoke-Control OpenStudio
        [void](Wait-Control TargetText)
        if ((Wait-Control ToggleWork).Current.Name -match '開啟|顯示') { Invoke-Control ToggleWork }
        Invoke-Control Resume
        [void](Wait-Control PlanTitle { param($Item) $Item.Current.Name -match '依原設定續跑' })
        $scope = (Wait-Control PlanScope).Current.Name
        if ($scope -notmatch '從「月光信差」的初譯階段接續' -or $scope -notmatch '已存 3／4 段' -or
            $scope -notmatch '待補 1 段' -or $scope -notmatch '派送 1 次') { throw 'Wrong resume scope.' }
        Write-Output "Resume preview $scope"
        Invoke-Control Back
    }
    Write-Output "WPF $Action, PID=$($process.Id), version=$($process.MainModule.FileVersionInfo.ProductVersion)"
} catch {
    Write-Host "At $($_.ScriptStackTrace) $($_.Exception.Message)"
    throw
} finally {
    if (!$process.HasExited) {
        if ($script:main) { [void][IsolatedWindow]::PostMessageW($script:main, 16, 0, 0) }
        if (!$process.WaitForExit(12000)) {
            $process.Kill()
            throw 'Private synthetic window failed to close.'
        }
        if ($process.ExitCode) { throw "Shutdown failed ($($process.ExitCode))." }
    }
}
