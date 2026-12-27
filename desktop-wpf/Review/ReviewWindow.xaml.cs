using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Globalization;
using System.Linq;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Documents;
using System.Windows.Input;
using System.Windows.Media;

namespace Workshop.Desktop;

internal sealed partial class ReviewWindow : Window
{
    private sealed record Part(string Id, int Order, bool Saved, string Source, string? Target, string? PartialText);
    private sealed record Issue(string Title, string Reason, string Evidence, string State);
    private sealed record PatchGroup(int Part, string State, string Reason, string? Before, string? After);
    private sealed record Entry(string Stage, string? Run, double? Created, string? Verdict, string? Reason,
        string? Target, string? Kind, string? Source, string? Before, string? After, string? Quote,
        bool Carried, string? Origin, string? Adoption, PatchGroup[]? Groups = null, string? GroupReason = null);
    private sealed record Row(string Unit, int Number, int Version, Part[] Parts, bool Failed, bool Pending,
        string? Selected, string? Before, string? Proposed, string? Candidate, string? Application, string? Receipt,
        string Revision, string[] Actions, string? Blocked, bool Locked, string Finalization, string? Held,
        bool Checked, string Audit, string Recheck, bool PendingApproval, Issue[] Issues, Entry[] History);
    private sealed record Counts(int Paragraphs, int SavedParagraphs, int Units, int SelectedUnits, int FinalizedUnits);
    private sealed record Usage(int Attempts, int Reports, int Known, long Input, long Output);
    private sealed record Page(string Book, int Chapter, bool Local, int Failed, int Missing, int Pending,
        Row[] Rows, Counts Counts, Usage Usage, string[] Notices);
    private sealed record Item(Row Row, Part? Missing)
    {
        public string Position => Missing != null ? $"第 {Missing.Order} 段　·　區塊 {Row.Number}" :
            $"區塊 {Row.Number}　·　{Row.Parts.Length} 段";
        public string Label => Missing != null ? "待補" : Describe(Row);
        public string Excerpt => (Missing ?? Row.Parts[0]).Source.Split('\n')[0];
        public override string ToString() => $"{Position}　{Label}";
    }

