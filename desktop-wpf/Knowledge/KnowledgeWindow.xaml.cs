using System;
using System.ComponentModel;
using System.Linq;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;

namespace Workshop.Desktop;

internal sealed partial class KnowledgeWindow : Window
{
    internal (int Chapter, string? Paragraph, string? Unit)? Destination { get; private set; }
    internal bool Changed { get; private set; }
    internal (int Start, int Length)? SelectionAfter { get; private set; }

    private readonly CoreHost host;
    private readonly ChapterLabels labels;
    private readonly string path, bookId, paragraph, unit, selected;
    private (string Command, string Action)? pending;
    private readonly int chapter, start, length;
    private readonly CancellationTokenSource lifetime = new();
    private bool ready, busy, writing;
    private static readonly JsonSerializerOptions Reader = new() { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };

    internal KnowledgeWindow(CoreHost host, string bookId, int chapter, string paragraphId,
        string unitId, string text, int start, int length, ChapterLabels labels)
    {
        this.host = host;
        this.labels = labels;
        this.bookId = bookId;
        path = $"/books/{bookId}/native-knowledge";
        this.chapter = chapter;
        paragraph = paragraphId;
        unit = unitId;
        selected = text;
        this.start = start;
        this.length = length;
        InitializeComponent();
        Old.Text = TermQuery.Text = text;
        SeriesQuery.Text = text.Length <= 150 ? text : "";
        Pages.SelectedItem = text.Length == 0 ? Glossary : Rename;
        Closed += (_, _) => lifetime.Cancel();
    }

    private async Task<T> Call<T>(object request)
    {
        var json = await host.CallAsync("POST", path, request, lifetime.Token);
        lifetime.Token.ThrowIfCancellationRequested();
        return json.Deserialize<T>(Reader) ?? throw new JsonException();
    }

    private async Task<JsonElement> Receipt(string id)
    {
        var envelope = await host.CallAsync("POST", $"/desktop/v1/books/{bookId}/receipt",
            new { api_version = 1, command_id = id }, lifetime.Token);
        if (envelope.GetProperty("book_id").GetString() != bookId ||
            envelope.GetProperty("api_version").GetInt32() != 1 ||
            envelope.GetProperty("operation").GetString() != "receipt") throw new JsonException();
        return envelope.GetProperty("data");
    }

    private static JsonElement Saved(JsonElement receipt, string id, string action)
    {
        if (receipt.GetProperty("command_id").GetString() != id ||
            receipt.GetProperty("state").GetString() != "saved" ||
            receipt.GetProperty("action").GetString() != "knowledge_" + action ||
            receipt.GetProperty("resend").GetBoolean()) throw new JsonException();
        return receipt.GetProperty("result");
    }

    private async Task<T> Write<T>(object request)
    {
        var body = JsonSerializer.SerializeToNode(request, Reader)!.AsObject();
        string id = Guid.NewGuid().ToString("N"), action = body["action"]!.GetValue<string>();
        body["command_id"] = id;
        pending = (id, action);
        JsonElement receipt;
        try { receipt = await Call<JsonElement>(body); }
        catch (Exception) when (!lifetime.IsCancellationRequested)
        {
            // A broken response may hide a committed edit. Never retry the mutation.
            receipt = await Receipt(id);
            if (receipt.GetProperty("state").GetString() == "not_found")
            {
                pending = null;
                throw;
            }
        }
        var result = Saved(receipt, id, action).Deserialize<T>(Reader) ?? throw new JsonException();
        pending = null;
        return result;
    }

    private async void Recover(object sender, RoutedEventArgs e)
    {
        if (pending is not { } command) return;
        await Run("正在查詢原命令回執…", async () =>
        {
            var receipt = await Receipt(command.Command);
            var result = Saved(receipt, command.Command, command.Action);
            Changed = true;
            pending = null;
            Invalidate(sender, e);
            if (History.IsSelected) await LoadBatches();
            if (Glossary.IsSelected) await LoadTerms(result.GetProperty("id").GetString());
            if (Series.IsSelected) await LoadClaims(0, result.GetProperty("id").GetString());
            Notice.Text = command.Action is "apply" or "undo"
                ? result.Deserialize<Outcome>(Reader)!.Summary(command.Action == "apply" ? "已修改" : "已撤回")
                : "已查回儲存結果，未重送。";
        }, true);
    }

    private async Task Run(string status, Func<Task> work, bool write = false)
    {
        if (busy || lifetime.IsCancellationRequested) return;
        busy = true;
        writing = write;
        Notice.Text = status;
        // Keep the selected tab itself accessible while its contents load.
        // Disabling the TabControl during selection can interrupt focus changes.
        var tab = (TabItem)Pages.SelectedItem;
        var content = (UIElement)tab.Content;
        foreach (TabItem other in Pages.Items) other.IsEnabled = other == tab;
        content.IsEnabled = false;
        try { await work(); }
        catch (OperationCanceledException) when (lifetime.IsCancellationRequested) { }
        catch (Exception ex)
        {
            Notice.Text = ex is InvalidOperationException ? ex.Message : "無法核對核心回覆，請重新開啟並查看紀錄。";
        }
        finally
        {
            busy = writing = false;
            content.IsEnabled = true;
            foreach (TabItem other in Pages.Items) other.IsEnabled = true;
            Pages.IsEnabled = pending == null;
            CheckReceipt.Visibility = pending == null ? Visibility.Collapsed : Visibility.Visible;
            if (pending != null) Notice.Text = "尚未確認寫入結果。請查詢原命令回執，系統不會自動重送。";
        }
    }

