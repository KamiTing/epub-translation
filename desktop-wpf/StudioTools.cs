using System;
using System.Text.Json.Nodes;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Threading;

namespace Workshop.Desktop;

public partial class MainWindow
{
    private int taskRead, taskChapter = -1, suggestionRead;
    private readonly DispatcherTimer suggestions = new() { Interval = TimeSpan.FromSeconds(1.1) };
    private JsonObject? suggestion;
    private bool suggesting, polling;

    private void AttachTools(EditorPanel view, WorkflowPanel panel)
    {
        view.SelectionChanged += ChapterChanged;
        view.RenameRequested += Rename;
        view.RegenerateRequested += Regenerate;
        panel.ReviewRequested += CurrentReview;
        suggestions.Tick += CheckSuggestion;
    }

    private void DetachTools(EditorPanel view, WorkflowPanel panel)
    {
        view.SelectionChanged -= ChapterChanged;
        view.RenameRequested -= Rename;
        view.RegenerateRequested -= Regenerate;
        panel.ReviewRequested -= CurrentReview;
        suggestions.Tick -= CheckSuggestion;
        suggestions.Stop();
        suggestion = null;
        suggesting = false;
        taskChapter = -1;
        taskRead++;
        suggestionRead++;
        ShowSuggestion.Visibility = ChapterTasks.Visibility = Visibility.Collapsed;
        Hint("");
    }

    private void Hint(string text)
    {
        StudioHint.Text = text;
        StudioHint.Visibility = text.Length == 0 ? Visibility.Collapsed : Visibility.Visible;
    }

    private void ChapterChanged(JsonObject scope, int chapter, string language)
    {
        if (taskChapter == chapter) return;
        taskChapter = chapter;
        Hint("");
        ChapterTasks.Visibility = Visibility.Collapsed;
        _ = ReadCountsAsync();
    }

    private async Task UpdateEditorAsync(EditorPanel view)
    {
        await view.RefreshAsync();
        if (editor == view) await ReadCountsAsync();
    }

    private void RefreshTools()
    {
        Hint("");
        _ = ReadCountsAsync();
        if (suggestion != null) _ = ReadSuggestionAsync();
    }

    private static void Count(Button b, string title, int value, string unit)
    {
        b.Content = $"{title} {value} {unit}";
        b.Visibility = value > 0 ? Visibility.Visible : Visibility.Collapsed;
    }

    private async Task ReadCountsAsync()
    {
        if (taskChapter < 0 || host == null || editor == null || model.Selected is not { } row) return;
        var version = ++taskRead;
        try
        {
            var data = await host.CallAsync("POST", $"/books/{row.Book.Id}/native-review",
                new { chapter = taskChapter, summary_only = true }, lifetime.Token);
            if (version != taskRead) return;
            int missing = data.GetProperty("missing").GetInt32();
            int failed = data.GetProperty("failed").GetInt32();
            int pending = data.GetProperty("pending").GetInt32();
            Count(MissingCount,"待補",missing,"段");
            Count(FailedCount,"未通過",failed,"區塊");
            Count(PendingCount,"待確認",pending,"區塊");
            PreviewMissing.Visibility = MissingCount.Visibility;
            ChapterTasks.Visibility = missing + pending + failed > 0 ? Visibility.Visible : Visibility.Collapsed;
        }
        catch (Exception)
        {
            if (version != taskRead) return;
            ChapterTasks.Visibility = Visibility.Collapsed;
            Hint("本章待辦尚未更新，請開啟「待辦與審核」核對。");
        }
    }

    private bool ToolReady()
    {
        if (navigating || !connected || editor == null || settings == null || host == null || model.Selected == null)
            return false;
        if (editor.Dirty || editor.Busy)
        {
            Hint(editor.Dirty ? "請先儲存或取消手上的修改，再處理其他項目。" : "請等章段載入或輸入完成。");
            return false;
        }
        Hint("");
        return true;
    }

    private async void OnlyMissing(object sender, RoutedEventArgs e)
    {
        if (!ToolReady()) return;
        if (suggesting || workflow?.CanPreviewMissing != true)
        {
            Hint("請先核對或結束目前工作，再預覽補譯。");
            SetPanel(true);
            return;
        }
        if (!editor!.SelectMissing())
        {
            Hint("目前沒有可以補譯的缺段，請重新檢查本章。");
            await ReadCountsAsync();
            return;
        }
        SetPanel(true);
        await workflow.PreviewMissingAsync();
    }

    private void ReviewClick(object sender, RoutedEventArgs e) => Inspect((sender as Button)?.Tag as string ?? "all");
    private void CurrentReview() => Inspect("all");
    private void KnowledgeClick(object sender, RoutedEventArgs e) => Inspect("terms");
    private void Rename() => Inspect("rename");
    private void Regenerate() => Inspect("rewrite");
    private void SuggestionClick(object sender, RoutedEventArgs e) => Inspect("result");

