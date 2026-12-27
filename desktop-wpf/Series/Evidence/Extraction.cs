using System;
using System.Linq;
using System.Text.Json.Nodes;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using J = System.Text.Json.JsonElement;

namespace Workshop.Desktop;

internal sealed partial class SeriesEvidenceWindow
{
    private J rowsPage, preview;
    private bool canStart;
    private static string LocalReadings(J row)
    {
        var notes = A(row, "local_readings");
        if (notes.Length == 0) return "";
        return "\n日文原註（僅供本機核對）\n" + string.Join("\n", notes.Select(n =>
            $"第 {N(n, "number")} 段第 {N(n, "start_cp") + 1}～{N(n, "end_cp")} 字　{S(n, "base")}〔{S(n, "reading")}〕"));
    }
    private JsonNode Profile => settings.Profiles()["reference"] ?? throw new InvalidOperationException("請先設定提取服務。");
    private void ScopeChanged(object sender, SelectionChangedEventArgs e) => ScopeChangedCore();
    private void ScopeChangedCore()
    {
        rowsPage = default;
        Rows.ItemsSource = null;
        NextRows.IsEnabled = PrevRows.IsEnabled = PreviewExtraction.IsEnabled = false;
        LoadRows.IsEnabled = Scopes.SelectedItem != null;
        LoadVolume.IsEnabled = LoadRows.IsEnabled;
        VolumePanel.Visibility = Visibility.Collapsed;
        RowsPanel.Visibility = Visibility.Visible;
        VolumeBatches.ItemsSource = null;
        volumePlan = default;
        RowCount.Text = "";
        ScopeSummary.Text = Scopes.SelectedItem != null ? "已確認的雙語段落或允許本機讀取的單語來源可用於提取。" : "請先登錄可讀的參考本或確認雙語段落。";
        ResetPreview();
    }
    private void RowsChanged(object sender, SelectionChangedEventArgs e)
    {
        ResetPreview();
        PreviewExtraction.IsEnabled = Rows.SelectedItems.Count is >= 1 and <= 8;
    }
    private void ResetPreview()
    {
        preview = default;
        StartExtraction.IsEnabled = canStart = false;
        Prompt.Text = DispatchNote.Text = "";
        DispatchSummary.Text = $"已選 {Rows.SelectedItems.Count} 組。請按住 Shift 選取同一場景的連續 1 至 8 組，預覽不呼叫模型。";
    }
    private async void ReadRows(object sender, RoutedEventArgs e) => await Run(() => LoadRowsPage(
        sender == PrevRows ? N(rowsPage, "offset") - 30 : sender == NextRows ? N(rowsPage, "offset") + 30 : 0));

