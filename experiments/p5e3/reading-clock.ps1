[CmdletBinding()]
param(
    [ValidateRange(1,999999999)][int]$Session = 1,
    [ValidatePattern('^[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}$')][string]$Version = '0.43.0',
    [ValidateRange(0,999999999)][int]$ContinueFrom = 0,
    [switch]$SelfTest
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$phases = [ordered]@{
    idle='已停表'; read='自然閱讀'; active='主動查改'; wait='等待'; rest='休息'
    prep='讀前準備'; after='讀後補救'; manual='逐段人工'; task='指定操作'
}
$marks = [ordered]@{
    necessary='必要訂正'; preference='個人偏好'; cancel='取消'
    false_alarm='誤報'; forced='強制中斷'; blocked='受阻'
}
$folder = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..\local-validation\P5e-3\clock'))
$null = [IO.Directory]::CreateDirectory($folder)
$name = if ($SelfTest) { 'test-' + [guid]::NewGuid().ToString('N') } else { "$Session" }
$path = Join-Path $folder "$name.json"

function Read-Clock {
    $events = [Collections.ArrayList]::new()
    if ([IO.File]::Exists($path)) {
        $record = [IO.File]::ReadAllText($path) | ConvertFrom-Json
        if ($record.schema -ne 1 -or $record.session -ne $Session -or $record.version -ne $Version) {
            throw '場次或版本不符，請核對原場次，或改用另一個編號。'
        }
        foreach ($item in $record.events) {
            if (!$phases.Contains($item.phase) -or $item.ms -lt 0 -or
                (!$marks.Contains($item.action) -and $item.action -notin 'switch','stop','close','live','interrupted')) {
                throw '計時紀錄有誤，已停止載入。'
            }
            if ($item.action -eq 'live') { $item.action = 'interrupted' }
            $null = $events.Add($item)
        }
    }
    # Never bill the time between launches. Only count a monotonic clock within this process.
    return [pscustomobject]@{ events=$events; phase='idle'; start=0L; saved=0L }
}

function Save-Clock([long]$now) {
    $record = [ordered]@{schema=1; session=$Session; version=$Version; events=$state.events.ToArray()}
    $json = ConvertTo-Json -InputObject $record -Depth 4 -Compress
    [IO.File]::WriteAllText("$path.tmp", $json, [Text.UTF8Encoding]::new($false))
    if ([IO.File]::Exists($path)) {
        [IO.File]::Replace("$path.tmp", $path, "$path.bak")
    } else {
        [IO.File]::Move("$path.tmp", $path)
    }
    $state.saved = $now
}

function Set-Clock([string]$command, [long]$now) {
    $next = $state.phase
    if ($phases.Contains($command)) {
        if ($command -eq $state.phase) { return }
        $next = $command
        $action = if ($next -eq 'idle') { 'stop' } else { 'switch' }
    } elseif ($state.phase -eq 'idle') {
        return
    } elseif ($command -eq 'close') {
        $next = 'idle'
        $action = 'close'
    } elseif ($marks.Contains($command) -or $command -eq 'live') {
        $action = $command
    } else { throw '未知操作。' }

    $stamp = [DateTime]::UtcNow.ToString('o')
    if ($state.phase -eq 'idle') {
        $null = $state.events.Add([pscustomobject]@{at_utc=$stamp; phase='idle'; ms=0L; action=$action})
    } else {
        # The final live segment is replaced at each checkpoint, never accumulated twice.
        $last = $state.events[-1]
        $last.ms = $now - $state.start
        $last.at_utc = $stamp
        $last.action = $action
    }
    if ($action -ne 'live') {
        $state.phase = $next
        $state.start = $now
        if ($next -ne 'idle') {
            $null = $state.events.Add([pscustomobject]@{at_utc=$stamp; phase=$next; ms=0L; action='live'})
        }
    }
    Save-Clock $now
}

function Format-Clock([long]$ms) {
    $t = [TimeSpan]::FromMilliseconds($ms)
    return '{0:00}:{1:00}:{2:00}' -f [Math]::Floor($t.TotalHours), $t.Minutes, $t.Seconds
}

[xml]$layout = @'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        Title="閱讀計時" Background="#151A21" Foreground="#EDF3F7"
        FontFamily="Microsoft JhengHei UI" FontSize="14" Width="314"
        ResizeMode="CanMinimize" SizeToContent="Height" WindowStartupLocation="CenterScreen">
  <Window.Resources>
    <Style TargetType="Button">
      <Setter Property="Background" Value="#26313E"/>
      <Setter Property="Foreground" Value="#EDF3F7"/>
      <Setter Property="Margin" Value="3"/>
      <Setter Property="Padding" Value="4,8"/>
      <Setter Property="Template">
        <Setter.Value>
          <ControlTemplate TargetType="Button">
            <Border Name="Box" CornerRadius="5" Background="{TemplateBinding Background}"
                    Padding="{TemplateBinding Padding}" BorderThickness="1" BorderBrush="Transparent">
              <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
            </Border>
            <ControlTemplate.Triggers>
              <Trigger Property="IsMouseOver" Value="True"><Setter TargetName="Box" Property="BorderBrush" Value="#92DAD0"/></Trigger>
              <Trigger Property="IsPressed" Value="True"><Setter TargetName="Box" Property="Opacity" Value="0.65"/></Trigger>
              <Trigger Property="IsEnabled" Value="False"><Setter TargetName="Box" Property="Opacity" Value="0.48"/></Trigger>
            </ControlTemplate.Triggers>
          </ControlTemplate>
        </Setter.Value>
      </Setter>
    </Style>
  </Window.Resources>
  <StackPanel Margin="10">
    <DockPanel Margin="5,4,5,9">
      <TextBlock Name="Mode" VerticalAlignment="Center" Foreground="#95DCD2"/>
      <TextBlock Name="Time" FontFamily="Consolas" FontSize="29" TextAlignment="Right"/>
    </DockPanel>
    <UniformGrid Name="Modes" Columns="2"/>
    <Expander Header="記次" Foreground="#CDD8E5" Margin="3,8,3,5">
      <UniformGrid Name="Marks" Columns="3" Margin="0,4,0,0"/>
    </Expander>
    <Button Name="Stop" Content="停表" Tag="idle"/>
    <TextBlock Name="Status" Margin="4,5,4,0" FontSize="12" Foreground="#AABACC" TextWrapping="Wrap"/>
  </StackPanel>
</Window>
'@

function Update-ClockView {
    $now = $watch.ElapsedMilliseconds
    $mode = $state.phase
    $running = $mode -ne 'idle'
    $window.FindName('Mode').Text = $phases[$mode]
    $window.FindName('Stop').IsEnabled = $running
    $window.FindName('Marks').IsEnabled = $running
    $total = 0L
    $times = @{}
    $counts = @{}
    foreach ($item in $state.events) {
        $ms = if ($item.action -eq 'live') { $now - $state.start } else { $item.ms }
        $times[$item.phase] += [long]$ms
        $total += $ms
        $counts[$item.action] += 1
    }
    $display = if ($running) { $times[$mode] } else { $total }
    $window.FindName('Time').Text = Format-Clock $display
    foreach ($b in $window.FindName('Modes').Children) {
        $b.Background = if ($b.Tag -eq $mode) { '#19645E' } else { '#26313E' }
        $b.Content = $phases[$b.Tag] + "`n" + (Format-Clock $times[$b.Tag])
    }
    foreach ($b in $window.FindName('Marks').Children) {
        $b.Content = $marks[$b.Tag] + "`n" + [int]$counts[$b.Tag]
    }
    $label = if ($running) { '本類累計' } else { '全場累計（含等待、休息）' }
    $nameLabel = if ($ContinueFrom) { "第 $ContinueFrom 場續讀" } else { "場次 $Session" }
    $window.FindName('Status').Text = "$nameLabel　·　$label"
}

function Invoke-ClockCommand([string]$command) {
    try {
        Set-Clock $command $watch.ElapsedMilliseconds
        Update-ClockView
    } catch {
        $timer.Stop()
        foreach ($panel in 'Modes','Marks','Stop') { $window.FindName($panel).IsEnabled = $false }
        $window.Title = '計時已停止'
        $window.FindName('Status').Text = '無法繼續，請核對上次存檔後重開。'
        $window.FindName('Status').Foreground = '#FFB6A6'
    }
}

function Test-Clock {
    Set-Clock read 100
    Set-Clock read 110
    Set-Clock live 900
    Set-Clock active 1100
    Set-Clock cancel 1600
    Set-Clock wait 1850
    Set-Clock active 2850
    Set-Clock false_alarm 3100
    Set-Clock idle 3150
    Set-Clock forced 3200
    $state = Read-Clock
    if ($state.phase -ne 'idle' -or ($state.events.ms -join ',') -ne '0,1000,500,250,1000,250,50' -or
        ($state.events.action -join ',') -ne 'switch,switch,cancel,switch,switch,false_alarm,stop') {
        throw '分段或停表檢查失敗。'
    }
    Set-Clock manual 80000
    Set-Clock live 81000
    $state = Read-Clock
    if ($state.events[-1].action -ne 'interrupted' -or $state.events[-1].ms -ne 1000) { throw '接續檢查失敗。' }
    Set-Clock task 90000
    Set-Clock close 90100
    if ((Read-Clock).events[-1].ms -ne 100 -or (Format-Clock 90061000) -ne '25:01:01') { throw '關閉檢查失敗。' }
    'PASS reading-clock (synthetic, no UI)'
}

$lock = $null
try {
    $lock = [IO.FileStream]::new("$path.lock", [IO.FileMode]::OpenOrCreate,
        [IO.FileAccess]::ReadWrite, [IO.FileShare]::None, 1, [IO.FileOptions]::DeleteOnClose)
    $state = Read-Clock
    if ($SelfTest) { Test-Clock; return }
    if ([Threading.Thread]::CurrentThread.ApartmentState -ne 'STA') { throw '請以 -STA 啟動。' }
    Add-Type -AssemblyName PresentationFramework
    $window = [Windows.Markup.XamlReader]::Load([Xml.XmlNodeReader]::new($layout))
    $click = { param($sender,$eventArgs) Invoke-ClockCommand $sender.Tag }
    foreach ($key in $phases.Keys + $marks.Keys) {
        if ($key -eq 'idle') { continue }
        $panel = if ($phases.Contains($key)) { 'Modes' } else { 'Marks' }
        $button = [Windows.Controls.Button]::new()
        $button.Tag = $key
        $button.Add_Click($click)
        $null = $window.FindName($panel).Children.Add($button)
    }
    $window.FindName('Stop').Add_Click($click)
    $watch = [Diagnostics.Stopwatch]::StartNew()
    $timer = [Windows.Threading.DispatcherTimer]::new()
    $timer.Interval = [TimeSpan]::FromSeconds(1)
    $timer.Add_Tick({
        if ($state.phase -eq 'idle') { return }
        if ($watch.ElapsedMilliseconds - $state.saved -ge 10000) { Invoke-ClockCommand live }
        else { Update-ClockView }
    })
    $window.Add_Closing({
        if ($timer.IsEnabled) {
            $timer.Stop()
            Invoke-ClockCommand close
        }
    })
    Update-ClockView
    $timer.Start()
    $null = $window.ShowDialog()
} finally {
    if ($null -ne $lock) { $lock.Dispose() }
    if ($SelfTest) {
        foreach ($file in $path,"$path.tmp","$path.bak") { [IO.File]::Delete($file) }
    }
}