    private void Start(object sender, RoutedEventArgs e)
    {
        ready = true;
        Invalidate(this, e);
        OpenPage();
    }

    private void PageChanged(object sender, SelectionChangedEventArgs e)
    {
        if (!ready || e.Source != Pages) return;
        var selectedPage = Pages.SelectedItem;
        // Let WPF finish the tab focus and selection event before loading
        // temporarily disables its controls, including for UI Automation.
        Dispatcher.InvokeAsync(() =>
        {
            if (selectedPage == Pages.SelectedItem && !lifetime.IsCancellationRequested && !busy && pending == null)
                OpenPage();
        });
    }

    private async void OpenPage()
    {
        Notice.Text = "";
        if (Rename.IsSelected) Replacement.Focus();
        if (Glossary.IsSelected && terms == null)
        {
            await Run("正在讀取本書詞條…", () => LoadTerms());
            if (Glossary.IsSelected) TermQuery.Focus();
        }
        if (History.IsSelected) await Run("正在核對批次紀錄…", () => LoadBatches());
        if (Series.IsSelected && Claims.ItemsSource == null)
            await Run("正在讀取系列知識…", () => LoadClaims(0));
    }

    private void WindowKeys(object sender, KeyEventArgs e)
    {
        if (e.Key == Key.Escape) { e.Handled = true; Close(); }
    }

    private void Return(object sender, RoutedEventArgs e) => Close();
    private void BeforeClose(object? sender, CancelEventArgs e)
    {
        if (writing) { Notice.Text = "正在儲存，請稍候。"; e.Cancel = true; }
    }

    private sealed record Hit(string Id, int Chapter, string Paragraph, string Unit, int Order,
        int Ordinal, bool Original, bool Reopened, int Index, int Offset, string Reason, string Prefix, string Suffix,
        string Source, int Version)
    {
        public bool Eligible => Reason.Length == 0;
        public bool Chosen { get; set; }
        public string ChapterLabel { get; set; } = "";
        public string Location => $"{ChapterLabel} · 區塊 {Ordinal} · 第 {Order} 段 · 第 {Index} 處 · v{Version}  "
            + (Reopened ? "已解除定案，須重新確認  " : "");
        public string Context { get; set; } = "";
    }

    private sealed record Plan(string Revision, string Volume, Hit[] Matches);
    private sealed record Outcome(int Count, int Units, string[] Conflicts)
    {
        public string Summary(string verb) => $"{verb} {Count} 處，{Units} 個區塊。衝突 {Conflicts.Length} 個區塊。"
            + string.Join("　", Conflicts.Distinct().Take(3));
    }

    private Plan? preview;
    private object Spec() => new
    {
        chapter, unit, paragraph,
        span = new[] { start, start + length },
        scope = Here.IsChecked == true ? "here" : ChapterScope.IsChecked == true ? "chapter" : "volume",
        old = Old.Text, @new = Replacement.Text
    };

    private void Invalidate(object sender, RoutedEventArgs e)
    {
        if (!ready) return;
        preview = null;
        Hits.ItemsSource = null;
        Difference.Text = "";
        ApplyButton.IsEnabled = GoHit.IsEnabled = false;
        Totals.Text = Here.IsChecked == true && (selected.Length == 0 || Old.Text != selected)
            ? "請回工作稿框選譯文，或選擇本章、本卷後預覽。"
            : "輸入新譯名並預覽。僅預勾可改的原選取，解除定案後須手動勾選。";
    }

    private async void PreviewChanges(object sender, RoutedEventArgs e)
    {
        Invalidate(sender, e);
        if (Here.IsChecked == true && (selected.Length == 0 || Old.Text != selected)) return;
        Totals.Text = "正在計算命中位置與保護狀態…";
        await Run("正在核對原稿與選取位置…", async () =>
        {
            var plan = await Call<Plan>(new { action = "preview", spec = Spec() });
            foreach (var h in plan.Matches)
            {
                h.ChapterLabel = labels.Get(h.Chapter);
                h.Chosen = h.Eligible && !h.Reopened && h.Original && Old.Text == selected;
                h.Context = $"{h.Prefix}【{Old.Text} → {Replacement.Text}】{h.Suffix}";
            }
            preview = plan;
            Hits.ItemsSource = plan.Matches;
            Hits.SelectedItem = plan.Matches.FirstOrDefault(h => h.Original) ?? plan.Matches.FirstOrDefault();
            if (Hits.SelectedItem != null) Hits.ScrollIntoView(Hits.SelectedItem);
            CountHits();
            Notice.Text = "空白鍵勾選，Enter 查看差異。未勾選的位置保持原文。";
        });
        if (preview == null) Totals.Text = "沒有可套用的預覽。";
    }

