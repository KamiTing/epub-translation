using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Linq;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;

namespace Workshop.Desktop;

internal sealed partial class PublishWindow : Window
{
    private sealed record Volume(string? Id, string Title, int[] Chapters)
    {
        public override string ToString() => Id == null ? Title : $"{Title}　·　{Chapters.Length} 章";
    }

    private sealed record Row(int Chapter, string Title, string Unit, int Number, int Order, string Paragraph,
        int Total, int Saved, int Version, string? Selected, bool Blocked, string Reason,
        bool OtherDraft = false, bool Scoped = false)
    {
        public string Heading { get; set; } = Title;
        public string Target => $"第 {Order} 段";
        public string Count => $"{Saved} / {Total}";
        public string Edition => Selected == null ? "尚未選稿" : $"第 {Version} 版";
        public string Description => $"{Heading} · 區塊 {Number} · {Target}　{Reason}";
        public override string ToString() => Description;
    }

    private sealed record Checks(int Blocked, int Unchecked);
    private sealed record Gate(string State, int Selected, int Total, Checks Completeness, int Dependent,
        int TextPending, int SourceIssues, int LinkIssues);
    private sealed record Report(Volume[] Volumes, string? Volume, string Revision, int Chapters, int AllChapters,
        Row[] Rows, Gate Publication, int Drafts, int Copies, int Running, string[] SourceReasons, string[] LinkReasons);
    private static readonly JsonSerializerOptions Options = new() { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
    private readonly CoreHost host;
    private readonly string bookId;
    private readonly int chapter;
    private readonly ChapterLabels labels;
    private readonly CancellationTokenSource lifetime = new();
    private Report? report;
    private bool loading, writing;
    private string? requestKey;
    internal (int Chapter, string? Paragraph, string? Unit)? Destination { get; private set; }
    internal string? CreatedEditionId { get; private set; }
    internal bool ReadCreated { get; private set; }

    internal PublishWindow(CoreHost host, string bookId, string title, int chapter, ChapterLabels labels)
    {
        InitializeComponent();
        this.host = host;
        this.bookId = bookId;
        this.chapter = chapter;
        this.labels = labels;
        BookName.ToolTip = BookName.Text = title;
        MaxHeight = Math.Max(MinHeight, SystemParameters.WorkArea.Height - 12);
        MaxWidth = Math.Max(MinWidth, SystemParameters.WorkArea.Width - 12);
    }

    private async void Start(object sender, RoutedEventArgs e)
    {
        await PreviewAsync(new { chapter });
        if (IsVisible) PublishScope.Focus();
    }

    private async void ScopeChanged(object sender, SelectionChangedEventArgs e)
    {
        if (!loading && PublishScope.SelectedItem is Volume scope)
            await PreviewAsync(new { volume = scope.Id });
    }

    private async void RefreshPreview(object sender, RoutedEventArgs e)
    {
        await PreviewAsync(PublishScope.SelectedItem is Volume scope ? new { volume = scope.Id } : new { chapter });
    }

    private Task<JsonElement> InspectAsync(object query) =>
        host.CallAsync("POST", $"/books/{bookId}/native-publication", query, lifetime.Token);

    private async void ShowCleanup(object sender, RoutedEventArgs e)
    {
        if (loading || writing || requestKey != null) return;
        loading = true;
        ReviewPane.IsEnabled = PublishCreate.IsEnabled = PublishAcknowledge.IsEnabled = false;
        try
        {
            var data = await host.CallAsync("GET", $"/books/{bookId}/layout", null, lifetime.Token);
            if (lifetime.IsCancellationRequested) return;
            if (data.GetProperty("book").GetString() != bookId) throw new JsonException();
            string file = $"{data.GetProperty("filename").GetString()}　·　整理版 {data.GetProperty("version").GetInt32()}";
            new CleanupWindow(file, CleanupPlan.Read(data), readOnly: true) { Owner = this }.ShowDialog();
        }
        catch (Exception ex) when (!lifetime.IsCancellationRequested)
        {
            PublishStatus.Text = ex is InvalidOperationException or CoreHostException ? ex.Message : "無法讀取已保存的清理設定。";
        }
        catch (Exception) when (lifetime.IsCancellationRequested) { }
        finally
        {
            loading = false;
            ReviewPane.IsEnabled = PublishAcknowledge.IsEnabled = true;
            UpdatePermission();
        }
    }

    private async Task PreviewAsync(object query)
    {
        if (loading || writing || requestKey != null) return;
        loading = true;
        report = null;
        ReviewPane.IsEnabled = PublishCreate.IsEnabled = false;
        PublishCreate.Opacity = .5;
        PublishAcknowledge.Visibility = Visibility.Collapsed;
        PublishRows.ItemsSource = null;
        PublishSummary.Text = "正在核對卷章、選稿與來源…";
        Notes.Text = PublishStatus.Text = "";
        try
        {
            var response = await InspectAsync(query);
            if (lifetime.IsCancellationRequested) return;
            var data = response.Deserialize<Report>(Options) ?? throw new JsonException();
            var volumes = data.Volumes.Append(new Volume(null, $"全書　·　{data.AllChapters} 章", [])).ToArray();
            PublishScope.ItemsSource = volumes;
            PublishScope.SelectedItem = volumes.Single(v => v.Id == data.Volume);
            PublishScope.ToolTip = PublishScope.SelectedItem.ToString();
            foreach (var row in data.Rows)
            {
                if (labels.Title(row.Chapter) != ChapterLabels.Normalize(row.Title))
                    throw new InvalidOperationException("工作稿的章名已變更，請重新開啟工作稿再預檢。");
                row.Heading = labels.Get(row.Chapter);
            }
            PublishRows.ItemsSource = data.Rows;
            var first = data.Rows.FirstOrDefault(r => r.Saved < r.Total)
                        ?? data.Rows.FirstOrDefault(r => r.Blocked)
                        ?? data.Rows.FirstOrDefault(r => r.OtherDraft && r.Chapter == chapter)
                        ?? data.Rows.FirstOrDefault(r => r.OtherDraft)
                        ?? data.Rows.FirstOrDefault(r => r.Chapter == chapter) ?? data.Rows.FirstOrDefault();
            if (first != null)
            {
                PublishRows.SelectedItem = first;
                PublishRows.ScrollIntoView(first);
            }
            var gate = data.Publication;
            int saved = data.Rows.Sum(r => r.Saved), total = data.Rows.Sum(r => r.Total);
            PublishSummary.Text = $"範圍 {data.Chapters} / 全書 {data.AllChapters} 章　　已存稿 {saved} / {total} 段　　" +
                $"完整選稿 {gate.Selected} / {gate.Total} 區塊　　待補 {total - saved} 段";
            report = data;
            DisplayMode();
        }
        catch (Exception ex) when (!lifetime.IsCancellationRequested)
        {
            PublishSummary.Text = "預檢未完成";
            PublishStatus.Text = ex is InvalidOperationException or CoreHostException ? ex.Message : "請重新檢查匯出範圍。";
        }
        catch (Exception) when (lifetime.IsCancellationRequested) { }
        finally
        {
            loading = false;
            ReviewPane.IsEnabled = true;
            PublishLocate.IsEnabled = report?.Rows.Length > 0;
        }
    }

    private void ModeChanged(object sender, RoutedEventArgs e) => DisplayMode();

    private void DisplayMode()
    {
        if (report == null) return;
        PublishAcknowledge.IsChecked = false;
        var gate = report.Publication;
        var checks = gate.Completeness;
        bool draft = PublishDraft.IsChecked == true;
        bool blocked = gate.State == "blocked";
        var notes = new List<string>();
        int held = report.Rows.Count(r => r.Blocked);
        if (held > 0)
        {
            int shared = checks.Blocked + gate.Dependent - held;
            string overlap = shared > 0 ? $"，其中 {shared} 個同時受兩者影響" : "";
            notes.Add($"共 {held} 個區塊受阻。完整性或必要核對 {checks.Blocked} 個，譯法仍依賴未決資料 {gate.Dependent} 個{overlap}。");
        }
        int limited = report.Rows.Count(r => r.Scoped);
        int retained = report.Rows.Count(r => r.OtherDraft);
        if (retained > 0)
            notes.Add($"{retained} 個區塊的候選有疑點或稱呼衝突。匯出使用現稿，請先對照清單標示的段落。");
        if (limited > 0)
            notes.Add($"{limited} 個區塊有可單獨判定的譯法。未核准的別名與關係仍不會提供給後續章節。");
        if (gate.SourceIssues > 0) notes.Add($"來源缺口 {gate.SourceIssues} 處　{string.Join("、", report.SourceReasons)}");
        if (gate.LinkIssues > 0) notes.Add($"無法保留連結 {gate.LinkIssues} 處　{string.Join("、", report.LinkReasons)}");
        if (checks.Unchecked + gate.TextPending > 0)
            notes.Add($"語意未核對 {checks.Unchecked} 區塊，正文待辦 {gate.TextPending} 項。");
        if (report.Drafts + report.Copies + report.Running > 0)
            notes.Add($"編輯草稿 {report.Drafts} 份，副本 {report.Copies} 份，進行中工作 {report.Running} 項。僅匯出目前選稿。");
        string mode = PublishBilingual.IsChecked == true ? "原譯對照" : "僅譯文";
        notes.Add(draft ? $"試閱草稿 · {mode}。未選稿的整個區塊沿用原文，局部稿不會寫入，失效連結可能移除。"
                        : $"正式成品 · {mode}。在書庫建立唯讀版本後，可另存 EPUB。");
        Notes.Text = string.Join("\n", notes);
        PublishCreate.Content = draft ? "建立試閱草稿" : "建立正式成品";
        PublishAcknowledge.Visibility = draft || (!blocked && gate.State == "confirm") ? Visibility.Visible : Visibility.Collapsed;
        PublishStatus.Text = blocked && !draft ? "正式匯出受阻。請先處理上列問題，或勾選「試閱草稿」。"
            : !draft && gate.State == "confirm" && checks.Unchecked > 0
            ? "仍有選稿未核對語意。確認匯出只會建立成品，保留原有審核狀態。" : "";
        UpdatePermission();
    }

    private void Acknowledged(object sender, RoutedEventArgs e) => UpdatePermission();

    private void UpdatePermission()
    {
        bool allowed = report != null && requestKey == null && !writing &&
            (PublishDraft.IsChecked == true || report.Publication.State is "confirm" or "ready_for_check") &&
            (PublishAcknowledge.Visibility != Visibility.Visible || PublishAcknowledge.IsChecked == true);
        PublishCreate.IsEnabled = allowed;
        PublishCreate.Opacity = allowed ? 1 : .45;
    }

    private void Locate(object sender, RoutedEventArgs e)
    {
        if (report == null || writing || PublishRows.SelectedItem is not Row row) return;
        Destination = (row.Chapter, row.Paragraph, row.Unit);
        Close();
    }

    private void OpenRow(object sender, MouseButtonEventArgs e)
    {
        if (e.OriginalSource is DependencyObject source && ItemsControl.ContainerFromElement(PublishRows, source) is DataGridRow)
            Locate(sender, e);
    }

    private void RowKey(object sender, KeyEventArgs e)
    {
        if (e.Key != Key.Enter) return;
        e.Handled = true;
        Locate(sender, e);
    }

    private void Busy(bool value)
    {
        writing = value;
        ReviewPane.IsEnabled = PublishAcknowledge.IsEnabled = !value && requestKey == null;
        PublishClose.IsEnabled = PublishRead.IsEnabled = PublishSave.IsEnabled = CheckResult.IsEnabled = !value;
        UpdatePermission();
    }

    private async void CreateEdition(object sender, RoutedEventArgs e)
    {
        if (!PublishCreate.IsEnabled || report == null || requestKey != null) return;
        requestKey = Guid.NewGuid().ToString("N");
        Busy(true);
        PublishStatus.Text = "正在核對選稿、建立 EPUB 並檢查書內連結…";
        try
        {
            var response = await host.CallAsync("POST", $"/books/{bookId}/editions", new
            {
                request_key = requestKey, volume = report.Volume, preview_revision = report.Revision,
                bilingual = PublishBilingual.IsChecked == true, draft = PublishDraft.IsChecked == true,
                acknowledge_saved = PublishAcknowledge.IsChecked == true
            }, lifetime.Token);
            ShowResult(response);
        }
        catch (CoreRefusal ex)
        {
            // A definitive refusal invalidates the displayed selection and confirmation.
            requestKey = null;
            report = null;
            PublishRows.ItemsSource = null;
            PublishLocate.IsEnabled = false;
            PublishSummary.Text = "請重新檢查匯出範圍";
            Notes.Text = "";
            PublishAcknowledge.Visibility = Visibility.Collapsed;
            PublishStatus.Text = ex.Message;
        }
        catch (Exception) { UnknownResult(); }
        finally { Busy(false); }
        if (CreatedEditionId != null) PublishRead.Focus();
    }

    private void UnknownResult()
    {
        PublishStatus.Text = "結果尚未確認，請查詢本次匯出或回書庫核對。請勿重複送出。";
        CheckResult.Visibility = Visibility.Visible;
        PublishCreate.Visibility = PublishAcknowledge.Visibility = Visibility.Collapsed;
    }

    private async void QueryResult(object sender, RoutedEventArgs e)
    {
        if (requestKey == null || writing) return;
        Busy(true);
        try
        {
            var result = await InspectAsync(new { request_key = requestKey });
            switch (result.GetProperty("state").GetString())
            {
                case "ready": ShowResult(result); break;
                case "failed": PublishStatus.Text = "建立失敗，請回書庫核對本次紀錄。"; break;
                default: UnknownResult(); break;
            }
        }
        catch (Exception) { UnknownResult(); }
        finally { Busy(false); }
    }

    private void ShowResult(JsonElement result)
    {
        if (result.GetProperty("state").GetString() != "ready" ||
            result.GetProperty("project").GetString() != bookId) throw new JsonException();
        var gate = result.GetProperty("publication");
        string mode = result.GetProperty("options").GetProperty("bilingual").GetBoolean() ? "原譯對照" : "僅譯文";
        string kind = gate.GetProperty("draft").GetBoolean() ? "試閱草稿" : "正式成品";
        ResultInfo.Text = $"{kind} · {mode}　　選稿 {gate.GetProperty("selected")} / {gate.GetProperty("total")} 區塊\n" +
            $"已檢查正文 {gate.GetProperty("documents")} 份、目錄 {gate.GetProperty("toc")} 項、插圖資源 {gate.GetProperty("assets")} 份。";
        ResultTitle.Text = result.GetProperty("title").GetString();
        CreatedEditionId = result.GetProperty("id").GetString() ?? throw new JsonException();
        PublishStatus.Text = "";
        PublishAcknowledge.Visibility = PublishCreate.Visibility = ReviewPane.Visibility = CheckResult.Visibility = Visibility.Collapsed;
        Finished.Visibility = PublishRead.Visibility = PublishSave.Visibility = Visibility.Visible;
    }

    private async void SaveResult(object sender, RoutedEventArgs e)
    {
        if (CreatedEditionId == null || writing) return;
        Busy(true);
        try
        {
            PublishStatus.Text = await SaveCopyAsync(this, host, CreatedEditionId, ResultTitle.Text)
                ? "已另存 EPUB。書庫中保留同一版成品。" : "";
        }
        finally { Busy(false); }
    }

    private void OpenReader(object sender, RoutedEventArgs e) { ReadCreated = true; Close(); }
    private void Dismiss(object sender, RoutedEventArgs e) => Close();
    private void ClosingWindow(object? sender, CancelEventArgs e)
    {
        if (writing) e.Cancel = true;
        else lifetime.Cancel();
    }

    private void Keys(object sender, KeyEventArgs e)
    {
        if (e.Key != Key.Escape || PublishScope.IsDropDownOpen) return;
        e.Handled = true;
        Close();
    }
}