    private async void Inspect(string mode)
    {
        if (!ToolReady()) return;
        var view = editor!;
        var book = model.Selected!.Book.Id;
        var a = view.Anchor;
        bool changed = false;
        (int Chapter,string? Paragraph,string? Unit)? go = null;
        int? start = null, length = null;
        string? undo = null;
        navigating = true;
        try
        {
            if (mode is "terms" or "rename")
            {
                var dialog = new KnowledgeWindow(host!,book,a.Chapter,a.Paragraph,a.Unit,
                    mode == "rename" ? a.SelectedText : "",a.Start,mode == "rename" ? a.Length : 0,view.Labels)
                    { Owner = this };
                dialog.ShowDialog();
                changed = dialog.Changed;
                go = dialog.Destination;
                if (go == null && dialog.SelectionAfter is { } selection)
                {
                    go = (a.Chapter,a.Paragraph,a.Unit);
                    start = selection.Start;
                    length = selection.Length;
                }
            }
            else if (mode is "rewrite" or "result")
            {
                bool showResult = mode == "result" || suggestion?["state"]?.ToString() is "running" or "ready";
                if (showResult)
                {
                    await ReadSuggestionAsync();
                    if (suggestion == null) return;
                }
                var basis = view.SelectionBasis;
                var spec = showResult ? null : new JsonObject
                {
                    ["query"] = System.Text.Json.JsonSerializer.SerializeToNode(view.SelectionQuery()),
                    ["paragraph_id"] = a.Paragraph, ["before"] = a.SelectedText,
                    ["range_utf16"] = new JsonArray(a.Start,a.Start + a.Length),
                    ["selected"] = basis.Selected, ["version"] = basis.Version, ["draft_version"] = basis.DraftVersion,
                    ["instruction"] = "", ["profile"] = settings!.Profiles()["understanding"]!.DeepClone()
                };
                var dialog = new SuggestionWindow(host!,book,settings!,spec,showResult ? suggestion : null,view.Labels)
                    { Owner = this };
                dialog.ShowDialog();
                changed = dialog.Applied != null;
                if (dialog.Applied is { } receipt)
                {
                    var anchor = receipt["anchor"]!;
                    go = (anchor["chapter"]!.GetValue<int>(),anchor["paragraph_id"]!.ToString(),anchor["unit_id"]!.ToString());
                    start = anchor["range_utf16"]![0]!.GetValue<int>();
                    length = anchor["range_utf16"]![1]!.GetValue<int>() - start;
                    undo = receipt["command_id"]!.ToString();
                }
                await ReadSuggestionAsync();
            }
            else
            {
                var dialog = new ReviewWindow(host!,book,a.Chapter,a.Unit)
                    { Owner = this, InitialFilter = mode, Profiles = settings, Labels = view.Labels };
                dialog.ShowDialog();
                changed = dialog.Changed;
                go = dialog.Destination;
                if (dialog.RepairRequested) await ReadSuggestionAsync();
            }
            if (!connected || view != editor) return;
            if (changed)
            {
                workflow?.ModelsChanged();
                await view.RefreshAsync();
                if (workflow != null) await workflow.RefreshAsync();
                RefreshTools();
            }
            if (go is { } target)
            {
                if (compact) SetPanel(false);
                if (!await view.GoToAsync(target.Chapter,target.Paragraph,target.Unit,start,length))
                    Hint("目標段落已改變，請重新檢查該章。");
                else if (undo != null) view.RememberEdit(undo);
            }
        }
        catch (Exception ex) { Hint("無法完成這項操作，請核對工作稿。" + ex.Message); }
        finally { navigating = false; }
    }

    private async void CheckSuggestion(object? sender, EventArgs args)
    {
        if (!polling && !navigating)
        {
            polling = true;
            try { await ReadSuggestionAsync(); }
            finally { polling = false; }
        }
    }

    private async Task ReadSuggestionAsync()
    {
        if (host == null || editor == null || model.Selected is not { } row) return;
        int serial = ++suggestionRead;
        try
        {
            var latest = await SuggestionWindow.ReadAsync(host,row.Book.Id,lifetime.Token);
            if (serial != suggestionRead) return;
            string state = latest["state"]!.ToString();
            bool finished = suggesting && state != "running";
            suggestion = state == "none" ? null : latest;
            suggesting = state == "running";
            suggestions.IsEnabled = suggesting;
            ShowSuggestion.Content = state switch
            {
                "running" => "局部重譯中…",
                "ready" => "比較重譯建議",
                "stale" => "重譯已過期",
                _ => "查看重譯結果"
            };
            ShowSuggestion.Visibility = suggestion == null ? Visibility.Collapsed : Visibility.Visible;
            // No dialog, refresh of the editor or focus change on asynchronous completion.
            if (finished) await ReadCountsAsync();
        }
        catch (Exception)
        {
            if (serial != suggestionRead) return;
            suggestions.Stop();
            suggesting = false;
            ShowSuggestion.Content = "重新查詢局部重譯";
            ShowSuggestion.Visibility = Visibility.Visible;
            Hint("尚未收到局部重譯狀態，請先查詢，避免重複送出。");
        }
    }
}