    internal (int Chapter, string? Paragraph, string? Unit)? Destination { get; private set; }
    internal bool Changed { get; private set; }
    internal ModelSettings? Profiles { get; init; }
    internal ChapterLabels Labels { get; init; } = ChapterLabels.Empty;
    internal bool RepairRequested { get; private set; }
    internal string InitialFilter { get; set; } = "all";
    private readonly CoreHost host;
    private readonly string bookId, initialUnit;
    private readonly int chapter;
    private readonly CancellationTokenSource lifetime = new();
    private static readonly JsonSerializerOptions Options = new() { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
    private Page? page;
    private string filter = "all";
    private readonly List<CheckBox> acknowledgments = new();
    private readonly Dictionary<string, string> notes = new();
    private bool writing;
    private sealed record PendingDecision(Row Row, string Action, string Note, string Message, Button Source);
    private PendingDecision? pending;
    private Item? Current => Queue.SelectedItem as Item;

    internal ReviewWindow(CoreHost host, string bookId, int chapter, string unitId)
    {
        InitializeComponent();
        this.host = host;
        this.bookId = bookId;
        this.chapter = chapter;
        initialUnit = unitId;
        MaxHeight = Math.Max(MinHeight, SystemParameters.WorkArea.Height - 12);
        MaxWidth = Math.Max(MinWidth, SystemParameters.WorkArea.Width - 12);
    }

    private static string Describe(Row row)
    {
        var labels = new List<string>();
        int gaps = row.Parts.Count(p => !p.Saved);
        if (gaps > 0) labels.Add($"待補 {gaps} 段");
        if (row.Finalization == "finalized") return "已人工定案 · 保護現稿";
        if (row.PendingApproval) return "待人工確認";
        if (row.Finalization == "reopened") labels.Add("已重開人工審查");
        if (row.Finalization == "stale") labels.Add("定案待重核");
        if (row.Held != null) labels.Add(row.Held == "reject" ? "已駁回" : "保留待判");
        if (row.Failed) labels.Add("未通過");
        if (row.Pending) labels.Add("待人工");
        if (row.Application != null) labels.Add(row.Application);
        if (row.Checked) labels.Add("同稿檢查通過");
        if (row.Issues.Any(i => i.State == "warning")) labels.Add("機器疑點");
        if (labels.Count == 0)
            labels.Add(row.Audit == "uncertain" || row.Recheck == "uncertain" ? "待判" :
                row.Audit == "approved" || row.Recheck == "approved" ? "查核待核對" : "未查");
        return string.Join(" · ", labels);
    }

    private Task<JsonElement> Call(object body) =>
        host.CallAsync("POST", $"/books/{bookId}/native-review", body, lifetime.Token);

    private async void OnLoaded(object sender, RoutedEventArgs e)
    {
        ChapterHeading.Set(Heading, HeadingDetail, Labels, chapter, "待辦與審核");
        filter = InitialFilter;
        await LoadPage(filter == "all" ? initialUnit : null);
    }

    private async void Refresh(object sender, RoutedEventArgs e) => await LoadPage(Current?.Row.Unit);

    private async void InspectIssues(object sender, RoutedEventArgs e)
    {
        if (writing || pending != null || !Reload.IsEnabled) return;
        var viewer = new IssueWindow(host, bookId, chapter, Current?.Row.Unit, Profiles,
            (string)((Button)sender).Tag, Labels) { Owner = this };
        viewer.ShowDialog();
        Changed |= viewer.Changed;
        RepairRequested |= viewer.RepairRequested;
        if (viewer.Destination != null || viewer.Sent)
        {
            Destination = viewer.Destination;
            Close();
        }
        else if (viewer.Changed) await LoadPage(Current?.Row.Unit);
    }

    private async Task LoadPage(string? focus, string message = "")
    {
        Body.IsEnabled = Filters.IsEnabled = Reload.IsEnabled = false;
        Status.Text = "正在核對本章選稿與審核紀錄…";
        try
        {
            var value = (await Call(new { chapter })).Deserialize<Page>(Options);
            if (lifetime.IsCancellationRequested) return;
            if (value == null || value.Book != bookId || value.Chapter != chapter ||
                value.Rows.Length != value.Counts.Units || value.Rows.Any(r => r.Parts.Length == 0))
                throw new JsonException();
            page = value;
            var counts = page.Counts;
            var usage = page.Usage;
            Summary.Text = $"初稿已存 {counts.SavedParagraphs}／{counts.Paragraphs} 段　·　待補 {page.Missing} 段　·　完整選稿 {counts.SelectedUnits}／{counts.Units} 區塊";
            Meter.Text = (page.Local ? "本機處理，模型檢查不適用　·　" : "") +
                $"本章歷次派送紀錄 {usage.Attempts} 次　·　" +
                (page.Local && usage.Attempts == 0 && usage.Reports == 0 ? "未使用模型" : usage.Known == 0 ? "用量未知" :
                $"已回報 {usage.Known}／{usage.Reports} 筆用量，輸入 {usage.Input:N0}、輸出 {usage.Output:N0} tokens");
            AllFilter.Content = $"全部 {counts.Units} 區塊";
            MissingFilter.Content = $"待補 {page.Missing} 段";
            PendingFilter.Content = $"待人工 {page.Pending} 區塊";
            FailedFilter.Content = $"未通過 {page.Failed} 區塊";
            ApplyFilter.Content = $"待套用 {page.Rows.Count(r => r.Application == "待套用")} 區塊";
            DoneFilter.Content = $"已定案 {counts.FinalizedUnits} 區塊";
            Body.IsEnabled = Filters.IsEnabled = true;
            ShowList(focus);
            if (message.Length != 0) Status.Text = message;
        }
        catch (Exception ex)
        {
            Status.Text = message + " " + (ex is InvalidOperationException ? ex.Message : "讀取待辦失敗，請重新載入。");
        }
        finally { Reload.IsEnabled = true; }
    }

    private void Filter(object sender, RoutedEventArgs e)
    {
        filter = (string)((Button)sender).Tag;
        ShowList(null);
    }

    private Brush ColorOf(string key) => (Brush)FindResource(key);

    private void ShowList(string? focus)
    {
        if (page == null) return;
        foreach (Button tab in Filters.Children)
        {
            bool selected = (string)tab.Tag == filter;
            tab.Foreground = ColorOf(selected ? "Mint" : "Muted");
            tab.Background = ColorOf(selected ? "Panel" : "Canvas");
            tab.BorderBrush = ColorOf(selected ? "Line" : "Canvas");
        }
        var items = filter == "missing"
            ? page.Rows.SelectMany(r => r.Parts.Where(p => !p.Saved).Select(p => new Item(r, p))).ToArray()
            : page.Rows.Where(r => filter switch
            {
                "pending" => r.Pending, "failed" => r.Failed, "done" => r.Finalization == "finalized",
                "apply" => r.Application == "待套用", _ => true
            }).Select(r => new Item(r, null)).ToArray();
        Queue.ItemsSource = items;
        Details.Visibility = items.Length == 0 ? Visibility.Collapsed : Visibility.Visible;
        Status.Text = items.Length == 0 ? "本章沒有這類項目。" : "選擇區塊查看詳情。歷史判定只適用於當時受驗稿。";
        if (items.Length > 0)
        {
            var position = page.Rows.FirstOrDefault(r => r.Unit == focus)?.Number ?? 0;
            Queue.SelectedItem = items.FirstOrDefault(i => i.Row.Number >= position) ?? items[0];
            Queue.ScrollIntoView(Queue.SelectedItem);
        }
    }

    private void SelectItem(object sender, SelectionChangedEventArgs e)
    {
        if (e.RemovedItems.Count > 0 && e.RemovedItems[0] is Item prior)
            notes[prior.Row.Revision] = Note.Text;
        if (Current is not Item item) return;
        var row = item.Row;
        Reader.ScrollToTop();
        ContentStack.Children.Clear();
        acknowledgments.Clear();
        Note.Text = notes.GetValueOrDefault(row.Revision, "");
        Place.Text = $"{item.Position}　·　{VersionLabel(row)}" + (row.Locked ? "　已鎖定" : "");
        var targetPart = item.Missing ?? row.Parts.FirstOrDefault(p => !p.Saved);
        if (targetPart == null && row.Failed)
        {
            var quote = row.History.FirstOrDefault(h => h.Verdict == "rejected")?.Quote;
            if (!string.IsNullOrWhiteSpace(quote))
            {
                var hits = row.Parts.Where(p => p.Source.Contains(quote, StringComparison.Ordinal)).ToArray();
                if (hits.Length == 1) targetPart = hits[0];
            }
        }
        Go.Tag = targetPart?.Id;
        Go.Content = targetPart == null ? "開啟目前選稿" : targetPart.Saved
            ? $"開啟第 {targetPart.Order} 段" : $"前往待補第 {targetPart.Order} 段";
        State.Text = (row.PendingApproval ? "" : Describe(row) + "　／　") +
            (row.Finalization == "finalized" ? "歷次判定僅供查閱，後續工作沿用這份定案" :
            page?.Local == true ? "本機處理，語意檢查不適用" :
            ReviewLabels.Stages(row.Audit, row.Recheck, row.Checked, row.PendingApproval));
        if (row.Application == "沿用")
        {
            var source = row.History.FirstOrDefault(h => h.Origin != null)?.Origin ?? row.Receipt;
            State.Text += source == null ? "　／　來源無法還原" : $"　／　來源 {ShortId(source)}";
        }
        foreach (string notice in page?.Notices ?? Array.Empty<string>()) Line("本章　" + notice, "Gold");
        if (item.Missing != null)
        {
            Line($"待補第 {item.Missing.Order} 段", "Gold", true);
            Line(item.Missing.Source);
        }
        foreach (var issue in row.Issues)
        {
            Line(issue.Title + (issue.State == "stale" ? "　·　舊版依據" : ""), "Gold", true);
            Line(issue.Reason + (issue.Evidence.Length == 0 ? "" : $"　原證「{issue.Evidence}」"));
        }
        var votes = row.History.Where(h => h.Stage is "audit" or "recheck").ToArray();
        bool displayedProposal = false;
        if (votes.Length > 0)
        {
            var first = votes.FirstOrDefault(h => h.Run == votes[0].Run && h.Kind == "repair" && h.Stage == "recheck")
                ?? votes.FirstOrDefault(h => h.Run == votes[0].Run && h.Verdict == "rejected") ?? votes[0];
            displayedProposal = row.Proposed != null && row.Before == first.Before && row.Proposed == first.After;
            ShowVote(first, displayedProposal && row.Application == "待套用" && row.Actions.Contains("apply"));
            votes = votes.Where(h => !ReferenceEquals(first, h)).ToArray();
        }
        if (row.Proposed != null && !displayedProposal)
        {
            var heading = !row.Actions.Contains("apply") ? "候選（目前不可套用）" :
                row.Application == "待套用" ? "待套用候選" : "另稿比較（可由人工決定是否採用）";
            Line(heading, "Gold", true).ToolTip = row.Candidate;
            Compare(row.Before, row.Proposed, "選稿", "候選");
        }
        Line("目前原文與譯稿　·　" + VersionLabel(row), "Mint", true).ToolTip = row.Selected;
        foreach (var part in row.Parts)
        {
            string name = $"第 {part.Order} 段";
            var target = part.Target ?? part.PartialText ?? (part.Saved ? "已存候選，尚未選稿" : "待補");
            var open = new Button
            {
                Content = name + (!part.Saved ? "　·　待補" : part.PartialText != null ? "　·　局部稿" : "　·　開啟"),
                HorizontalAlignment = HorizontalAlignment.Left, Tag = part.Id, Foreground = ColorOf(part.Saved ? "Mint" : "Gold")
            };
            open.Click += GoTo;
            AutomationProperties.SetName(open, $"開啟{name}");
            AutomationProperties.SetAutomationId(open, $"ReviewParagraph{part.Order}");
            ContentStack.Children.Add(open);
            Line(part.Source, "Muted");
            Line(target);
            if (row.Actions.Contains("finalize"))
            {
                var box = new CheckBox { Content = $"已核對{name}現稿" };
                AutomationProperties.SetName(box, (string)box.Content);
                AutomationProperties.SetAutomationId(box, $"ReviewRead{part.Order}");
                box.Checked += (_, _) => UpdateFinalize();
                box.Unchecked += (_, _) => UpdateFinalize();
                acknowledgments.Add(box);
                ContentStack.Children.Add(box);
            }
        }
        if (row.History.Length > 0)
        {
            foreach (var vote in votes) ShowVote(vote);
            Line("歷次紀錄", "Mint", true);
            foreach (var entry in row.History)
            {
                if (entry.Stage == "resolution")
                {
                    Line($"流程 {ShortId(entry.Run!)}　·　當時{entry.Adoption}", "Gold", true);
                    Line(entry.Reason ?? "", "Muted");
                }
                else Line(TitleOf(entry) + (entry.Stage == "human" ? "　" + entry.Reason : ""), "Muted");
            }
        }
        foreach (Button button in Commands.Children)
            button.Visibility = row.Actions.Contains((string)button.Tag) ? Visibility.Visible : Visibility.Collapsed;
        UpdateFinalize();
        Note.Visibility = row.Actions.Length > 0 ? Visibility.Visible : Visibility.Collapsed;
        Help.Text = row.Blocked switch
        {
            "working_copy" when row.Actions.Contains("reopen") => "填寫原因可重新開啟審查。現稿、暫存與副本都會保留。",
            "working_copy" when row.Actions.Contains("release") => "解除保留只撤回人工決定，現稿與草稿都會保留。之後可回原段比較草稿。",
            "working_copy" => "有未保存草稿，請先回工作區處理。",
            "pipeline_active" => "工作仍在執行，結束後請重新載入。",
            "unresolved_request" => "有派送結果待查回，暫停人工決定。",
            "finalized" => "本區塊已人工定案。要重新審查，請填寫原因再確認。",
            "no_selection" when row.Candidate == null => "尚無完整選稿，不能定案。",
            "no_selection" => "初稿已存，尚未選入。套用候選後才能逐段核對並定案。",
            _ => "備註（駁回必填）　·　操作涵蓋整個區塊。定案前請逐段勾選已核對的現稿。"
        };
    }

    private void UpdateFinalize() =>
        FinalizeButton.IsEnabled = acknowledgments.Count > 0 && acknowledgments.All(b => b.IsChecked == true);

    private TextBlock Line(string text, string color = "Ink", bool heading = false)
    {
        var line = new TextBlock
        {
            Text = text, TextWrapping = TextWrapping.Wrap, Foreground = ColorOf(color),
            Margin = new Thickness(0, heading ? 12 : 3, 0, 3),
            FontWeight = heading ? FontWeights.SemiBold : FontWeights.Normal,
            FontSize = heading || color == "Ink" ? 15 : 14
        };
        ContentStack.Children.Add(line);
        return line;
    }

    private static string ShortId(string id) => id.Length > 10 ? id[..8] + "…" : id;

    private static string TitleOf(Entry h)
    {
        var when = h.Created is > 0 and <= 253402214399
            ? DateTimeOffset.FromUnixTimeSeconds((long)h.Created.Value).ToLocalTime().ToString("yyyy/MM/dd HH:mm:ss")
            : "時間不詳";
        string stage = h.Stage switch { "audit" => "審核", "recheck" => "複查", "human" => "人工", _ => "沿用" };
        string result = h.Verdict switch
        {
            "approved" => "當時通過", "rejected" => "未通過", "uncertain" => "待判", "adopt" => "已套用",
            "reject" => "駁回", "hold" => "保留待判", "release" => "解除保留", "confirm" => "確認",
            "dismiss" => "略過", "resolve" => "已解決", "reopen" => "重新開啟", _ => h.Reason ?? ""
        };
        return $"{when}　{(h.Kind == "repair" ? "局部修正 · " : "")}{stage} · {result}" + (h.Carried ? " · 沿用" : "") +
            (h.Origin != null ? $"　來源 {ShortId(h.Origin)}" : "") + (h.Target != null ? $"　版本 {ShortId(h.Target)}" : "");
    }

    private void ShowVote(Entry vote, bool pendingCandidate = false)
    {
        string kind = vote.Kind switch
        {
            "candidate" => "候選稿", "retained" => "保留現稿", "locked" => "鎖定稿",
            "current" => "當時現稿", "repair" => "局部受驗稿", _ => "受驗稿"
        };
        Line(TitleOf(vote) + "　·　" + kind, vote.Verdict == "rejected" ? "Gold" : "Mint", true);
        if (!string.IsNullOrEmpty(vote.Adoption))
            Line(vote.Adoption, "Muted").ToolTip = $"流程 {vote.Run}　版本 {vote.Target}";
        Line($"理由　{vote.Reason}" + (vote.Quote == null ? "" : $"　原證「{vote.Quote}」"));
        if (!string.IsNullOrWhiteSpace(vote.GroupReason)) Line(vote.GroupReason, "Gold");
        if (vote.Groups is { Length: > 0 } groups)
        {
            Line(vote.Kind == "repair" ? "逐處核對　·　整份稿件的採用狀態見上方" :
                "分段核對　·　只比較這份候選，未更改選稿", "Mint", true);
            foreach (var g in groups)
            {
                var label = g.State switch { "keep" => "保留", "review" => "待核對",
                    "preserve" => "此處通過", "linked" => "連同相依處再查", "revise" => "待修正", _ => "暫不採用" };
                Line($"區塊內第 {g.Part} 段　{label}　{g.Reason}", g.State == "preserve" ? "Mint" : g.State == "keep" ? "Muted" : "Gold");
                if (g.After != null && g.Before != g.After) Compare(g.Before, g.After, "原稿", "此段候選");
            }
        }
        if (vote.Before == null || vote.After == null) Line("當次快照缺失，無法還原受驗稿。", "Gold");
        else
        {
            Compare(vote.Before, vote.After, "修正前", pendingCandidate ? "修正後（待套用候選）" :
                vote.Before == vote.After ? "受驗稿" : "修正後（受驗稿）");
            Line("受驗原文　" + (string.IsNullOrEmpty(vote.Source) ? "無法還原" : vote.Source), "Muted");
        }
    }

    // Compare text elements, keeping ruby-free combined accents and surrogate pairs intact.
    private void Compare(string? before, string after, string left, string right)
    {
        if (before == null || before == after)
        {
            Line(right + (before == after ? "（與" + left + "相同）" : "") + "　" + after);
            return;
        }
        var a = StringInfo.ParseCombiningCharacters(before).Append(before.Length).ToArray();
        var b = StringInfo.ParseCombiningCharacters(after).Append(after.Length).ToArray();
        bool Equal(int x,int y) => before.AsSpan(a[x],a[x+1]-a[x]).SequenceEqual(after.AsSpan(b[y],b[y+1]-b[y]));
        int start = 0, xEnd = a.Length-1, yEnd = b.Length-1;
        while (start < xEnd && start < yEnd && Equal(start,start)) start++;
        while (xEnd > start && yEnd > start && Equal(xEnd-1,yEnd-1)) { xEnd--; yEnd--; }
        var del = new bool[xEnd-start];
        var add = new bool[yEnd-start];
        // Bound memory and comparison work even for two completely different long drafts.
        bool coarse = (long)del.Length * add.Length > 500_000;
        if (coarse || del.Length == 0 || add.Length == 0)
        {
            Array.Fill(del,true);
            Array.Fill(add,true);
        }
        else
        {
            var lcs = new int[del.Length+1,add.Length+1];
            for (int i=del.Length-1; i>=0; i--)
                for (int j=add.Length-1; j>=0; j--)
                    lcs[i,j] = Equal(start+i,start+j) ? 1+lcs[i+1,j+1] : Math.Max(lcs[i+1,j],lcs[i,j+1]);
            int x=0,y=0;
            while (x<del.Length || y<add.Length)
            {
                if (x<del.Length && y<add.Length && Equal(start+x,start+y)) { x++; y++; }
                else if (y==add.Length || x<del.Length && lcs[x+1,y]>=lcs[x,y+1]) del[x++]=true;
                else add[y++]=true;
            }
        }
        var pair = new Grid { Margin = new Thickness(0, 6, 0, 4) };
        pair.ColumnDefinitions.Add(new ColumnDefinition());
        pair.ColumnDefinitions.Add(new ColumnDefinition());
        void Mark(int column,string label,string text,int[] offsets,bool[] changed,string accent)
        {
            var line = new TextBlock { Foreground = ColorOf("Ink"), TextWrapping = TextWrapping.Wrap, FontSize = 15 };
            var frame = new Border { Background = ColorOf("Canvas"), CornerRadius = new CornerRadius(5),
                Padding = new Thickness(10, 7, 10, 7), Margin = new Thickness(column == 0 ? 0 : 4, 0, column == 0 ? 4 : 0, 0),
                Child = line };
            Grid.SetColumn(frame, column);
            pair.Children.Add(frame);
            line.Inlines.Add(new Run(label) { Foreground=ColorOf(accent) });
            line.Inlines.Add(new LineBreak());
            line.Inlines.Add(new Run(text[..offsets[start]]));
            for (int i=0; i<changed.Length;)
            {
                int j=i+1;
                while (j<changed.Length && changed[j]==changed[i]) j++;
                var run = new Run(text[offsets[start+i]..offsets[start+j]]);
                if (changed[i]) { run.Foreground=ColorOf(accent); run.FontWeight=FontWeights.Bold; }
                line.Inlines.Add(run);
                i=j;
            }
            line.Inlines.Add(new Run(text[offsets[start+changed.Length]..]));
        }
        if (coarse) Line("長稿差異範圍（首處至末處）", "Muted");
        Mark(0,left,before,a,del,"Gold");
        Mark(1,right,after,b,add,"Mint");
        ContentStack.Children.Add(pair);
    }

    private static string VersionLabel(Row row) => row.Version == 0 ? "尚未合成" : $"第 {row.Version} 版";

    private void Decide(object sender, RoutedEventArgs e)
    {
        if (writing || pending != null || Current is not Item item) return;
        var row = item.Row;
        string action = (string)((Button)sender).Tag;
        if (!row.Actions.Contains(action) || action == "finalize" && !FinalizeButton.IsEnabled) return;
        string note = Note.Text.Trim();
        if (action is "reject" or "reopen" && note.Length == 0)
        {
            Status.Text = action == "reject" ? "請填寫駁回理由。" : "請填寫重新開啟人工審查的原因。";
            Note.Focus();
            return;
        }
        string message = action switch
        {
            "apply" => (row.Failed ? "此區塊有未通過的判定，請確認已看過理由。" : "") +
                "以候選取代目前選稿並鎖定。尚未人工定案。",
            "reject" => "駁回建議並保留現稿。解除保留前會阻擋自動修改。",
            "hold" => "保留現稿，暫停此區塊的自動修改。",
            "release" => "解除人工保留，後續流程可重新處理此區塊。",
            "reopen" => "解除這個區塊的定案保護。保留現稿與原鎖定狀態，後續工作將重新判斷是否處理。本次不派送模型。",
            _ => "以目前選稿人工定案。解除保留並保護現稿，不會核准其他區塊或人物關係。"
        };
        pending = new(row, action, note, message, (Button)sender);
        ConfirmScope.Text = $"{Labels.Get(chapter)}　·　區塊 {row.Number}，{VersionLabel(row)}，共 {row.Parts.Length} 段";
        ConfirmImpact.Text = message;
        ConfirmButton.Content = $"確認{pending.Source.Content}";
        MainPanel.IsEnabled = false;
        Confirmation.Visibility = Visibility.Visible;
        CancelButton.Focus();
    }

    private void CancelDecision(object sender, RoutedEventArgs e) => DismissDecision();

    private void DismissDecision()
    {
        if (pending == null) return;
        var source = pending.Source;
        pending = null;
        Confirmation.Visibility = Visibility.Collapsed;
        MainPanel.IsEnabled = true;
        source.Focus();
    }

    private async void ConfirmDecision(object sender, RoutedEventArgs e)
    {
        if (writing || pending == null) return;
        var (row, action, note, message, _) = pending;
        if (!ReferenceEquals(Current?.Row, row) || !row.Actions.Contains(action) ||
            (action == "finalize" && (acknowledgments.Count != row.Parts.Length ||
                acknowledgments.Any(box => box.IsChecked != true))))
        {
            DismissDecision();
            Status.Text = "選取或核對範圍已變更，請重新確認。";
            return;
        }
        writing = true;
        pending = null;
        Confirmation.Visibility = Visibility.Collapsed;
        Body.IsEnabled = Filters.IsEnabled = Reload.IsEnabled = false;
        MainPanel.IsEnabled = true;
        Status.Text = $"正在儲存區塊 {row.Number} 的處置…";
        string commandId = Guid.NewGuid().ToString("N");
        try
        {
            var result = await Call(new { chapter, row.Unit, action, row.Revision, note, commandId,
                paragraphs = row.Parts.Select(p => p.Id).ToArray() });
            if (!Matches(result)) throw new JsonException();
            Changed = true;
            notes.Remove(row.Revision);
            Note.Clear();
            await LoadPage(row.Unit, $"區塊 {row.Number} 已儲存。{message}");
        }
        catch (Exception ex)
        {
            Changed = true;
            try
            {
                var reply = await host.CallAsync("POST", $"/desktop/v1/books/{bookId}/receipt",
                    new { apiVersion = 1, commandId }, lifetime.Token);
                if (reply.GetProperty("book_id").GetString() == bookId && Matches(reply.GetProperty("data")))
                {
                    Note.Clear();
                    await LoadPage(row.Unit, $"已查回區塊 {row.Number} 的寫入回執。{message}");
                    return;
                }
            }
            catch (Exception) { /* The original write remains unconfirmed. Never resend it. */ }
            Status.Text = (ex is InvalidOperationException ? ex.Message : "尚未確認寫入結果。") + " 請重新載入並核對紀錄。";
            Reload.IsEnabled = true;
        }
        finally { writing = false; }

        bool Matches(JsonElement value) =>
            value.GetProperty("command_id").GetString() == commandId &&
            value.GetProperty("state").GetString() == "saved" && value.GetProperty("saved").GetBoolean() &&
            value.GetProperty("unit").GetString() == row.Unit && value.GetProperty("action").GetString() == action &&
            value.GetProperty("preview_revision").GetString() == row.Revision;
    }

    private void GoTo(object sender, RoutedEventArgs e)
    {
        if (Current is not Item item || writing) return;
        Destination = (chapter, ((Button)sender).Tag as string, item.Row.Unit);
        Close();
    }

    private void OnKeys(object sender, KeyEventArgs e)
    {
        if (e.Key != Key.Escape || writing) return;
        e.Handled = true;
        if (pending != null) DismissDecision();
        else Close();
    }

    private void CloseReview(object sender, RoutedEventArgs e) => Close();

    private void OnClosing(object? sender, CancelEventArgs e)
    {
        if (writing) { e.Cancel = true; return; }
        lifetime.Cancel();
        lifetime.Dispose();
    }
}