    private async Task LoadRowsPage(int offset)
    {
        ScopeChangedCore();
        var scope = Pick(Scopes).Data;
        rowsPage = await Reference("page", new { scope, offset });
        string Line(J row, string key) => string.Join("\n", Strings(row, key));
        Rows.ItemsSource = A(rowsPage, "items").Select(r => new Choice(S(r, "id"),
            $"第 {N(r, "number")} 段　{(Yes(r, "break_before") ? "場景分隔" : Yes(r, "possible_shift") ? "可能轉場" : "")}\n" +
            (A(r, "other").Length > 0 ? Line(r, "other") + "\n" : "") + Line(r, "target") + LocalReadings(r), r)).ToArray();
        RowCount.Text = Position(rowsPage);
        PrevRows.IsEnabled = offset > 0;
        NextRows.IsEnabled = offset + 30 < N(rowsPage, "total");
        ScopeSummary.Text = string.Join(" ↔ ", SourceChapters(rowsPage).Select(s =>
            $"{S(s.Meta, "edition")} 卷{N(s.Meta, "volume")} · {s.Title}"));
        var batches = await Reference("batches", new { scope, profile = Profile });
        ScopeSummary.Text += "　｜　" + string.Join("　", A(batches, "groups").GroupBy(g => S(g, "state")).Select(g => Status(g.Key) + $" {g.Count()} 批"));
    }
    private string[] SelectedRows() => Rows.Items.Cast<Choice>().Where(r => Rows.SelectedItems.Contains(r)).Select(r => r.Id).ToArray();
    private static bool Active(string state) => state is "queued" or "running" or "sent";
    private async void Preview(object sender, RoutedEventArgs e) => await Run(async () =>
    {
        ResetPreview();
        var scope = Pick(Scopes).Data;
        var selected = SelectedRows();
        preview = await Reference("preview", new { scope, selected, profile = Profile });
        string state = S(Field(preview, "previous"), "state");
        DispatchSummary.Text = $"{S(preview, "model")} · {S(Field(preview, "profile"), "base_url")}\n" +
            $"{N(preview, "chars")} 字　{N(preview, "bytes")} 位元組　輸出上限 {N(preview, "max_tokens")} tokens";
        Prompt.Text = string.Join("\n\n", A(preview, "messages").Select(m => S(m, "content")));
        Prompt.ScrollToHome();
        var plan = await Reference("batches", new { scope, profile = Profile });
        bool unresolved = A(plan, "groups").Any(g => (S(g, "state") == "unknown" || Active(S(g, "state")))
            && Strings(g, "selected").Intersect(selected).Any());
        string hint = state == "completed" ? "這批已完成，請到提取紀錄查看。" :
            unresolved || state == "unknown" || Active(state) ? "範圍內有未結案請求，已停止重送。請查提取紀錄。" :
            state == "" ? "確認後才送往本機。" : $"上次{Status(state)}，確認後將重新派送。";
        DispatchNote.Text = string.Join("\n", Strings(preview, "warnings").Append(hint)) + LocalReadings(preview);
        StartExtraction.IsEnabled = canStart = !unresolved && state is not ("completed" or "unknown") && !Active(state) && !uncertain;
    });
    private async void Dispatch(object sender, RoutedEventArgs e) => await Run(async () =>
    {
        var selected = SelectedRows();
        if (!canStart || !Confirm("確認本機提取", $"{DispatchSummary.Text}\n{DispatchNote.Text}\n確定將預覽中的 {selected.Length} 組交給本機模型？只建立候選，不會自動核准。")) return;
        var body = new { scope = Pick(Scopes).Data, selected, profile = Profile, signature = S(preview, "signature"),
            request_key = Guid.NewGuid().ToString("N"), confirmed = true };
        ResetPreview();
        var run = await Write("/reference/start", body);
        Pages.SelectedItem = RunTab;
        await LoadRuns(S(run, "id"));
        Notice.Text = Yes(run, "reused") ? "沿用已存在的提取，未重送。" : "已建立提取工作，可更新狀態或稍後查閱。";
    });
    private void RunChanged(object sender, SelectionChangedEventArgs e)
    {
        string state = Runs.SelectedItem is Choice c ? S(c.Data, "state") : "";
        CancelRun.IsEnabled = Active(state);
        ShowCandidates.IsEnabled = state == "completed";
    }
    private async void ReadRuns(object sender, RoutedEventArgs e) => await Run(() => LoadRuns());
    private async Task LoadRuns(string? id = null)
    {
        id ??= (Runs.SelectedItem as Choice)?.Id;
        var results = await Reference("runs", new { });
        Fill(Runs, A(results, "items").Select(r =>
        {
            var m = Field(r, "metrics");
            var created = DateTimeOffset.FromUnixTimeSeconds((long)r.GetProperty("created").GetDouble()).ToLocalTime();
            return new Choice(S(r, "id"), $"{created:yyyy/MM/dd HH:mm:ss}　{Status(S(r, "state"))}　·　{A(r, "selected").Length} 組　·　" +
                $"{N(m, "candidates")} 項候選　{N(m, "unsupported")} 項待補證　·　模型呼叫 {N(m, "calls")} 次\n{S(r, "message")}", r);
        }), id);
        RunChanged(this, null!);
        Notice.Text = Runs.Items.Count == 0 ? "尚無提取紀錄。" : "選擇已完成的工作可核對候選。";
    }
    private async void StopRun(object sender, RoutedEventArgs e) => await Run(async () =>
    {
        var run = Pick(Runs);
        if (!Confirm("取消提取", $"確定取消這批並捨棄尚未保存的回覆？\n{run}")) return;
        var response = await Write("/reference/runs", new { id = run.Id, cancel = true });
        await LoadRuns(run.Id);
        Notice.Text = S(response, "message");
    });
    private async void RunClaims(object sender, RoutedEventArgs e) => await Run(async () =>
    {
        runFilter = Pick(Runs).Id;
        groupFilter = null;
        Query.Clear();
        StateFilter.SelectedIndex = 0;
        Pages.SelectedItem = ClaimTab;
        await LoadClaims(0);
    });
}
