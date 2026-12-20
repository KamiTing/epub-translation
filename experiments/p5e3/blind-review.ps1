[CmdletBinding()]
param(
    [string]$Packet,
    [ValidateRange(1,999999999)][int]$Session = 1,
    [switch]$Resume,
    [switch]$SelfTest
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$base = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
$root = Join-Path $base 'local-validation\P5e-3'
$utf8 = [Text.UTF8Encoding]::new($false, $true)
$labels = @{unread='尚未評讀'; pending='待判'; clear='無問題'; issues='有問題'}
$grades = @('未判','S','A','B','C')

function Assert-Local([string]$file) {
    if (!$file.StartsWith("$root\", [StringComparison]::OrdinalIgnoreCase) -or
        $file.Substring($root.Length).Contains(':')) { throw '請使用本機驗收目錄。' }
    $current = $base
    foreach ($part in $file.Substring($base.Length+1).Split('\')) {
        $current = Join-Path $current $part
        if (Test-Path -LiteralPath $current) {
            $item = Get-Item -LiteralPath $current -Force
            if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or $item.LinkType) {
                throw '資料和紀錄均不可使用連結。'
            }
        }
    }
}

function Read-Json([byte[]]$bytes) {
    # Wrap the payload so both Windows PowerShell and pwsh preserve singleton arrays.
    $options = @{}
    if ((Get-Command ConvertFrom-Json).Parameters.ContainsKey('DateKind')) { $options.DateKind = 'String' }
    try {
        $value = ConvertFrom-Json -InputObject ('{"data":' + $utf8.GetString($bytes) + '}') @options
        return ,$value.data
    } catch { throw '無法解析本機 JSON。' }
}

function Read-Packet([string]$file) {
    Assert-Local $file
    $bytes = [IO.File]::ReadAllBytes($file)
    $pairs = Read-Json $bytes
    if ($pairs -isnot [array] -or !$pairs.Count) { throw '盲查資料沒有可評讀的段落。' }
    $seen = @{}
    foreach ($pair in $pairs) {
        if (@($pair.PSObject.Properties.Name).Count -ne 3 -or $pair.id -isnot [string] -or
            $pair.id -cnotmatch '\A[0-9a-f]{16}\z' -or $seen.ContainsKey($pair.id) -or
            $pair.source -isnot [string] -or $pair.target -isnot [string]) { throw '盲查資料格式不符。' }
        $seen[$pair.id] = $true
    }
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $digest = [BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-','').ToLowerInvariant() }
    finally { $sha.Dispose() }
    return [pscustomobject]@{pairs=$pairs; hash=$digest}
}

function Save-Review($data, [switch]$New, [switch]$Export) {
    $target = $work
    if ($Export) {
        $target = Join-Path $out "${stem}-$([guid]::NewGuid().ToString('N')).json"
        $data = $data | Select-Object schema,session,packet_sha256,results
    }
    Assert-Local $target
    $tmp = Join-Path $out "$([guid]::NewGuid().ToString('N')).tmp"
    $json = ConvertTo-Json -InputObject $data -Depth 7 -Compress
    try {
        [IO.File]::WriteAllText($tmp, $json, $utf8)
        if ($Export -or $New) { [IO.File]::Move($tmp, $target) }
        else { [IO.File]::Replace($tmp, $target, [NullString]::Value) }
    } finally { [IO.File]::Delete($tmp) }
    if ($Export) { return [IO.Path]::GetFileName($target) }
}

function Open-Review([bool]$continueSession) {
    Assert-Local $work
    if (!$continueSession) {
        if ([IO.File]::Exists($work)) { throw '場次已使用。請換新編號，接續本人原場次才加 -Resume。' }
        $rows = @(foreach ($p in $bundle.pairs) {
            [pscustomobject]@{id=$p.id; status='unread'; issues=@()}
        })
        $data = [pscustomobject]@{schema=1; session=$Session; packet_sha256=$bundle.hash; index=0; results=$rows}
        Save-Review $data -New
        return $data
    }
    $data = Read-Json ([IO.File]::ReadAllBytes($work))
    if ($data.schema -ne 1 -or $data.session -ne $Session -or $data.packet_sha256 -cne $bundle.hash -or
        $data.results.Count -ne $bundle.pairs.Count -or $data.index -lt 0 -or $data.index -ge $data.results.Count) {
        throw '場次或盲查資料不符，未接續。'
    }
    for ($i=0; $i -lt $data.results.Count; $i++) {
        $row = $data.results[$i]
        if ($row.id -cne $bundle.pairs[$i].id -or !$labels.ContainsKey($row.status) -or
            $row.issues -isnot [array] -or ($row.status -in 'unread','clear' -and $row.issues.Count) -or
            ($row.status -eq 'issues' -and !$row.issues.Count)) { throw '段落判定紀錄不符。' }
        foreach ($note in $row.issues) {
            if ($note.grade -cnotin $grades -or ($note.grade -eq '未判' -and $row.status -ne 'pending') -or
                !$note.quote.Trim() -or !$note.reason.Trim()) { throw '問題紀錄不符。' }
        }
    }
    return $data
}

function Set-Review([string]$command, [string]$grade='', [string]$quote='', [string]$reason='', [int]$selected=-1) {
    $i = $review.index
    $old = $review.results[$i]
    $row = [pscustomobject]@{id=$old.id; status=$old.status; issues=$old.issues}
    switch ($command) {
        'Prev' { if ($i -gt 0) { $review.index-- } }
        'Next' { if ($i+1 -lt $review.results.Count) { $review.index++ } }
        'Clear' {
            if ($row.issues.Count -and '未判' -in $row.issues.grade) { throw '仍有未判問題。' }
            $row.status = if ($row.issues.Count) { 'issues' } else { 'clear' }
        }
        'Pending' { $row.status = 'pending' }
        'Remove' {
            if ($selected -lt 0 -or $selected -ge $row.issues.Count) { throw '請選擇一筆。' }
            $row.issues = @(for ($j=0; $j -lt $row.issues.Count; $j++) {
                if ($j -ne $selected) { $row.issues[$j] }
            })
            $row.status = if (!$row.issues.Count -or '未判' -in $row.issues.grade) { 'pending' } else { 'issues' }
        }
        'Add' {
            $quote = $quote.Trim().Replace("`r`n","`n")
            $pair = $bundle.pairs[$i]
            if (!$quote -or !$reason.Trim() -or $grade -cnotin $grades -or
                !($pair.source.Replace("`r`n","`n").Contains($quote) -or $pair.target.Replace("`r`n","`n").Contains($quote))) {
                throw '請填入本段原文或選稿中連續的摘句，以及簡要理由。'
            }
            $row.issues += [pscustomobject]@{grade=$grade; quote=$quote; reason=$reason.Trim()}
            $row.status = if ('未判' -in $row.issues.grade) { 'pending' } else { 'issues' }
        }
        default { throw '未知操作。' }
    }
    $review.results[$i] = $row
    try { Save-Review $review }
    catch {
        $review.results[$i] = $old
        $review.index = $i
        throw '儲存失敗，請檢查本機目錄。'
    }
}

[xml]$layout = @'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        Title="獨立評讀" Background="#131922" Foreground="#E5ECF5" FontSize="15"
        FontFamily="Microsoft JhengHei UI" Width="1000" Height="710" MinWidth="780" MinHeight="540"
        WindowStartupLocation="CenterScreen">
  <Window.Resources>
    <Style TargetType="Button">
      <Setter Property="Foreground" Value="#F1F5FA"/><Setter Property="Background" Value="#2B394D"/>
      <Setter Property="Padding" Value="11,6"/><Setter Property="Margin" Value="3"/>
      <Setter Property="Template"><Setter.Value>
        <ControlTemplate TargetType="Button">
          <Border Name="Frame" CornerRadius="5" Padding="{TemplateBinding Padding}" Background="{TemplateBinding Background}" BorderThickness="1" BorderBrush="Transparent">
            <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
          </Border>
          <ControlTemplate.Triggers>
            <Trigger Property="IsMouseOver" Value="True"><Setter TargetName="Frame" Property="BorderBrush" Value="#84E1D4"/></Trigger>
            <Trigger Property="IsEnabled" Value="False"><Setter TargetName="Frame" Property="Opacity" Value=".45"/></Trigger>
          </ControlTemplate.Triggers>
        </ControlTemplate>
      </Setter.Value></Setter>
    </Style>
    <Style TargetType="TextBox">
      <Setter Property="TextWrapping" Value="Wrap"/><Setter Property="VerticalScrollBarVisibility" Value="Auto"/>
      <Setter Property="Background" Value="#1F2937"/><Setter Property="Foreground" Value="#F0F4FA"/>
      <Setter Property="BorderBrush" Value="#3B4C61"/><Setter Property="Padding" Value="9"/>
      <Setter Property="Margin" Value="3"/><Setter Property="AcceptsReturn" Value="True"/>
    </Style>
  </Window.Resources>
  <DockPanel Margin="15">
    <DockPanel DockPanel.Dock="Top">
      <Button Name="Export" DockPanel.Dock="Right" Content="匯出判定"/>
      <Button Name="Larger" DockPanel.Dock="Right" Content="字＋"/>
      <Button Name="Smaller" DockPanel.Dock="Right" Content="字－"/>
      <Button Name="Prev" Content="上一段"/><Button Name="Next" Content="下一段"/>
      <TextBlock Name="Position" Margin="12,0" VerticalAlignment="Center" Foreground="#98E1D2"/>
    </DockPanel>
    <TextBlock Name="Notice" DockPanel.Dock="Bottom" Margin="4,7,4,0" Foreground="#F4D798" TextWrapping="Wrap"/>
    <DockPanel DockPanel.Dock="Bottom" Margin="0,4,0,0">
      <Button Name="Clear" Content="本段無問題"/><Button Name="Pending" Content="本段待判"/>
      <Button Name="Add" DockPanel.Dock="Right" Background="#15675F" Content="存入問題"/>
      <Button Name="Discard" DockPanel.Dock="Right" Content="清空輸入"/>
      <Button Name="Remove" DockPanel.Dock="Right" Content="移除所選"/>
      <TextBlock/>
    </DockPanel>
    <ListBox Name="Notes" DockPanel.Dock="Bottom" Height="86" Margin="3" Background="#182330" Foreground="#E8EDF5" BorderBrush="#3B4C61" ScrollViewer.HorizontalScrollBarVisibility="Disabled"/>
    <Grid DockPanel.Dock="Bottom" Height="102">
      <Grid.ColumnDefinitions><ColumnDefinition Width="94"/><ColumnDefinition Width="2*"/><ColumnDefinition Width="3*"/></Grid.ColumnDefinitions>
      <StackPanel><TextBlock Text="分級" Margin="4,5"/><ComboBox Name="Grade" Padding="7" Margin="3"/></StackPanel>
      <DockPanel Grid.Column="1"><TextBlock DockPanel.Dock="Top" Text="摘句" Margin="4,5"/><TextBox Name="Quote"/></DockPanel>
      <DockPanel Grid.Column="2"><TextBlock DockPanel.Dock="Top" Text="簡要理由" Margin="4,5"/><TextBox Name="Reason"/></DockPanel>
    </Grid>
    <UniformGrid Columns="2">
      <DockPanel><Button DockPanel.Dock="Top" Name="FromSource" Content="原文　·　摘錄選取文字"/>
        <TextBox Name="Source" IsReadOnly="True" IsUndoEnabled="False" FontSize="20"/></DockPanel>
      <DockPanel><Button DockPanel.Dock="Top" Name="FromTarget" Content="當時選稿　·　摘錄選取文字"/>
        <TextBox Name="Target" IsReadOnly="True" IsUndoEnabled="False" FontSize="20"/></DockPanel>
    </UniformGrid>
  </DockPanel>
</Window>
'@

function Refresh-Page([bool]$move) {
    $i = $review.index
    $row = $review.results[$i]
    if ($move) {
        $ui.Source.Text = $bundle.pairs[$i].source
        $ui.Target.Text = $bundle.pairs[$i].target
        $ui.Source.ScrollToHome()
        $ui.Target.ScrollToHome()
    }
    $ui.Prev.IsEnabled = $i -gt 0
    $ui.Next.IsEnabled = $i+1 -lt $review.results.Count
    $ui.Clear.Content = if ($row.issues.Count) { '確認現有問題' } else { '本段無問題' }
    $ui.Clear.IsEnabled = !$row.issues.Count -or '未判' -notin $row.issues.grade
    $ui.Position.Text = "第 $($i+1) / $($review.results.Count) 段　$($labels[$row.status])　$($row.issues.Count) 筆"
    $ui.Notes.Items.Clear()
    foreach ($n in $row.issues) {
        $line = [Windows.Controls.TextBlock]::new()
        $line.TextWrapping = 'Wrap'
        $line.Text = "〔$($n.grade)〕$($n.quote)　／　$($n.reason)"
        $null = $ui.Notes.Items.Add($line)
    }
}

function Has-Draft {
    return ($ui.Quote.Text.Length -or $ui.Reason.Text.Length -or $ui.Grade.SelectedIndex -gt 0)
}

function Invoke-Review([string]$command) {
    $ui.Notice.Text = ''
    if ($command -in 'Smaller','Larger') {
        $step = if ($command -eq 'Larger') { 2 } else { -2 }
        $ui.Source.FontSize = [Math]::Max(14.0, [Math]::Min(40.0, $ui.Source.FontSize+$step))
        $ui.Target.FontSize = $ui.Source.FontSize
        return
    }
    if ($command -in 'FromSource','FromTarget') {
        $excerpt = $ui[$command.Substring(4)].SelectedText
        if ($excerpt) { $ui.Quote.Text = $excerpt } else { $ui.Notice.Text = '請先在該欄選取文字。' }
        return
    }
    if ($command -notin 'Add','Discard' -and (Has-Draft)) {
        $ui.Notice.Text = '尚有未存的問題，請先存入或清空輸入。'
        return
    }
    if ($command -eq 'Export') {
        $file = Save-Review $review -Export
        $ui.Notice.Text = "已另存 reviews\$file（含尚未評讀及待判）"
        return
    }
    if ($command -ne 'Discard') {
        Set-Review $command $ui.Grade.SelectedItem $ui.Quote.Text $ui.Reason.Text $ui.Notes.SelectedIndex
        Refresh-Page ($command -in 'Prev','Next')
        $ui.Notice.Text = '已儲存在本機。'
    }
    $ui.Quote.Clear()
    $ui.Reason.Clear()
    $ui.Grade.SelectedIndex = 0
}

function Show-Review {
    Add-Type -AssemblyName PresentationFramework
    $window = [Windows.Markup.XamlReader]::Load([Xml.XmlNodeReader]::new($layout))
    $ui = @{}
    foreach ($node in $layout.SelectNodes('//*[@Name]')) {
        $control = $window.FindName($node.Name)
        if (!$control) { continue }
        $ui[$node.Name] = $control
        if ($control -is [Windows.Controls.Button]) {
            $control.Add_Click({
                param($sender,$eventArgs)
                try { Invoke-Review $sender.Name }
                catch { $ui.Notice.Text = $_.Exception.Message }
            })
        }
    }
    $ui.Grade.ItemsSource = $grades
    $ui.Grade.SelectedIndex = 0
    $window.Add_Closing({
        param($sender,$eventArgs)
        if (Has-Draft) {
            $eventArgs.Cancel = $true
            $ui.Notice.Text = '尚有未存的問題，請先存入或清空輸入，再關閉。'
        }
    })
    Refresh-Page $true
    $ui.Notice.Text = "場次 $Session　·　只在本機保存"
    $null = $window.ShowDialog()
}

function Test-Review {
    $review = Open-Review $false
    Set-Review Add A '紅' '顏色不符'
    Set-Review Add 未判 '青' '需核對語境'
    Set-Review Next
    Set-Review Clear
    Set-Review Next
    Set-Review Pending
    $check = Open-Review $true
    if ($check.index -ne 2 -or $check.results[0].issues.Count -ne 2 -or
        ($check.results.status -join ',') -ne 'pending,clear,pending,unread') { throw '存讀檢查失敗。' }
    Set-Review Prev
    Set-Review Prev
    Set-Review Remove -selected 1
    $file = Join-Path $out (Save-Review $review -Export)
    try {
        $result = Read-Json ([IO.File]::ReadAllBytes($file))
        if ($result.results[0].status -ne 'issues' -or $result.results[0].issues[0].grade -ne 'A' -or
            ($result.PSObject.Properties.Name -join ',') -ne 'schema,session,packet_sha256,results') {
            throw '匯出檢查失敗。'
        }
    } finally { [IO.File]::Delete($file) }
    $bundle.hash = 'changed'
    $rejected = 0
    try { $null = Open-Review $true } catch { $rejected++ }
    try { $null = Open-Review $false } catch { $rejected++ }
    if ($rejected -ne 2) { throw '封包或場次檢查失敗。' }
    'PASS blind-review (synthetic, no UI)'
}

$lock = $null
$stem = "$Session"
try {
    if ($SelfTest) {
        $out = Join-Path $root "test-review-$([guid]::NewGuid().ToString('N'))"
        Assert-Local $out
        $null = [IO.Directory]::CreateDirectory($out)
        $inputFile = Join-Path $out 'blind.json'
        $example = @(1..4 | ForEach-Object { @{id=('{0:x16}' -f $_); source='青い傘'; target='紅傘'} })
        [IO.File]::WriteAllText($inputFile, (ConvertTo-Json -InputObject $example), $utf8)
    } else {
        if ([Threading.Thread]::CurrentThread.ApartmentState -ne 'STA') { throw '請以 -STA 啟動。' }
        if (!$Packet) { throw '請指定 -Packet 盲查資料夾。' }
        $inputFile = [IO.Path]::GetFullPath([IO.Path]::Combine($PWD.ProviderPath,$Packet,'blind.json'))
        $out = Join-Path $root 'reviews'
    }
    $bundle = Read-Packet $inputFile
    Assert-Local $out
    $null = [IO.Directory]::CreateDirectory($out)
    $work = Join-Path $out "$stem.json"
    Assert-Local "$work.lock"
    $lock = [IO.FileStream]::new("$work.lock", [IO.FileMode]::CreateNew,
        [IO.FileAccess]::ReadWrite, [IO.FileShare]::None, 1, [IO.FileOptions]::DeleteOnClose)
    if ($SelfTest) { Test-Review; return }
    $review = Open-Review $Resume.IsPresent
    Show-Review
} finally {
    if ($null -ne $lock) { $lock.Dispose() }
    if ($SelfTest -and $null -ne $lock) {
        [IO.File]::Delete($inputFile)
        [IO.File]::Delete($work)
        [IO.Directory]::Delete($out, $false)
    }
}
