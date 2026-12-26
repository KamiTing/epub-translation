using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;

namespace Workshop.Desktop;

internal sealed partial class IssueWindow : Window
{
    private sealed record Pin(string Id, string Basis, string? DecisionVersion, string Revision);
    private sealed record Part(string Id, int Order, string Source, string? Target);
    private sealed record History(string Action, double Created, string Note, string Id, string Basis);
    private sealed record Detail(Pin Pin, int Chapter, string ChapterId, string? TreeRevision, string? Unit,
        string? Selected, int Version, int DraftVersion, string Title, string State, string Reason, string Evidence,
        string? Subject, string? Candidate, string[] Counter, bool SourceStale, History[] History, Part[] Parts,
        string[] Actions, string? Blocked);
    private sealed record Batch(string Stage, bool Sealed, int Saved, int Remaining);
    private sealed record Citation(string Id, string Unit, string Quote);
    private sealed record Row(string Title, string Subtitle, JsonElement Data)
    {
        public override string ToString() => Title + "　" + Subtitle;
    }

    private static readonly JsonSerializerOptions Json = new() { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
    private readonly CancellationTokenSource lifetime = new();
    private readonly Dictionary<string,string> notes = new();
    private readonly CoreHost host;
    private readonly ChapterLabels labels;
    private readonly ModelSettings? profiles;
    private readonly string book;
    private readonly string? initialUnit;
    private readonly int chapter;
    private string filter;
    private int offset, serial;
    private bool writing;
    private Detail? current;
    private Button? deciding;
    private string view => filter is "archive" or "graphs" ? filter : "issues";
    private int limit => filter == "graphs" ? 1 : 50;
    internal bool Changed { get; private set; }
    internal bool Sent { get; private set; }
    internal bool RepairRequested { get; private set; }
    internal (int Chapter,string? Paragraph,string? Unit)? Destination { get; private set; }

    internal IssueWindow(CoreHost host, string book, int chapter, string? unit, ModelSettings? profiles,
        string filter, ChapterLabels labels)
    {
        this.host = host;
        this.labels = labels;
        this.book = book;
        this.chapter = chapter;
        this.profiles = profiles;
        this.filter = filter;
        initialUnit = unit;
        InitializeComponent();
        MaxHeight = Math.Max(MinHeight,SystemParameters.WorkArea.Height-12);
        MaxWidth = Math.Max(MinWidth,SystemParameters.WorkArea.Width-12);
        Closing += (_, e) => e.Cancel = writing;
        Closed += (_, _) => { serial++; lifetime.Cancel(); lifetime.Dispose(); };
    }

    private Brush ColorOf(string key) => (Brush)FindResource(key);
    private static string Date(double created) => DateTimeOffset.FromUnixTimeSeconds((long)created)
        .ToLocalTime().ToString("yyyy/MM/dd HH:mm");
    private static string State(string? code) => code switch
    {
        "stale" => "版本已變更，請重新確認", "resolved" => "已處理", "dismissed" => "已確認不適用",
        "warning" => "機器保留疑點", "approved" => "當時通過", "rejected" => "未通過",
        "uncertain" => "仍待確認", "open" => "待人工驗證", _ => "尚無判定"
    };
    private static string Decision(string? code) => code switch
    {
        "adopt" => "採用候選", "confirm" => "人工確認", "resolve" => "已處理", "dismiss" => "確認不適用",
        "reopen" => "重新開啟", "reject" => "駁回", "hold" => "保留待判", "release" => "解除保留", _ => "判定紀錄"
    };

    private async Task<JsonElement> ReadAsync(string name, int number, object body)
    {
        var value = await host.CallAsync("POST",$"/books/{book}/native-review",body,lifetime.Token);
        if (value.GetProperty("book").GetString() != book || value.GetProperty("chapter").GetInt32() != number ||
            value.GetProperty("view").GetString() != name) throw new JsonException();
        return value;
    }

    private async void Load(object sender, RoutedEventArgs e) => await PageAsync(0,initialUnit);
    private async void Refresh(object sender, RoutedEventArgs e) => await PageAsync(offset,current?.Unit);
    private async void MovePage(object sender, RoutedEventArgs e) => await PageAsync(offset + (sender == Next ? limit : -limit));
    private async void ChangeScope(object sender, RoutedEventArgs e) => await PageAsync(0);
    private async void Filter(object sender, RoutedEventArgs e)
    {
        filter = (string)((Button)sender).Tag;
        await PageAsync(0);
    }

    private async Task PageAsync(int position, string? focus = null, string message = "")
    {
        int request = ++serial;
        Body.IsEnabled = IssueReload.IsEnabled = Tabs.IsEnabled = WholeBook.IsEnabled = false;
        Previous.IsEnabled = Next.IsEnabled = false;
        IssueStatus.Text = "正在載入紀錄…";
        bool all = WholeBook.IsChecked == true;
        if (view == "archive" || view == "issues" && all)
        {
            Heading.Text = view == "archive" ? "全書判定歷史" : "全書　／　逐項疑點";
            Heading.ClearValue(AutomationProperties.NameProperty);
            Heading.ToolTip = null;
            HeadingDetail.Text = "";
        }
        else ChapterHeading.Set(Heading, HeadingDetail, labels, chapter,
            view == "graphs" ? "人物分批與反證" : "逐項疑點");
        foreach (Button tab in Tabs.Children)
        {
            bool selected = filter == (string)tab.Tag;
            tab.Foreground = ColorOf(selected ? "Mint" : "Muted");
            tab.Background = ColorOf(selected ? "Panel" : "Canvas");
        }
        try
        {
            object body = view == "issues" ? new { view, chapter, offset=position, state=filter, wholeBook=all }
                                            : new { view, chapter, offset=position };
            var page = await ReadAsync(view,chapter,body);
            if (request != serial) return;
            var total = page.GetProperty("total").GetInt32();
            var rows = page.GetProperty("items").EnumerateArray().Select(MakeRow).ToArray();
            offset = position;
            IssueQueue.ItemsSource = rows;
            Body.IsEnabled = true;
            Previous.IsEnabled = position > 0;
            Next.IsEnabled = position + limit < total;
            IssueStatus.Text = message + (rows.Length == 0 ? "此範圍沒有符合的紀錄。" :
                filter == "graphs" ? $"第 {position+1}／{total} 次　·　{Date(page.GetProperty("created").GetDouble())}　·　僅供查閱"
                : $"第 {position+1}～{position+rows.Length} 項，共 {total} 項");
            if (rows.Length == 0) return;
            if (filter == "graphs") batches = page.GetProperty("batches").Deserialize<Batch[]>(Json)!;
            IssueQueue.SelectedItem = focus != null && view == "issues"
                ? rows.FirstOrDefault(i => i.Data.GetProperty("unit").GetString() == focus) ?? rows[0] : rows[0];
            IssueQueue.ScrollIntoView(IssueQueue.SelectedItem);
        }
        catch (Exception ex)
        {
            IssueStatus.Text = message + (ex is InvalidOperationException ? ex.Message : "讀取失敗，請重新載入。");
        }
        finally
        {
            WholeBook.IsEnabled = view == "issues";
            Tabs.IsEnabled = IssueReload.IsEnabled = true;
        }
    }

    private Row MakeRow(JsonElement item)
    {
        if (view == "graphs") return new(item.GetProperty("label").GetString()!,
            State(item.GetProperty("verdict").GetString()) +
            (item.GetProperty("counter").GetArrayLength() > 0 ? "　·　有反證" : ""),item);
        var location = item.GetProperty("chapter");
        string place = location.ValueKind == JsonValueKind.Number ? labels.Get(location.GetInt32()) + "　" : "";
        if (view == "archive") return new(place + item.GetProperty("title").GetString(),
            Date(item.GetProperty("created").GetDouble()) + "　" + Decision(item.GetProperty("action").GetString()),item);
        return new(place + State(item.GetProperty("state").GetString()),
            item.GetProperty("title").GetString() + "　" + item.GetProperty("reason").GetString(),item);
    }

    private Batch[] batches = [];

    private async void SelectItem(object sender, SelectionChangedEventArgs e)
    {
        int request = ++serial;
        if (current != null) notes[current.Pin.Revision] = IssueNote.Text;
        current = null;
        Actions.Visibility = Visibility.Collapsed;
        Lines.Children.Clear();
        Reader.ScrollToTop();
        if (IssueQueue.SelectedItem is not Row row) return;
        try
        {
            if (view == "graphs") { ShowGraph(row); return; }
            if (view == "archive")
            {
                Line(row.Title,"Mint",true);
                Line(row.Subtitle + (row.Data.GetProperty("still_valid").GetBoolean() ? "　·　仍適用" : "　·　歷史紀錄，需重新確認"),"Gold");
                Line(row.Data.GetProperty("note").GetString() is { Length: >0 } note ? note : "未填備註");
                Line($"判定 {row.Data.GetProperty("id")}\n依據 {row.Data.GetProperty("basis")}","Muted");
                return;
            }
            var issue = row.Data.GetProperty("pin").Deserialize<Pin>(Json)!;
            var number = row.Data.GetProperty("chapter").GetInt32();
            var result = await ReadAsync("detail", number, new { chapter=number, view="detail", issue });
            if (request != serial) return;
            var detail = result.Deserialize<Detail>(Json);
            if (detail == null || detail.Pin != issue || detail.Unit != row.Data.GetProperty("unit").GetString())
                throw new JsonException();
            ShowItem(detail);
        }
        catch (Exception ex)
        {
            if (request == serial) Line(ex is InvalidOperationException ? ex.Message : "無法讀取此項，請重新載入。","Gold");
        }
    }

    private void Line(string text, string brush = "Ink", bool title = false, string? id = null)
    {
        var line = new TextBlock { Text=text, TextWrapping=TextWrapping.Wrap, Foreground=ColorOf(brush),
            FontSize=title ? 17 : 15, FontWeight=title ? FontWeights.SemiBold : FontWeights.Normal,
            Margin=new Thickness(0,title ? 10 : 3,0,4) };
        if (id != null) AutomationProperties.SetAutomationId(line,id);
        Lines.Children.Add(line);
    }

    private void ShowGraph(Row row)
    {
        Line($"分批紀錄　·　已保存 {batches.Count(b => b.Sealed)} 批","Mint",true,"GraphCount");
        int index = 0;
        foreach (var batch in batches)
            Line($"第 {++index} 批　{(batch.Stage == "audit" ? "審核" : "複查")}　" +
                (batch.Sealed ? $"已存 {batch.Saved} 項　剩餘 {batch.Remaining} 項" : "未收到完整判定"),"Muted");
        Line(row.Title,"Mint",true);
        Line(row.Subtitle + "　" + row.Data.GetProperty("reason").GetString());
        foreach (string side in new[] { "support", "counter" })
        {
            var quotes = row.Data.GetProperty(side).Deserialize<Citation[]>(Json)!;
            Line(side == "support" ? "支持引文" : "反證",side == "support" ? "Mint" : "Gold",true);
            if (quotes.Length == 0) Line("此項未附引文。","Muted");
            foreach (var q in quotes)
                Line($"{q.Id}　{q.Quote}","Ink",false,$"Graph_{side}_{q.Id}");
        }
    }

    private void ShowItem(Detail d)
    {
        Line($"{d.Title}　·　{State(d.State)}","Mint",true,"IssueTitle");
        if (d.Subject != null) Line(d.Subject,"Gold",true);
        Line(d.Reason,"Ink",false,"IssueReason");
        if (d.Evidence.Length > 0) Line($"原證　{d.Evidence}","Muted");
        foreach (var quote in d.Counter) Line("反證　" + quote,"Gold");
        if (d.SourceStale) Line("當次依據已變更，請重新核對現稿。","Gold");
        if (d.Blocked != null) Line(d.Blocked,"Gold");
        Line($"本項判定紀錄　·　{d.History.Length} 筆","Mint",true);
        foreach (var h in d.History)
        {
            Line($"{Date(h.Created)}　{Decision(h.Action)}　{h.Note}");
            Line($"判定 {h.Id}","Muted");
        }
        foreach (var part in d.Parts)
        {
            Line($"{labels.Get(d.Chapter)}　第 {part.Order} 段　·　" +
                (d.Selected == null ? "尚無選稿" : $"第 {d.Version} 版"),"Mint",true);
            Line(part.Source,"Muted");
            if (part.Target != null) Line(part.Target);
            var panel = new WrapPanel();
            var go = new Button { Content="開啟原文與工作稿" };
            go.Click += (_,_) => { Destination = (d.Chapter,part.Id,d.Unit); Close(); };
            AutomationProperties.SetAutomationId(go,$"IssueGo{part.Order}");
            panel.Children.Add(go);
            if (d.Actions.Contains("repair") && profiles != null && part.Target != null)
            {
                var button = new Button { Content="只修選定文字", Foreground=ColorOf("Mint") };
                button.Click += (_,_) => BeginRepair(part);
                AutomationProperties.SetAutomationId(button,$"IssueRepair{part.Order}");
                panel.Children.Add(button);
            }
            Lines.Children.Add(panel);
        }
        if (d.Candidate != null)
        {
            Line(d.Actions.Contains("adopt") ? "本項修正候選" : "當次候選，僅供比較","Gold",true);
            Line(d.Candidate);
        }
        Line($"疑點 {d.Pin.Id}\n依據 {d.Pin.Basis}\n判定版本 {d.Pin.DecisionVersion ?? "尚無"}","Muted");
        current = d;
        IssueNote.Text = notes.GetValueOrDefault(d.Pin.Revision,"");
        foreach (Button button in Choices.Children)
            button.Visibility = d.Actions.Contains((string)button.Tag) ? Visibility.Visible : Visibility.Collapsed;
        Actions.Visibility = d.Actions.Any(a => a != "repair") ? Visibility.Visible : Visibility.Collapsed;
    }

    private void Decide(object sender, RoutedEventArgs e)
    {
        if (writing || current is not { } d || sender is not Button button || !d.Actions.Contains((string)button.Tag)) return;
        string impact = (string)button.Tag switch
        {
            "confirm" => "仍有效的判定可供後續流程參考。這次不會統一改名或修改現稿。",
            "adopt" => "此項候選將取代整個區塊的選稿並鎖定。其他判定可能因版本變更而失效。",
            "reopen" => "只將這則疑點重新列為待驗證。",
            _ => "保留現稿，其他疑點仍各自待判。"
        };
        deciding = button;
        Impact.Text = $"{labels.Get(d.Chapter)}　{d.Title}\n{d.Subject} {d.Reason}\n\n{button.Content}\n{impact}不會將整段定案。";
        Main.IsEnabled = false;
        Confirmation.Visibility = Visibility.Visible;
        IssueCancel.Focus();
    }

    private async void Commit(object sender, RoutedEventArgs e)
    {
        if (writing || current is not { } d || deciding == null) return;
        string decision = (string)deciding.Tag;
        string commandId = Guid.NewGuid().ToString("N");
        writing = Changed = true;
        deciding = null;
        Confirmation.Visibility = Visibility.Collapsed;
        IssueStatus.Text = "正在儲存這一項的判定…";
        bool saved = false;
        try
        {
            try
            {
                var response = await host.CallAsync("POST",$"/books/{book}/native-review", new
                {
                    d.Chapter, action="issue", issue=d.Pin, decision, note=IssueNote.Text.Trim(), commandId
                },lifetime.Token);
                if (!Matches(response)) throw new JsonException();
            }
            catch (Exception ex) when (ex is not CoreRefusal)
            {
                // A lost write reply can only be reconciled with its original receipt.
                var response = await host.CallAsync("POST",$"/desktop/v1/books/{book}/receipt",
                    new { apiVersion=1,commandId },lifetime.Token);
                if (response.GetProperty("book_id").GetString() != book || !Matches(response.GetProperty("data"))) throw;
            }
            saved = true;
            IssueNote.Clear();
            await PageAsync(offset,d.Unit,"已儲存單項判定，未將區塊定案。　");
        }
        catch (Exception ex)
        {
            IssueStatus.Text = (ex is CoreRefusal ? ex.Message : "尚未確認寫入結果。") + " 請重新載入並核對判定紀錄。";
        }
        finally
        {
            if (!saved) Body.IsEnabled = false;
            writing = false;
            Main.IsEnabled = true;
        }

        bool Matches(JsonElement r) => r.GetProperty("state").GetString() == "saved" &&
            r.GetProperty("saved").GetBoolean() && r.GetProperty("command_id").GetString() == commandId &&
            r.GetProperty("action").GetString() == "issue" && r.GetProperty("decision").GetString() == decision &&
            r.GetProperty("issue").Deserialize<Pin>(Json) == d.Pin && !r.GetProperty("whole_unit_finalized").GetBoolean();
    }

    private void Cancel(object sender, RoutedEventArgs e)
    {
        Main.IsEnabled = true;
        Confirmation.Visibility = Repair.Visibility = Visibility.Collapsed;
        if (deciding != null) deciding.Focus();
        else IssueQueue.Focus();
        deciding = null;
    }

    private void Keys(object sender, KeyEventArgs e)
    {
        if (writing || e.Key != Key.Escape) return;
        e.Handled = true;
        if (deciding != null || Repair.IsVisible) Cancel(sender,e);
        else Close();
    }

    private void Leave(object sender, RoutedEventArgs e) => Close();
}