    private void CountHits()
    {
        if (preview is not { } plan) return;
        var hits = plan.Matches;
        int count = hits.Count(h => h.Chosen);
        var scope = Here.IsChecked == true ? "原選取" : ChapterScope.IsChecked == true ? labels.Get(chapter) : plan.Volume;
        Totals.Text = $"{scope}　命中 {hits.Length} 處，分布在 {hits.Select(h => h.Unit).Distinct().Count()} 個區塊"
            + $"　已選 {count} 處　保護排除 {hits.Count(h => !h.Eligible)} 處"
            + (count > 500 ? "　每批最多 500 處" : "");
        ApplyButton.IsEnabled = count is > 0 and <= 500;
    }

    private void ToggleHit(object sender, RoutedEventArgs e)
    {
        if (sender is CheckBox { DataContext: Hit hit } box)
        {
            hit.Chosen = box.IsChecked == true && hit.Eligible;
            if (box.IsKeyboardFocused || box.IsMouseOver) Hits.SelectedItem = hit;
            CountHits();
        }
    }

    private void HitKeys(object sender, KeyEventArgs e)
    {
        if (Hits.SelectedItem is not Hit hit) return;
        if (e.Key == Key.Space && hit.Eligible)
        {
            hit.Chosen = !hit.Chosen;
            Hits.Items.Refresh();
            CountHits();
            e.Handled = true;
        }
        else if (e.Key == Key.Enter) { Difference.Focus(); e.Handled = true; }
    }

    private void Inspect(object sender, SelectionChangedEventArgs e)
    {
        GoHit.IsEnabled = Hits.SelectedItem is Hit;
        Difference.Text = Hits.SelectedItem is Hit h
            ? $"原文　{h.Source}\n現稿　{h.Prefix}【{Old.Text}】{h.Suffix}\n"
                + (h.Eligible ? $"改後　{h.Prefix}【{Replacement.Text}】{h.Suffix}" : $"排除　{h.Reason}")
            : "";
        Difference.ScrollToHome();
    }

    private void GoToHit(object sender, RoutedEventArgs e)
    {
        if (Hits.SelectedItem is not Hit h) return;
        Destination = (h.Chapter, h.Paragraph, h.Unit);
        Close();
    }

    private async void Apply(object sender, RoutedEventArgs e)
    {
        if (preview is not { } plan) return;
        var chosen = plan.Matches.Where(h => h.Chosen && h.Eligible).ToArray();
        var ids = chosen.Select(h => h.Id).ToArray();
        Invalidate(sender, e);
        await Run("正在重新核對預覽…", async () =>
        {
            var result = await Write<Outcome>(new { action = "apply", spec = Spec(), plan.Revision, ids });
            Changed |= result.Count > 0;
            if (result.Count == ids.Length && selected.Length > 0 && chosen.Any(h => h.Paragraph == paragraph))
            {
                var local = chosen.Where(h => h.Paragraph == paragraph).ToArray();
                var shift = local.Count(h => h.Offset + Old.Text.Length <= start) * (Replacement.Text.Length - Old.Text.Length);
                SelectionAfter = (start + shift, local.Any(h => h.Original) ? Replacement.Text.Length : length);
            }
            Totals.Text = result.Summary("已修改");
            Notice.Text = $"未勾選或排除 {plan.Matches.Length - ids.Length} 處。可從批次紀錄撤回。";
        }, true);
    }

    private sealed record Change(int Chapter, string Unit, string Before, string After);
    private sealed record Batch(string Id, string Old, string New, int Count, Change[] Changes)
    {
        public string Label => $"{Old} → {New}　{Count} 處 · {Changes.Length} 區塊";
    }

    private async Task LoadBatches()
    {
        Batches.ItemsSource = null;
        var batches = await Call<Batch[]>(new { action = "history" });
        Batches.ItemsSource = batches;
        Batches.SelectedItem = batches.FirstOrDefault();
        Notice.Text = batches.Length == 0 ? "本書目前沒有可撤回的批次。" : "最近的批次列在最上方。";
    }

    private void InspectBatch(object sender, SelectionChangedEventArgs e)
    {
        UndoButton.IsEnabled = Batches.SelectedItem is Batch;
        Rollback.Text = Batches.SelectedItem is Batch batch
            ? string.Join("\n\n", batch.Changes.Select(c => $"{labels.Get(c.Chapter)}\n批次稿　{c.After}\n撤回後　{c.Before}"))
            : "";
        Rollback.ScrollToHome();
    }

    private async void Undo(object sender, RoutedEventArgs e)
    {
        if (Batches.SelectedItem is not Batch batch) return;
        await Run("正在核對批次版本並撤回…", async () =>
        {
            var result = await Write<Outcome>(new { action = "undo", batch.Id });
            Changed |= result.Count > 0;
            if (batch.Changes.Any(c => c.Unit == unit)) SelectionAfter = null;
            Invalidate(sender, e);
            await LoadBatches();
            Notice.Text = result.Summary("已撤回");
        }, true);
    }
}
